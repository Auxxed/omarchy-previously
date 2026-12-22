#!/usr/bin/python3 -I
"""Previously On bridge. Standard library only.

    previously.py daemon [--settings JSON]
        Long-running, started by the plugin's Service. It follows the games
        Game Mode sees (auxxed.gamemode's own `watch`, or a simple poll of the
        focused window without it), keeps a small frame of the game's window
        every minute or so while it has focus, and when the session ends stages
        up to 10 frames locally for review (nothing is sent automatically).
        When a game starts again after a while away it hands the last written
        episode to the Service to play.
        One JSON line per event on stdout:
          {"type": "status", "session": {...}|null, "writing": [...], ...}
          {"type": "premiere", "payload": {...}}
          {"type": "episode", "slug": S, "id": ID, "status": "local"|"review"|"done"|"failed"}

    previously.py list                       every game, with its latest episode
    previously.py game SLUG                  one game and all its episodes, newest first
    previously.py premiere [SLUG] [ID|story] what the overlay plays (the last game played without SLUG)
    previously.py premiere sample            the sample episode that ships with the plugin
    previously.py drop-frame SLUG ID FILE    delete one frame from a local episode
    previously.py write SLUG ID --approve    send reviewed frames to Claude (requires writer=claude)
    previously.py rewrite SLUG ID --approve [--tone T]  ask Claude for that episode again (requires writer=claude)
    previously.py narrate SLUG ID            render its narration again (local Piper)
    previously.py forget SLUG [ID]           drop one episode, or the whole game
    previously.py story SLUG                 the story so far: every episode in one recap (requires writer=claude)
    previously.py pause | resume             stop or go on keeping frames of this session
    previously.py status
        One JSON object out.

Frames are kept only of the game's own window, only while it has focus, never
while the screen is locked, and skipped when another floating/pinned window or
transient overlay overlaps the game. Each is a JPEG at most 1280 px wide in
~/.local/share/auxxed.previously/games/<game>/<episode>/. Window titles are
never written. By default the writer is off (local-only). Even with Claude
enabled, frames are staged locally when play ends and only sent to Claude
(`claude -p`) after you review them and explicitly approve sending.
"""

import base64
import fcntl
import hashlib
import json
import math
import os
import queue
import random
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import wave

# Nothing may be written into the plugin folder: the shell reloads every
# plugin whenever it changes.
sys.dont_write_bytecode = True

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))

GAMEMODE_BRIDGE = os.path.join(HOME, ".config/omarchy/plugins/auxxed.gamemode/bridge/gamemode.py")
GAMEMODE_MANIFEST = os.path.join(HOME, ".config/omarchy/plugins/auxxed.gamemode/manifest.json")
SHELL_JSON = os.path.join(HOME, ".config/omarchy/shell.json")
SWITCHBOARD_DATA = os.path.join(HOME, ".local/share/auxxed.switchboard")

MAX_WIDTH = 1280          # widest frame kept, in pixels
JPEG_QUALITY = "80"
MIN_WINDOW = (320, 200)   # smaller windows are launchers and dialogs, not the game
GRACE = 90                # seconds a game may be gone before its session ends
FIRST_FRAME = 40          # seconds of focus before the first frame
MAX_FRAMES = 120          # frames held for one session; older ones thin out
MAX_SEND = 10             # frames shown to Claude
KEEP = 8                  # frames kept per written episode
CLAUDE_TIMEOUT = 300
RUN_TIMEOUT = 10
DARK = 10                 # mean grey (0-255) below which a frame is a loading screen
SAME = 2.5                # mean difference below which a frame repeats the last one
TICK = 5.0
SEEN_SAVE = 60          # seconds between saves of "still playing"
ORPHAN_CHECK = 15.0
LINE_MAX = 1 << 20
FILE_MAX = 8 << 20

TONES = {
    "dark": "a brooding TV-drama narrator: grave, dry and a little ominous, never campy",
    "deadpan": "a dry, deadpan narrator who notices the absurd and never raises their voice",
    "hype": "an energetic sports-caster calling the highlights, punchy but never silly",
    "cozy": "a warm, gentle storyteller by the fire",
    "plain": "a clear, friendly summary with no drama at all",
}
MODELS = ("haiku", "sonnet", "opus")

DEFAULTS = {
    "record": True,
    "interval": 60,
    "minMinutes": 8,
    "gapHours": 3,
    "writer": "off",
    "model": "sonnet",
    "tone": "dark",
    "premiere": True,
    "voice": True,
    "voiceName": "en_US-ryan-high",
    "skip": "",
}

PERSISTENT_LAYERS = frozenset({
    "omarchy-background",
    "omarchy-bar",
    "omarchy-dock",
    "omarchy-notifications",
    "wallpaper",
    "waybar",
})

KINDS = ("story", "match", "sandbox", "unclear")

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "title": {"type": "string"},
        "recap": {"type": "string"},
        "stoppedAt": {"type": "string"},
        "nextUp": {"type": "string"},
        "spoken": {"type": "string"},
        "kind": {"type": "string", "enum": list(KINDS)},
        "heroFrame": {"type": "integer"},
        "keyFrames": {"type": "array", "items": {"type": "integer"}},
        "tags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "recap", "stoppedAt", "nextUp", "spoken", "kind", "heroFrame", "keyFrames", "tags"],
}

STORY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "story": {"type": "string"},
        "standing": {"type": "string"},
        "spoken": {"type": "string"},
    },
    "required": ["story", "standing", "spoken"],
}

CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f؜​-‏‪-‮⁠-⁩﻿]")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
ID_RE = re.compile(r"^[0-9]{9,12}$")
FRAME_RE = re.compile(r"^[0-9]{1,6}\.jpg$")


# ------------------------------------------------------------------ helpers

def clean(value, limit=200, lines=False):
    """Plain text: no control or direction characters, at most limit long."""
    s = "" if value is None else str(value)
    s = CONTROL_RE.sub("" if lines else " ", s.replace("\n", "\n" if lines else " "))
    if not lines:
        s = re.sub(r"\s+", " ", s)
    return s.strip()[:limit]


def emit_to(stream, obj, lock=None):
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    if lock:
        with lock:
            stream.write(text + "\n")
            stream.flush()
    else:
        stream.write(text + "\n")
        stream.flush()


def slug_for(key):
    """A folder name for a game key: readable, and unique through a short hash."""
    key = str(key or "")
    base = re.sub(r"[^a-z0-9]+", "-", key.lower().split(":", 1)[-1]).strip("-")[:48] or "game"
    return "%s-%s" % (base, hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:6])


def num(value, lo, hi, fallback):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(n):
        return fallback
    return max(lo, min(hi, n))


def clean_settings(raw):
    s = dict(DEFAULTS)
    if not isinstance(raw, dict):
        return s
    for key in ("record", "premiere", "voice"):
        if isinstance(raw.get(key), bool):
            s[key] = raw[key]
    s["interval"] = int(num(raw.get("interval"), 20, 600, DEFAULTS["interval"]))
    s["minMinutes"] = num(raw.get("minMinutes"), 1, 240, DEFAULTS["minMinutes"])
    s["gapHours"] = num(raw.get("gapHours"), 0, 24 * 30, DEFAULTS["gapHours"])
    if raw.get("writer") in ("claude", "off"):
        s["writer"] = raw["writer"]
    if raw.get("model") in MODELS:
        s["model"] = raw["model"]
    if raw.get("tone") in TONES:
        s["tone"] = raw["tone"]
    name = clean(raw.get("voiceName"), 80)
    if re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", name or ""):
        s["voiceName"] = name
    s["skip"] = clean(raw.get("skip"), 1000)
    return s


def skip_list(text):
    return [p.strip().lower() for p in str(text or "").split(",") if p.strip()][:40]


def skipped(settings, name):
    low = str(name or "").lower()
    return any(p == low or (len(p) >= 4 and p in low) for p in skip_list(settings.get("skip")))


def read_file(path, limit=FILE_MAX):
    try:
        with open(path, "rb") as f:
            return f.read(limit + 1)[:limit]
    except OSError:
        return b""


def read_json(path, fallback=None):
    raw = read_file(path)
    if not raw:
        return fallback
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return fallback


def private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def write_atomic(path, text):
    private_dir(os.path.dirname(path))
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def fmt_minutes(seconds):
    m = int(round(seconds / 60.0))
    if m < 60:
        return "%d min" % m
    return "%d h %02d min" % (m // 60, m % 60)


# ---------------------------------------------------------------- context

class Ctx:
    """Everything that touches the world, so the tests can fake it."""

    def __init__(self, env=None):
        env = env if env is not None else os.environ
        data = env.get("XDG_DATA_HOME") or os.path.join(HOME, ".local/share")
        state = env.get("XDG_STATE_HOME") or os.path.join(HOME, ".local/state")
        self.data_dir = os.path.join(data, "auxxed.previously")
        self.state_dir = os.path.join(state, "auxxed.previously")
        self.env = env
        self.gamemode_bridge = GAMEMODE_BRIDGE
        self.gamemode_manifest = GAMEMODE_MANIFEST
        self.shell_json = SHELL_JSON
        self.switchboard_data = SWITCHBOARD_DATA

    def now(self):
        return time.time()

    def sleep(self, seconds):
        time.sleep(seconds)

    def which(self, name):
        return shutil.which(name, path=os.pathsep.join([self.env.get("PATH", ""), "/usr/bin", "/bin"]))

    def run(self, argv, timeout=RUN_TIMEOUT, input=None, cwd=None, env=None, binary=False):
        try:
            return subprocess.run(argv, capture_output=True, timeout=timeout, input=input, cwd=cwd,
                                  env=env, text=not binary, stdin=None if input is not None else subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None

    def hypr_json(self, what):
        p = self.run(["hyprctl", "-j", what], timeout=3)
        if not p or p.returncode != 0:
            return None
        try:
            return json.loads(p.stdout)
        except ValueError:
            return None

    def locked(self):
        """Omarchy's lock lives in the shell, so there is no locker process to
        look for: ask the shell, and Hyprland (a lock whose owner died stays)."""
        mons = self.hypr_json("monitors")
        if isinstance(mons, list) and any(isinstance(m, dict) and "LOCK" in (m.get("solitaryBlockedBy") or [])
                                          for m in mons):
            return True
        p = self.run(["omarchy-shell", "lock", "isLocked"], timeout=3)
        if p and p.returncode == 0 and p.stdout.strip() == "true":
            return True
        p = self.run(["pgrep", "-x", "hyprlock"], timeout=2)
        return bool(p and p.returncode == 0 and p.stdout.strip())

    def find_claude(self):
        for cand in [self.which("claude"),
                     os.path.join(HOME, ".local/state/omarchy/agent-accounts/bin/claude"),
                     os.path.join(HOME, ".local/share/mise/shims/claude"),
                     os.path.join(HOME, ".local/bin/claude"),
                     os.path.join(HOME, ".claude/local/claude")]:
            if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
        return None

    def find_piper(self):
        p = os.path.join(self.switchboard_data, "piper/bin/piper")
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
        return self.which("piper") or self.which("piper-tts")

    def voice_path(self, name):
        """The named Piper voice, else the first one found: Switchboard's
        voices first, then ~/.local/share/piper/voices."""
        dirs = [os.path.join(self.switchboard_data, "voices"),
                os.path.join(os.path.dirname(self.data_dir), "piper", "voices")]
        for vdir in dirs:
            path = os.path.join(vdir, name + ".onnx")
            if os.path.isfile(path):
                return path
        for vdir in dirs:
            try:
                names = sorted(f for f in os.listdir(vdir) if f.endswith(".onnx"))
            except OSError:
                continue
            if names:
                return os.path.join(vdir, names[0])
        return None


# --------------------------------------------------------------- storage

class Store:
    """The journal: games/<slug>/game.json, episodes.jsonl and one folder of
    frames per episode. Writes take a lock so the daemon and a command from
    the panel never interleave."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.root = os.path.join(ctx.data_dir, "games")

    def lock(self):
        private_dir(self.ctx.data_dir)
        f = open(os.path.join(self.ctx.data_dir, ".lock"), "a")
        fcntl.flock(f, fcntl.LOCK_EX)
        return f

    def game_dir(self, slug):
        if not SLUG_RE.fullmatch(slug or ""):
            raise ValueError("not a game")
        return os.path.join(self.root, slug)

    def episode_dir(self, slug, ep_id):
        if not ID_RE.fullmatch(str(ep_id)):
            raise ValueError("not an episode")
        return os.path.join(self.game_dir(slug), str(ep_id))

    def slugs(self):
        try:
            return sorted(s for s in os.listdir(self.root) if SLUG_RE.fullmatch(s))
        except OSError:
            return []

    def game(self, slug):
        g = read_json(os.path.join(self.game_dir(slug), "game.json"), {})
        if not isinstance(g, dict):
            g = {}
        return {
            "slug": slug,
            "key": clean(g.get("key"), 120),
            "name": clean(g.get("name"), 80) or "Game",
            "appid": clean(g.get("appid"), 12) if re.fullmatch(r"[0-9]{0,12}", str(g.get("appid") or "")) else "",
            "art": g.get("art") if isinstance(g.get("art"), str) and os.path.isabs(g.get("art")) else "",
            "story": g.get("story") if isinstance(g.get("story"), dict) else None,
        }

    def save_game(self, slug, game):
        keep = {k: game.get(k) for k in ("key", "name", "appid", "art", "story") if game.get(k) not in (None, "")}
        write_atomic(os.path.join(self.game_dir(slug), "game.json"), json.dumps(keep, ensure_ascii=False, sort_keys=True))

    def remember_game(self, slug, key, name, appid, art):
        with self.lock():
            g = self.game(slug)
            changed = False
            for k, v in (("key", key), ("name", name), ("appid", appid), ("art", art)):
                if v and g.get(k) != v:
                    g[k] = v
                    changed = True
            if changed or not os.path.exists(os.path.join(self.game_dir(slug), "game.json")):
                self.save_game(slug, g)

    def episodes(self, slug):
        raw = read_file(os.path.join(self.game_dir(slug), "episodes.jsonl"))
        out = []
        for line in raw.decode("utf-8", "replace").splitlines():
            try:
                ep = json.loads(line)
            except ValueError:
                continue
            ep = clean_episode(ep)
            if ep:
                out.append(ep)
        out.sort(key=lambda e: e["start"])
        return out

    def save_episodes(self, slug, eps):
        text = "".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in sorted(eps, key=lambda e: e["start"]))
        write_atomic(os.path.join(self.game_dir(slug), "episodes.jsonl"), text)

    def update(self, slug, ep_id, fn):
        """Run fn(episode) under the lock and save; returns the episode."""
        with self.lock():
            eps = self.episodes(slug)
            for i, e in enumerate(eps):
                if e["id"] == str(ep_id):
                    out = fn(dict(e))
                    if out is None:
                        del eps[i]
                    else:
                        eps[i] = clean_episode(out) or e
                    self.save_episodes(slug, eps)
                    return out
        return None

    def add(self, slug, ep):
        with self.lock():
            eps = [e for e in self.episodes(slug) if e["id"] != ep["id"]]
            eps.append(clean_episode(ep))
            self.save_episodes(slug, eps)

    def frame_path(self, slug, ep_id, name):
        if not FRAME_RE.fullmatch(name or ""):
            return ""
        return os.path.join(self.episode_dir(slug, ep_id), name)


def clean_episode(ep):
    if not isinstance(ep, dict):
        return None
    ep_id = str(ep.get("id") or "")
    if not ID_RE.fullmatch(ep_id):
        return None
    try:
        start = int(ep.get("start"))
        end = int(ep.get("end"))
    except (TypeError, ValueError):
        return None
    if end < start:
        end = start
    frames = []
    for fr in ep.get("frames") or []:
        if isinstance(fr, dict) and FRAME_RE.fullmatch(str(fr.get("file") or "")):
            try:
                at = int(fr.get("at"))
            except (TypeError, ValueError):
                continue
            frames.append({"file": fr["file"], "at": max(0, at)})
    status = ep.get("status") if ep.get("status") in ("review", "writing", "done", "failed", "local") else "local"
    out = {
        "id": ep_id,
        "start": start,
        "end": end,
        "played": int(num(ep.get("played"), 0, 10 ** 7, end - start)),
        "number": int(num(ep.get("number"), 1, 100000, 1)),
        "frames": frames,
        "status": status,
        "attempts": int(num(ep.get("attempts"), 0, 99, 0)),
    }
    for key, limit in (("title", 80), ("recap", 900), ("stoppedAt", 300), ("nextUp", 300), ("spoken", 700),
                       ("error", 200), ("model", 20), ("tone", 20)):
        v = clean(ep.get(key), limit)
        if v:
            out[key] = v
    if ep.get("kind") in KINDS:
        out["kind"] = ep["kind"]
    hero = str(ep.get("hero") or "")
    if any(f["file"] == hero for f in frames):
        out["hero"] = hero
    tags = [clean(t, 40) for t in (ep.get("tags") or []) if isinstance(t, str) and clean(t, 40)]
    if tags:
        out["tags"] = tags[:6]
    if ep.get("audio") == "voice.wav":
        out["audio"] = "voice.wav"
    for key in ("writtenAt", "seen"):
        if isinstance(ep.get(key), (int, float)) and not isinstance(ep.get(key), bool):
            out[key] = int(ep[key])
    return out


# ---------------------------------------------------------------- frames

def choose_frames(frames, limit=MAX_SEND):
    """Which frames Claude sees: the last three (where you stopped) and the
    rest spread evenly over the session, oldest first."""
    if len(frames) <= limit:
        return list(frames)
    tail = frames[-3:]
    head = frames[:-3]
    want = limit - len(tail)
    picked = []
    for i in range(want):
        idx = round(i * (len(head) - 1) / max(1, want - 1)) if want > 1 else 0
        if head[idx] not in picked:
            picked.append(head[idx])
    return picked + tail


def thin(frames, limit=MAX_FRAMES):
    """Drop frames from the older part of a long session where they sit
    closest together, so the whole session stays covered and the end stays
    dense. Returns (kept, dropped)."""
    frames = list(frames)
    dropped = []
    while len(frames) > limit:
        cut = max(2, int(len(frames) * 2 / 3))
        best, gap = 1, None
        for i in range(1, cut - 1):
            g = frames[i + 1]["at"] - frames[i - 1]["at"]
            if gap is None or g < gap:
                best, gap = i, g
        dropped.append(frames.pop(best))
    return frames, dropped


def signature(ctx, path):
    """A 16x9 grey thumbnail of a frame (144 bytes), or None without ImageMagick."""
    exe = ctx.which("magick")
    if not exe:
        return None
    p = ctx.run(["nice", "-n", "10", exe, path, "-resize", "16x9!", "-colorspace", "gray", "-depth", "8", "gray:-"],
                timeout=10, binary=True)
    if not p or p.returncode != 0 or len(p.stdout or b"") != 144:
        return None
    return bytes(p.stdout)


def brightness(sig):
    return sum(sig) / float(len(sig)) if sig else 255.0


def difference(a, b):
    if not a or not b or len(a) != len(b):
        return 255.0
    return sum(abs(x - y) for x, y in zip(a, b)) / float(len(a))


def monitor_of(ctx, win):
    mons = ctx.hypr_json("monitors") or []
    for m in mons if isinstance(mons, list) else []:
        if isinstance(m, dict) and m.get("id") == win.get("monitor"):
            return m
    return None


def game_window(ctx, session):
    """The focused window if it is the session's game, with where it is."""
    win = ctx.hypr_json("activewindow")
    if not isinstance(win, dict) or not win.get("address"):
        return None
    pid = win.get("pid") if isinstance(win.get("pid"), int) else 0
    cls = str(win.get("class") or "")
    if session.get("pid") and pid != session["pid"] and cls != session.get("cls"):
        return None
    if not session.get("pid") and cls != session.get("cls"):
        return None
    try:
        x, y = int(win["at"][0]), int(win["at"][1])
        w, h = int(win["size"][0]), int(win["size"][1])
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    if w < MIN_WINDOW[0] or h < MIN_WINDOW[1] or win.get("hidden"):
        return None
    ws = win.get("workspace")
    ws_id = ws.get("id") if isinstance(ws, dict) and isinstance(ws.get("id"), int) else None
    return {"address": str(win.get("address") or ""), "x": x, "y": y, "w": w, "h": h,
            "monitor": win.get("monitor"), "workspace": ws_id, "fullscreen": bool(win.get("fullscreen"))}


def rects_overlap(ax, ay, aw, ah, bx, by, bw, bh):
    return aw > 0 and ah > 0 and bw > 0 and bh > 0 and ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def occluded(ctx, win, mon=None):
    """Return a reason if another floating/pinned window or transient overlay
    layer overlaps the game window's capture region, else None."""
    clients = ctx.hypr_json("clients")
    if isinstance(clients, list):
        for c in clients:
            if not isinstance(c, dict):
                continue
            if str(c.get("address") or "") == win.get("address"):
                continue
            if c.get("mapped") is False or c.get("hidden") or c.get("visible") is False:
                continue
            pinned = bool(c.get("pinned"))
            floating = bool(c.get("floating"))
            if not (pinned or floating):
                continue
            c_ws = c.get("workspace", {}).get("id") if isinstance(c.get("workspace"), dict) else None
            if not pinned and (win.get("workspace") is None or c_ws != win.get("workspace")):
                continue
            if win.get("fullscreen") and not (pinned or c.get("allowedOverFullscreen")):
                continue
            try:
                cx, cy = int(c["at"][0]), int(c["at"][1])
                cw, ch = int(c["size"][0]), int(c["size"][1])
            except (KeyError, TypeError, ValueError, IndexError):
                continue
            if rects_overlap(win["x"], win["y"], win["w"], win["h"], cx, cy, cw, ch):
                return "occluded"
    layers = ctx.hypr_json("layers")
    mon_name = mon.get("name") if isinstance(mon, dict) else None
    if isinstance(layers, dict) and mon_name and isinstance(layers.get(mon_name), dict):
        levels = layers[mon_name].get("levels")
        if isinstance(levels, dict):
            for lvl in ("2", "3"):
                for layer in levels.get(lvl) or []:
                    if not isinstance(layer, dict):
                        continue
                    ns = str(layer.get("namespace") or "").lower()
                    if ns in PERSISTENT_LAYERS:
                        continue
                    try:
                        alpha = float(layer.get("alpha", 1))
                        lx, ly = int(layer["x"]), int(layer["y"])
                        lw, lh = int(layer["w"]), int(layer["h"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if alpha <= 0:
                        continue
                    if rects_overlap(win["x"], win["y"], win["w"], win["h"], lx, ly, lw, lh):
                        return "overlay"
    return None


def capture(ctx, store, session, now):
    """Keep one frame of the game window. Returns (frame|None, why)."""
    if ctx.locked():
        return None, "locked"
    win = game_window(ctx, session)
    if not win:
        return None, "not-focused"
    mon = monitor_of(ctx, win) or {}
    blocked = occluded(ctx, win, mon)
    if blocked:
        return None, blocked
    grim = ctx.which("grim")
    if not grim:
        return None, "no-grim"
    mscale = num(mon.get("scale"), 0.25, 4, 1.0)
    scale = min(mscale, MAX_WIDTH / float(win["w"]))
    at = max(0, int(now - session["start"]))
    name = "%d.jpg" % at
    folder = private_dir(store.episode_dir(session["slug"], session["id"]))
    path = os.path.join(folder, name)
    p = ctx.run(["nice", "-n", "10", grim, "-g", "%d,%d %dx%d" % (win["x"], win["y"], win["w"], win["h"]),
                 "-s", "%.4f" % scale, "-t", "jpeg", "-q", JPEG_QUALITY, path], timeout=10)
    if not p or p.returncode != 0 or not os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass
        return None, "grim-failed"
    sig = signature(ctx, path)
    if sig is not None:
        if brightness(sig) < DARK:
            os.remove(path)
            return None, "dark"
        last = session.get("lastSig")
        if last and difference(sig, bytes.fromhex(last)) < SAME:
            os.remove(path)
            return None, "same"
        session["lastSig"] = sig.hex()
    session["monitor"] = mon.get("name") or session.get("monitor") or ""
    return {"file": name, "at": at}, "kept"


# ----------------------------------------------------------------- Claude

def writer_enabled(settings):
    """True only when the user explicitly enabled Claude in settings."""
    return isinstance(settings, dict) and settings.get("writer") == "claude"


def require_writer(settings):
    """Central guard enforced on every outbound AI writer path."""
    if not writer_enabled(settings):
        raise RuntimeError("Episode writer is off (local-only mode). Enable Claude in settings to write recaps.")


def system_prompt(game, tone):
    return (
        "You write the 'Previously on...' recap a player hears when they come back to a video game, from frames "
        "captured during their last play session (oldest first, each with how far into the session it was taken). "
        "Only state what the frames show or what on-screen text says: objectives, area and boss names, subtitles, "
        "dialogue, menus. Never invent plot, names or outcomes; when unsure, describe what is visible. Second person, "
        "past tense. Earlier episodes are given for continuity only: don't repeat them. "
        "If the frames are mostly menus, loading or launch screens, say so in one plain sentence and set kind to "
        "'unclear'. A competitive or multiplayer match is kind 'match' and gets a short match report. A sandbox or "
        "arcade session with no story is kind 'sandbox'. "
        "Tone: %s. "
        "Fields: title, a 2 to 6 word episode title; recap, 2 to 4 sentences; stoppedAt, one sentence on exactly "
        "where they left off (place, situation, what was on screen); nextUp, what they were about to do if the "
        "screen shows it (an objective, a marker, a boss), else an empty string; spoken, the narration read aloud, "
        "at most 70 words, starting 'Previously, on %s...' and written to be heard, not read (no lists, no "
        "numbers in digits); heroFrame, the single most striking frame number; keyFrames, 3 to 6 frame numbers that "
        "tell the session in order; tags, up to 4 names of places, bosses or characters actually seen."
        % (TONES.get(tone, TONES["dark"]), game)
    )


def episode_prompt(game, ep, previous, frames):
    when = time.strftime("%A %b %-d, %H:%M", time.localtime(ep["start"]))
    lines = ["Game: %s. Episode %d. Played %s, for %s." % (game, ep["number"], when, fmt_minutes(ep["played"]))]
    if previous:
        lines.append("")
        lines.append("Earlier episodes, newest last:")
        for p in previous:
            pwhen = time.strftime("%b %-d", time.localtime(p["start"]))
            bits = ["Episode %d (%s): \"%s\" - %s" % (p["number"], pwhen, p.get("title", ""), p.get("recap", ""))]
            if p.get("stoppedAt"):
                bits.append("Where they stopped: " + p["stoppedAt"])
            if p.get("nextUp"):
                bits.append("Next: " + p["nextUp"])
            lines.append(" ".join(bits))
    lines.append("")
    lines.append("Frames from this session, oldest first:")
    return "\n".join(lines)


def claude_json(ctx, settings, system, content, schema, timeout=CLAUDE_TIMEOUT):
    """One headless Claude Code turn with images inline: no tools, no MCP, no
    settings or hooks, nothing saved. Returns the structured output."""
    require_writer(settings)
    model = settings.get("model") if settings.get("model") in MODELS else DEFAULTS["model"]
    exe = ctx.find_claude()
    if not exe:
        raise RuntimeError("Claude Code isn't installed")
    argv = [exe, "-p", "--model", model, "--tools", "", "--no-session-persistence", "--strict-mcp-config",
            "--setting-sources", "", "--system-prompt", system, "--json-schema", json.dumps(schema),
            "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    message = {"type": "user", "message": {"role": "user", "content": content}}
    env = dict(ctx.env)
    env["PATH"] = os.pathsep.join([os.path.dirname(exe), "/usr/bin", env.get("PATH", "")])
    cwd = private_dir(ctx.state_dir)
    p = ctx.run(argv, timeout=timeout, input=json.dumps(message) + "\n", cwd=cwd, env=env)
    if p is None:
        raise RuntimeError("Claude took too long")
    result = None
    for line in (p.stdout or "").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("type") == "result":
            result = d
    if not result:
        raise RuntimeError("Claude didn't answer" + (": " + clean(p.stderr, 120) if p.stderr else ""))
    if result.get("is_error"):
        raise RuntimeError("Claude: " + clean(result.get("result") or result.get("subtype"), 150))
    out = result.get("structured_output")
    if not isinstance(out, dict):
        m = re.search(r"\{.*\}", str(result.get("result") or ""), re.S)
        try:
            out = json.loads(m.group(0)) if m else None
        except ValueError:
            out = None
    if not isinstance(out, dict):
        raise RuntimeError("Claude's answer wasn't readable")
    return out


def image_block(path):
    with open(path, "rb") as f:
        data = f.read(4 << 20)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(data).decode("ascii")}}


def apply_written(ep, out, sent):
    """Fold Claude's answer into the episode; frame numbers are 1-based into sent."""
    n = len(sent)

    def frame(i):
        try:
            i = int(i)
        except (TypeError, ValueError):
            return None
        return sent[i - 1]["file"] if 1 <= i <= n else None

    ep["title"] = clean(out.get("title"), 80) or "Episode %d" % ep["number"]
    ep["recap"] = clean(out.get("recap"), 900)
    ep["stoppedAt"] = clean(out.get("stoppedAt"), 300)
    ep["nextUp"] = clean(out.get("nextUp"), 300)
    ep["spoken"] = clean(out.get("spoken"), 700)
    ep["kind"] = out.get("kind") if out.get("kind") in KINDS else "story"
    ep["tags"] = [clean(t, 40) for t in (out.get("tags") or []) if isinstance(t, str) and clean(t, 40)][:4]
    keys = []
    for i in out.get("keyFrames") or []:
        f = frame(i)
        if f and f not in keys:
            keys.append(f)
    hero = frame(out.get("heroFrame")) or (keys[-1] if keys else (sent[-1]["file"] if sent else ""))
    keep = list(keys)
    if hero and hero not in keep:
        keep.append(hero)
    if sent and sent[-1]["file"] not in keep:
        keep.append(sent[-1]["file"])   # where you stopped, always
    order = {f["file"]: f["at"] for f in ep["frames"]}
    keep = sorted([f for f in keep if f in order], key=lambda f: order[f])
    while len(keep) > KEEP:
        drop = next((f for f in keep if f != hero and f != sent[-1]["file"]), None)
        if drop is None:
            break
        keep.remove(drop)
    ep["hero"] = hero
    ep["frames"] = [{"file": f, "at": order[f]} for f in keep]
    return ep


def drop_frame(store, slug, ep_id, frame_file):
    """Delete one captured frame from a local episode (before or after writing)."""
    if not FRAME_RE.fullmatch(frame_file or ""):
        raise ValueError("not a frame")
    store.episode_dir(slug, ep_id)
    found = [False]

    def remove(ep):
        kept = [f for f in ep["frames"] if f["file"] != frame_file]
        if len(kept) == len(ep["frames"]):
            return ep
        found[0] = True
        ep["frames"] = kept
        if ep.get("hero") == frame_file:
            if kept:
                ep["hero"] = kept[-1]["file"]
            else:
                ep.pop("hero", None)
        return ep

    updated = store.update(slug, ep_id, remove)
    if updated is None:
        raise RuntimeError("no such episode")
    if not found[0]:
        raise RuntimeError("no such frame")
    path = store.frame_path(slug, ep_id, frame_file)
    if path:
        try:
            os.remove(path)
        except OSError:
            pass
    return updated


def write_failed(ep, msg):
    """What a failed write leaves behind. An episode that was written before is
    still that episode; only one that never was is marked failed."""
    if ep.get("writtenAt"):
        return dict(ep, status="done")
    return dict(ep, status="failed", attempts=ep.get("attempts", 0) + 1, error=msg)


def write_episode(ctx, store, settings, slug, ep_id, tone=None, approved=False, frame_files=None):
    """Ask Claude for one episode after explicit user review/approval, keep
    the frames it shows, render the narration. Returns the episode."""
    require_writer(settings)
    if not approved:
        raise RuntimeError("Review and approve the captured frames before sending them to Claude.")
    game = store.game(slug)
    eps = store.episodes(slug)
    ep = next((e for e in eps if e["id"] == str(ep_id)), None)
    if ep is None:
        raise RuntimeError("no such episode")
    folder = store.episode_dir(slug, ep_id)
    frames = [f for f in ep["frames"] if os.path.isfile(os.path.join(folder, f["file"]))]
    if frame_files is not None:
        allowed = {f for f in frame_files if FRAME_RE.fullmatch(str(f or ""))}
        frames = [f for f in frames if f["file"] in allowed]
    if not frames:
        raise RuntimeError("no frames to write from")
    previous = [e for e in eps if e["start"] < ep["start"] and e["status"] == "done"][-3:]
    sent = choose_frames(frames)
    content = [{"type": "text", "text": episode_prompt(game["name"], ep, previous, sent)}]
    for i, f in enumerate(sent):
        content.append({"type": "text", "text": "Frame %d - %s in:" % (i + 1, fmt_minutes(f["at"]))})
        content.append(image_block(os.path.join(folder, f["file"])))
    content.append({"type": "text", "text": "Write this episode."})
    tone = tone if tone in TONES else settings["tone"]
    out = claude_json(ctx, settings, system_prompt(game["name"], tone), content, SCHEMA)

    def done(e):
        e = dict(e)
        e["frames"] = frames
        apply_written(e, out, sent)
        e["status"] = "done"
        e["model"] = settings["model"]
        e["tone"] = tone
        e["writtenAt"] = int(ctx.now())
        e.pop("error", None)
        e.pop("audio", None)
        return e

    written = store.update(slug, ep_id, done)
    if written is None:
        raise RuntimeError("the episode went away")
    keep = {f["file"] for f in written["frames"]}
    for f in frames:
        if f["file"] not in keep:
            try:
                os.remove(os.path.join(folder, f["file"]))
            except OSError:
                pass
    if settings["voice"] and written.get("spoken"):
        if narrate(ctx, settings, written["spoken"], os.path.join(folder, "voice.wav")):
            def voiced(e):
                e["audio"] = "voice.wav"
                return e
            written = store.update(slug, ep_id, voiced) or written
    return written


def write_story(ctx, store, settings, slug):
    """The story so far, from every written episode (text only, cheap)."""
    require_writer(settings)
    game = store.game(slug)
    eps = [e for e in store.episodes(slug) if e["status"] == "done" and e.get("kind") != "unclear"]
    if not eps:
        raise RuntimeError("no episodes yet")
    lines = ["Game: %s. %d episodes, %s played in all." % (game["name"], len(eps), fmt_minutes(sum(e["played"] for e in eps)))]
    for e in eps[-40:]:
        when = time.strftime("%b %-d", time.localtime(e["start"]))
        lines.append("Episode %d (%s) \"%s\": %s Stopped: %s" % (e["number"], when, e.get("title", ""), e.get("recap", ""), e.get("stoppedAt", "")))
    system = (
        "You condense a player's episode recaps of one video game into 'the story so far', for when they come back "
        "after a long break. Only use what the recaps say. Second person, past tense. Tone: %s. Fields: story, 4 to 7 "
        "sentences covering the whole run in order; standing, one or two sentences on where things stand now and "
        "what was next; spoken, the same for reading aloud, at most 110 words, starting 'The story so far, in %s...'."
        % (TONES.get(settings["tone"], TONES["dark"]), game["name"])
    )
    out = claude_json(ctx, settings, system, [{"type": "text", "text": "\n".join(lines)}], STORY_SCHEMA)
    story = {"story": clean(out.get("story"), 1600), "standing": clean(out.get("standing"), 400),
             "spoken": clean(out.get("spoken"), 900), "episodes": len(eps), "at": int(ctx.now())}
    voice = os.path.join(store.game_dir(slug), "story.wav")
    if settings["voice"] and story["spoken"] and narrate(ctx, settings, story["spoken"], voice):
        story["audio"] = "story.wav"
    else:
        try:
            os.remove(voice)
        except OSError:
            pass
    with store.lock():
        g = store.game(slug)
        g["story"] = story
        store.save_game(slug, g)
    return story


SAMPLE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sample")


def sample_payload():
    """The sample episode shipped with the plugin (Graveyard Shift), so the
    overlay can be seen before the first real episode exists."""
    data = read_json(os.path.join(SAMPLE_DIR, "episode.json"))
    if not isinstance(data, dict) or not isinstance(data.get("episode"), dict):
        return None
    e = data["episode"]
    frames = []
    for f in e.get("frames") or []:
        if isinstance(f, dict) and FRAME_RE.fullmatch(str(f.get("file"))):
            path = os.path.join(SAMPLE_DIR, f["file"])
            if os.path.isfile(path):
                frames.append({"file": f["file"], "at": int(num(f.get("at"), 0, 1e7, 0)), "path": path})
    if not frames:
        return None
    audio = os.path.join(SAMPLE_DIR, "voice.ogg")
    hero = os.path.join(SAMPLE_DIR, str(e.get("hero") or ""))
    now = int(time.time())
    ep = {
        "id": str(now), "slug": "sample-000000", "number": int(num(e.get("number"), 1, 999, 1)),
        "start": now - int(num(data.get("away"), 0, 1e8, 0)) - int(num(e.get("played"), 0, 1e6, 0)),
        "end": now - int(num(data.get("away"), 0, 1e8, 0)), "played": int(num(e.get("played"), 0, 1e6, 0)),
        "status": "done", "kind": e.get("kind") if e.get("kind") in KINDS else "story",
        "title": clean(e.get("title"), 80), "recap": clean(e.get("recap"), 900),
        "stoppedAt": clean(e.get("stoppedAt"), 300), "nextUp": clean(e.get("nextUp"), 300),
        "spoken": clean(e.get("spoken"), 700), "tags": [clean(t, 40) for t in e.get("tags") or [] if isinstance(t, str)][:4],
        "frames": frames, "heroPath": hero if os.path.isfile(hero) and FRAME_RE.fullmatch(os.path.basename(hero)) else frames[-1]["path"],
        "audioPath": audio if os.path.isfile(audio) else "",
        "audioSeconds": num(data.get("audioSeconds"), 0, 600, 0) if os.path.isfile(audio) else 0,
    }
    return {"game": {"slug": "sample-000000", "name": clean(data.get("game"), 80) or "Sample", "art": ""},
            "episode": ep, "monitor": "", "away": int(num(data.get("away"), 0, 1e8, 0)),
            "episodes": int(num(data.get("episodes"), 1, 999, 1)), "sample": True}


def story_payload(store, slug, monitor=""):
    """The story so far, played like an episode: one frame from each."""
    game = store.game(slug)
    story = game.get("story") or {}
    eps = [e for e in store.episodes(slug) if e["status"] == "done"]
    if not story.get("story") or not eps:
        return None
    last = eps[-1]
    frames = []
    for e in eps[-12:]:
        v = episode_view(store, slug, e)
        if v["heroPath"]:
            frames.append({"file": os.path.basename(v["heroPath"]), "at": e["start"] - eps[0]["start"], "path": v["heroPath"]})
    audio = os.path.join(store.game_dir(slug), "story.wav")
    has_audio = story.get("audio") == "story.wav" and os.path.isfile(audio)
    ep = {
        "id": last["id"], "slug": slug, "number": len(eps), "start": eps[0]["start"], "end": last["end"],
        "played": sum(e["played"] for e in eps), "status": "done", "kind": "story",
        "title": "The story so far", "recap": clean(story.get("story"), 1600),
        "stoppedAt": clean(story.get("standing"), 400), "nextUp": last.get("nextUp", ""),
        "spoken": clean(story.get("spoken"), 900), "tags": [], "frames": frames,
        "heroPath": frames[-1]["path"] if frames else "",
        "audioPath": audio if has_audio else "", "audioSeconds": wav_seconds(audio) if has_audio else 0,
    }
    return {"game": {"slug": slug, "name": game["name"], "art": game["art"]}, "episode": ep,
            "monitor": monitor, "episodes": len(eps), "season": True}


# ------------------------------------------------------------------ voice

def sting(seconds, rate):
    """The bed under the narration: a low hit with a long tail and a quiet
    drone that fades out at the end. Floats in -1..1."""
    n = int(seconds * rate)
    out = [0.0] * n
    rnd = random.Random(7)
    lp = 0.0
    phase1 = phase2 = phase3 = 0.0
    for i in range(n):
        t = i / float(rate)
        # The hit: a falling sub tone with a saw edge, struck at 0.
        f = 38.0 + 30.0 * math.exp(-t * 3.0)
        phase1 += 2 * math.pi * f / rate
        hit_env = math.exp(-t * 1.15) * min(1.0, t / 0.012)
        hit = (math.sin(phase1) + 0.35 * math.sin(2 * phase1) + 0.12 * math.sin(3 * phase1)) * hit_env * 0.55
        # Air: a short noise burst, low-passed.
        lp += 0.035 * (rnd.uniform(-1, 1) - lp)
        air = lp * math.exp(-t * 4.0) * 2.2
        # The drone: two detuned low tones that swell in and fade at the end.
        phase2 += 2 * math.pi * 55.0 / rate
        phase3 += 2 * math.pi * 55.37 / rate
        swell = min(1.0, t / 2.5) * min(1.0, max(0.0, (seconds - t) / 2.0))
        drone = (math.sin(phase2) + math.sin(phase3)) * 0.045 * swell
        out[i] = hit + air + drone
    return out


def read_wav_mono(path):
    with wave.open(path, "rb") as w:
        rate, width, chans, frames = w.getframerate(), w.getsampwidth(), w.getnchannels(), w.getnframes()
        raw = w.readframes(frames)
    if width != 2:
        raise ValueError("16-bit only")
    vals = struct.unpack("<%dh" % (len(raw) // 2), raw)
    if chans > 1:
        vals = vals[::chans]
    return rate, [v / 32768.0 for v in vals]


def write_wav_mono(path, rate, samples):
    peak = max(1e-6, max(abs(s) for s in samples))
    gain = min(1.0, 0.92 / peak)
    data = struct.pack("<%dh" % len(samples), *(int(max(-1.0, min(1.0, s * gain)) * 32767) for s in samples))
    tmp = path + ".tmp"
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)
    os.replace(tmp, path)


def narrate(ctx, settings, text, out_path, lead=1.6, tail=2.2):
    """Piper reads the text over the sting. False when there's no voice."""
    piper = ctx.find_piper()
    model = ctx.voice_path(settings.get("voiceName") or DEFAULTS["voiceName"])
    text = clean(text, 900)
    if not piper or not model or not text:
        return False
    raw = out_path + ".raw.wav"
    p = ctx.run([piper, "-m", model, "-f", raw, "--length-scale", "1.08", "--sentence-silence", "0.5"],
                timeout=120, input=text)
    if not p or p.returncode != 0 or not os.path.isfile(raw):
        return False
    try:
        rate, voice = read_wav_mono(raw)
        bed = sting(lead + len(voice) / float(rate) + tail, rate)
        start = int(lead * rate)
        for i, v in enumerate(voice):
            bed[start + i] += v * 0.95
        write_wav_mono(out_path, rate, bed)
    except (OSError, ValueError, wave.Error, struct.error):
        try:
            os.replace(raw, out_path)
        except OSError:
            return False
    finally:
        try:
            os.remove(raw)
        except OSError:
            pass
    return os.path.isfile(out_path)


# --------------------------------------------------------------- payloads

def episode_view(store, slug, ep, with_frames=True):
    folder = store.episode_dir(slug, ep["id"])
    v = dict(ep)
    v["slug"] = slug
    v["dir"] = folder
    if with_frames:
        v["frames"] = [dict(f, path=os.path.join(folder, f["file"])) for f in ep["frames"]
                       if os.path.isfile(os.path.join(folder, f["file"]))]
    else:
        v.pop("frames", None)
    v["heroPath"] = os.path.join(folder, ep["hero"]) if ep.get("hero") and os.path.isfile(os.path.join(folder, ep["hero"])) else ""
    if not v["heroPath"] and with_frames and v["frames"]:
        v["heroPath"] = v["frames"][-1]["path"]
    v["audioPath"] = os.path.join(folder, "voice.wav") if ep.get("audio") and os.path.isfile(os.path.join(folder, "voice.wav")) else ""
    v["audioSeconds"] = wav_seconds(v["audioPath"]) if v["audioPath"] else 0
    return v


def wav_seconds(path):
    try:
        with wave.open(path, "rb") as w:
            return round(w.getnframes() / float(w.getframerate() or 1), 2)
    except (OSError, wave.Error, EOFError):
        return 0


def latest_done(eps):
    for e in reversed(eps):
        if e["status"] == "done":
            return e
    return None


def premiere_payload(store, slug, ep_id=None, monitor=""):
    game = store.game(slug)
    eps = store.episodes(slug)
    ep = next((e for e in eps if e["id"] == str(ep_id)), None) if ep_id else latest_done(eps)
    if not ep or ep["status"] != "done":
        return None
    return {"game": {"slug": slug, "name": game["name"], "art": game["art"]},
            "episode": episode_view(store, slug, ep), "monitor": monitor,
            "episodes": len([e for e in eps if e["status"] == "done"])}


def library(store):
    games = []
    for slug in store.slugs():
        eps = store.episodes(slug)
        if not eps:
            continue
        g = store.game(slug)
        latest = latest_done(eps) or eps[-1]
        games.append({
            "slug": slug, "name": g["name"], "art": g["art"], "appid": g["appid"],
            "episodes": len(eps), "played": sum(e["played"] for e in eps),
            "first": eps[0]["start"], "last": eps[-1]["end"],
            "latest": episode_view(store, slug, latest),
        })
    games.sort(key=lambda g: -g["last"])
    return games


# ----------------------------------------------------------------- watching

def gamemode_rules(ctx):
    """Game Mode's own 'Also count as games' rules, so both see the same games."""
    rules = ""
    man = read_json(ctx.gamemode_manifest, {})
    try:
        rules = man["barWidget"]["defaults"]["extraGames"]
    except (KeyError, TypeError):
        pass
    shell = read_json(ctx.shell_json, {})

    def walk(o):
        if isinstance(o, dict):
            if o.get("id") == "auxxed.gamemode" and isinstance(o.get("extraGames"), str):
                return o["extraGames"]
            for v in o.values():
                r = walk(v)
                if r is not None:
                    return r
        elif isinstance(o, list):
            for v in o:
                r = walk(v)
                if r is not None:
                    return r
        return None

    found = walk(shell)
    if isinstance(found, str):
        rules = found
    return [p.strip() for p in re.split(r"[\n,]", str(rules or "")) if p.strip() and not p.strip().startswith("#")][:20]


APP_CLASS = re.compile(r"steam_app_([0-9]{1,10})")
NOT_GAMES = {"steam", "steamwebhelper", "lutris", "heroic", "zenity", "yad", "kdialog", "org.omarchy.agent"}


def poll_snapshot(ctx):
    """Without Game Mode: the focused window if it looks like a game."""
    win = ctx.hypr_json("activewindow")
    if not isinstance(win, dict) or not win.get("address"):
        return {"type": "focus", "available": True, "focused": None, "fullscreen": None, "games": []}
    cls = str(win.get("class") or "")
    low = cls.lower()
    game = None
    m = APP_CLASS.fullmatch(low)
    if m:
        game = {"appid": m.group(1), "name": "Steam game %s" % m.group(1)}
    elif low == "gamescope" or (low.endswith(".exe") and len(low) > 4) or win.get("contentType") == "game":
        game = {"appid": "", "name": re.sub(r"\.exe$", "", cls, flags=re.I) or "Game"}
    if game is None or low in NOT_GAMES:
        return {"type": "focus", "available": True, "focused": None, "fullscreen": None, "games": []}
    game["key"] = ("steam:" + game["appid"]) if game["appid"] else "name:" + game["name"].lower()
    game.update({"class": cls, "pid": win.get("pid") if isinstance(win.get("pid"), int) else 0,
                 "fullscreen": bool(win.get("fullscreen")), "art": ""})
    return {"type": "focus", "available": True, "focused": game, "fullscreen": game if game["fullscreen"] else None,
            "games": [game["name"]]}


def clean_game(g):
    if not isinstance(g, dict):
        return None
    key = clean(g.get("key"), 120)
    name = clean(g.get("name"), 80)
    if not key or not name:
        return None
    appid = str(g.get("appid") or "")
    art = g.get("art") if isinstance(g.get("art"), str) and os.path.isabs(g.get("art") or "") else ""
    pid = g.get("pid") if isinstance(g.get("pid"), int) and not isinstance(g.get("pid"), bool) else 0
    return {"key": key, "name": name, "appid": appid if re.fullmatch(r"[0-9]{0,12}", appid) else "",
            "art": art, "pid": pid, "cls": clean(g.get("class"), 120), "fullscreen": bool(g.get("fullscreen"))}


class Daemon:
    """Sessions, frames and episodes. Everything that decides is driven by
    handle(snapshot, now) and tick(now) so the tests can play it."""

    def __init__(self, ctx, settings, out=None, worker=True):
        self.ctx = ctx
        self.store = Store(ctx)
        self.settings = clean_settings(settings)
        self.out = out or sys.stdout
        self.out_lock = threading.Lock()
        self.session = None
        self.gone_since = None
        self.focused = False
        self.last_status = None
        self.jobs = queue.Queue()
        self.writing = set()
        self.write_lock = threading.Lock()
        self.thread = None
        self.last_why = ""
        self.saved_seen = 0
        if worker:
            self.thread = threading.Thread(target=self.work, daemon=True)
            self.thread.start()

    # -- output

    def emit(self, obj):
        emit_to(self.out, obj, self.out_lock)

    def status(self, force=False):
        s = self.session
        with self.write_lock:
            writing = sorted(self.writing)
        st = {
            "type": "status",
            "session": None if not s else {
                "slug": s["slug"], "id": s["id"], "name": s["name"], "start": s["start"],
                "frames": len(s["frames"]), "paused": bool(s.get("paused")), "focused": self.focused,
                "recording": self.recording(), "skipped": bool(s.get("skipped")),
            },
            "writing": writing,
            "record": self.settings["record"],
            "writer": self.settings["writer"],
        }
        text = json.dumps(st, sort_keys=True)
        if force or text != self.last_status:
            self.last_status = text
            self.emit(st)

    def recording(self):
        s = self.session
        return bool(s and self.settings["record"] and not s.get("paused") and not s.get("skipped"))

    # -- the live session, kept on disk so a shell restart picks it back up

    def session_path(self):
        return os.path.join(self.ctx.state_dir, "session.json")

    def save_session(self):
        if self.session:
            self.saved_seen = self.session.get("seen", 0)
            write_atomic(self.session_path(), json.dumps(self.session, sort_keys=True))
        else:
            try:
                os.remove(self.session_path())
            except OSError:
                pass

    def load_session(self):
        s = read_json(self.session_path())
        if not isinstance(s, dict):
            return None
        try:
            s["start"] = int(s["start"])
            s["seen"] = int(s["seen"])
            if not SLUG_RE.fullmatch(s["slug"]) or not ID_RE.fullmatch(s["id"]):
                return None
            s["frames"] = [f for f in s.get("frames") or [] if isinstance(f, dict) and FRAME_RE.fullmatch(str(f.get("file")))]
        except (KeyError, TypeError, ValueError):
            return None
        return s

    def recover(self, now):
        """At start: a session left by the last run is continued if its game
        is still up (the next snapshot says), else closed. Never auto-uploads
        or retries episodes in the background: interrupted 'writing' episodes
        are returned to 'review' (when writer is enabled) or 'local'."""
        s = self.load_session()
        if s:
            self.session = s
            self.gone_since = s["seen"]
        fallback = "review" if writer_enabled(self.settings) else "local"
        for slug in self.store.slugs():
            for e in self.store.episodes(slug):
                if e["status"] == "writing":
                    st = "done" if e.get("writtenAt") else fallback
                    self.store.update(slug, e["id"], lambda ep, st=st: dict(ep, status=st))

    # -- snapshots

    def handle(self, snap, now):
        if not isinstance(snap, dict) or snap.get("type") != "focus":
            return
        focused = clean_game(snap.get("focused"))
        full = clean_game(snap.get("fullscreen"))
        names = [clean(n, 80) for n in snap.get("games") or [] if isinstance(n, str)]
        game = focused or full
        s = self.session
        if s:
            here = (focused and focused["key"] == s["key"]) or (full and full["key"] == s["key"]) or s["name"] in names
            if here:
                self.gone_since = None
                s["seen"] = int(now)
                was = self.focused
                self.focused = bool(focused and focused["key"] == s["key"])
                if self.focused and not was:
                    # Back in the game: the next frame waits a little.
                    s["next"] = max(s.get("next", 0), now + min(FIRST_FRAME, self.settings["interval"]))
                if focused and focused["key"] == s["key"]:
                    if focused["pid"]:
                        s["pid"] = focused["pid"]
                    if focused["cls"]:
                        s["cls"] = focused["cls"]
            elif focused and focused["key"] != s["key"]:
                # Another game took over.
                self.end_session(now)
            else:
                self.focused = False
                if self.gone_since is None:
                    self.gone_since = now
        if not self.session and game:
            self.start_session(game, now, focused is not None and focused["key"] == game["key"])
        self.status()

    def start_session(self, game, now, focused):
        slug = slug_for(game["key"])
        self.store.remember_game(slug, game["key"], game["name"], game["appid"], game["art"])
        eps = self.store.episodes(slug)
        self.session = {"slug": slug, "id": str(int(now)), "key": game["key"], "name": game["name"],
                        "start": int(now), "seen": int(now), "frames": [], "pid": game["pid"],
                        "cls": game["cls"], "next": now + FIRST_FRAME, "premiered": False,
                        "number": (max([e["number"] for e in eps]) + 1) if eps else 1}
        self.clear_pause()
        if skipped(self.settings, game["name"]):
            self.session["skipped"] = True
        prev = latest_done(eps)
        if self.settings["premiere"] and prev and now - prev["end"] >= self.settings["gapHours"] * 3600:
            self.session["premiered"] = True
            payload = premiere_payload(self.store, slug, prev["id"], self.monitor_name())
            if payload:
                payload["away"] = int(now - prev["end"])
                self.emit({"type": "premiere", "payload": payload})
        self.focused = focused
        self.gone_since = None
        self.save_session()

    def clear_pause(self):
        try:
            os.remove(os.path.join(self.ctx.state_dir, "pause"))
        except OSError:
            pass

    def monitor_name(self):
        win = self.ctx.hypr_json("activewindow")
        if isinstance(win, dict):
            mon = monitor_of(self.ctx, win)
            if mon and isinstance(mon.get("name"), str):
                return clean(mon["name"], 40)
        return ""

    def end_session(self, now):
        s = self.session
        self.session = None
        self.focused = False
        self.gone_since = None
        self.save_session()
        self.clear_pause()
        if not s:
            return
        end = min(int(now), int(s.get("seen", now)))
        played = max(0, end - s["start"])
        folder = self.store.episode_dir(s["slug"], s["id"])
        frames = [f for f in s["frames"] if os.path.isfile(os.path.join(folder, f["file"]))]
        long_enough = played >= self.settings["minMinutes"] * 60 and len(frames) >= 2
        if not long_enough or s.get("skipped"):
            shutil.rmtree(folder, ignore_errors=True)
            self.status(force=True)
            return
        selected = choose_frames(frames, MAX_SEND)
        keep_files = {f["file"] for f in selected}
        for f in frames:
            if f["file"] not in keep_files:
                try:
                    os.remove(os.path.join(folder, f["file"]))
                except OSError:
                    pass
        # Never send frames automatically when play ends. Stage the exact
        # candidate frames locally so the user can inspect/remove any frame
        # with overlays or notifications before explicitly approving send.
        status = "review" if writer_enabled(self.settings) else "local"
        ep = {
            "id": s["id"], "start": s["start"], "end": end, "played": played,
            "number": s.get("number", 1), "frames": selected, "status": status,
            "title": "Episode %d" % s.get("number", 1), "hero": selected[-1]["file"],
            "attempts": 0,
        }
        self.store.add(s["slug"], ep)
        self.emit({"type": "episode", "slug": s["slug"], "id": s["id"], "status": status})
        self.status(force=True)

    # -- time

    def tick(self, now):
        s = self.session
        if not s:
            return
        if self.gone_since is not None and now - self.gone_since >= GRACE:
            self.end_session(now)
            return
        if self.gone_since is None:
            s["seen"] = int(now)
            # So a crash or power cut loses a minute of play time at most.
            if s["seen"] - self.saved_seen >= SEEN_SAVE:
                self.save_session()
        if os.path.exists(os.path.join(self.ctx.state_dir, "pause")) != bool(s.get("paused")):
            s["paused"] = not s.get("paused")
            self.save_session()
            self.status()
        if self.focused and self.recording() and now >= s.get("next", 0):
            frame, why = capture(self.ctx, self.store, s, now)
            self.last_why = why
            jitter = random.uniform(-0.1, 0.1) * self.settings["interval"]
            s["next"] = now + self.settings["interval"] + jitter
            if frame:
                s["frames"].append(frame)
                kept, dropped = thin(s["frames"])
                s["frames"] = kept
                for f in dropped:
                    try:
                        os.remove(os.path.join(self.store.episode_dir(s["slug"], s["id"]), f["file"]))
                    except OSError:
                        pass
            self.save_session()
            self.status()

    # -- writing

    def queue(self, slug, ep_id, approved=False):
        if not writer_enabled(self.settings) or not approved:
            return False
        with self.write_lock:
            if (slug, ep_id) in self.writing:
                return False
            self.writing.add((slug, ep_id))
        self.jobs.put((slug, ep_id, True))
        return True

    def work(self):
        while True:
            item = self.jobs.get()
            if item is None:
                break
            slug, ep_id = item[0], item[1]
            approved = bool(item[2]) if len(item) > 2 else False
            status = "failed"
            try:
                require_writer(self.settings)
                write_episode(self.ctx, self.store, self.settings, slug, ep_id, approved=approved)
                status = "done"
            except (RuntimeError, OSError, ValueError) as e:
                msg = clean(str(e), 200)
                try:
                    self.store.update(slug, ep_id, lambda ep: write_failed(ep, msg))
                except (OSError, ValueError):
                    pass
            finally:
                with self.write_lock:
                    self.writing.discard((slug, ep_id))
            self.emit({"type": "episode", "slug": slug, "id": ep_id, "status": status})
            self.status(force=True)

    # -- the loop

    def run(self, max_seconds=None):
        parent = os.getppid()
        started = time.monotonic()
        self.recover(self.ctx.now())
        self.status(force=True)
        watcher = None
        buf = b""
        failures = 0
        next_check = 0.0
        last_poll = 0.0
        while True:
            if os.getppid() != parent or (max_seconds is not None and time.monotonic() - started > max_seconds):
                break
            if watcher is None and failures < 5 and os.path.isfile(self.ctx.gamemode_bridge):
                argv = [sys.executable or "/usr/bin/python3", "-I", "-S", self.ctx.gamemode_bridge, "watch"]
                for r in gamemode_rules(self.ctx):
                    argv += ["--rule", r]
                try:
                    watcher = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                               stdin=subprocess.DEVNULL)
                    buf = b""
                except OSError:
                    watcher = None
                    failures += 1
            now = self.ctx.now()
            wait = TICK
            if self.session and self.focused and self.recording():
                wait = max(0.2, min(TICK, self.session.get("next", now) - now))
            if watcher is not None:
                ready, _, _ = select.select([watcher.stdout], [], [], wait)
                if ready:
                    chunk = os.read(watcher.stdout.fileno(), 65536)
                    if not chunk:
                        watcher.wait()
                        watcher = None
                        failures += 1
                        time.sleep(2)
                        continue
                    failures = 0
                    buf += chunk
                    if len(buf) > LINE_MAX:
                        buf = b""
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        try:
                            self.handle(json.loads(line.decode("utf-8", "replace")), self.ctx.now())
                        except ValueError:
                            pass
            else:
                # Without Game Mode: look at the focused window every few seconds.
                time.sleep(min(wait, 3.0))
                if time.monotonic() - last_poll >= 3.0:
                    last_poll = time.monotonic()
                    self.handle(poll_snapshot(self.ctx), self.ctx.now())
            self.tick(self.ctx.now())
            if time.monotonic() >= next_check:
                next_check = time.monotonic() + ORPHAN_CHECK
        if watcher is not None:
            try:
                watcher.terminate()
            except OSError:
                pass


# ------------------------------------------------------------------- main

BOOL_FLAGS = frozenset({"--approve"})


def options(argv):
    pos, flags = [], {}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            pos.extend(argv[i + 1:])
            break
        if a in BOOL_FLAGS:
            flags[a[2:]] = True
            i += 1
            continue
        if a.startswith("--") and i + 1 < len(argv):
            flags[a[2:]] = argv[i + 1]
            i += 2
            continue
        pos.append(a)
        i += 1
    return pos, flags


def load_settings_arg(flags):
    raw = flags.get("settings")
    if raw:
        try:
            return clean_settings(json.loads(raw))
        except ValueError:
            pass
    return clean_settings({})


def main(argv, ctx=None, out=None):
    ctx = ctx or Ctx()
    out = out or sys.stdout
    if not argv:
        emit_to(out, {"ok": False, "error": "usage: daemon | list | game | premiere | drop-frame | write | rewrite | narrate | forget | story | pause | resume | status"})
        return 2
    cmd, rest = argv[0], argv[1:]
    pos, flags = options(rest)
    settings = load_settings_arg(flags)
    store = Store(ctx)
    if cmd == "daemon":
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        try:
            Daemon(ctx, settings, out).run()
        except (KeyboardInterrupt, BrokenPipeError, SystemExit):
            pass
        return 0
    try:
        if cmd == "list":
            result = {"ok": True, "games": library(store), "session": read_json(os.path.join(ctx.state_dir, "session.json"))}
            if isinstance(result["session"], dict):
                s = result["session"]
                result["session"] = {"slug": s.get("slug"), "name": clean(s.get("name"), 80), "start": s.get("start"),
                                     "frames": len(s.get("frames") or []), "paused": bool(s.get("paused"))}
        elif cmd == "game" and len(pos) == 1:
            g = store.game(pos[0])
            eps = store.episodes(pos[0])
            result = {"ok": True, "game": g, "episodes": [episode_view(store, pos[0], e) for e in reversed(eps)]}
        elif cmd == "premiere" and pos == ["sample"]:
            payload = sample_payload()
            result = {"ok": True, "payload": payload} if payload else {"ok": False, "error": "the sample is missing"}
        elif cmd == "premiere" and pos and pos[-1] == "story" and len(pos) <= 2:
            slug = pos[0] if len(pos) == 2 else None
            if slug is None:
                # The last game played that has its story written.
                lib = [g for g in library(store) if (store.game(g["slug"]).get("story") or {}).get("story")]
                slug = lib[0]["slug"] if lib else None
            payload = story_payload(store, slug) if slug else None
            result = {"ok": True, "payload": payload} if payload else {"ok": False, "error": "no story yet"}
        elif cmd == "premiere":
            slug = pos[0] if pos else None
            if slug is None:
                lib = [g for g in library(store) if g["latest"]["status"] == "done"]
                slug = lib[0]["slug"] if lib else None
            payload = premiere_payload(store, slug, pos[1] if len(pos) > 1 else None) if slug else None
            result = {"ok": bool(payload), "payload": payload} if payload else {"ok": False, "error": "no episode yet"}
        elif cmd == "drop-frame" and len(pos) == 3:
            ep = drop_frame(store, pos[0], pos[1], pos[2])
            result = {"ok": True, "episode": episode_view(store, pos[0], ep)}
        elif cmd in ("write", "rewrite") and len(pos) == 2:
            require_writer(settings)
            if not flags.get("approve"):
                raise RuntimeError("Review and approve the captured frames before sending them to Claude.")
            frame_files = None
            if "frames" in flags:
                raw_files = [x.strip() for x in str(flags["frames"] or "").split(",") if x.strip()]
                if not raw_files or any(not FRAME_RE.fullmatch(x) for x in raw_files):
                    raise ValueError("invalid frame list")
                frame_files = raw_files
            slug, ep_id = pos[0], pos[1]
            existing = next((e for e in store.episodes(slug) if e["id"] == ep_id), None)
            if existing is None:
                raise RuntimeError("no such episode")
            store.update(slug, ep_id, lambda e: dict(e, status="writing"))
            try:
                ep = write_episode(ctx, store, settings, slug, ep_id, tone=flags.get("tone"),
                                   approved=True, frame_files=frame_files)
            except (RuntimeError, ValueError, OSError) as e:
                msg = clean(str(e), 200)
                store.update(slug, ep_id, lambda ep_: write_failed(ep_, msg))
                raise
            result = {"ok": True, "episode": episode_view(store, slug, ep)}
        elif cmd == "narrate" and len(pos) == 2:
            ep = next((e for e in store.episodes(pos[0]) if e["id"] == pos[1]), None)
            if not ep or not ep.get("spoken"):
                result = {"ok": False, "error": "nothing to read"}
            else:
                ok = narrate(ctx, settings, ep["spoken"], os.path.join(store.episode_dir(pos[0], pos[1]), "voice.wav"))
                if ok:
                    store.update(pos[0], pos[1], lambda e: dict(e, audio="voice.wav"))
                result = {"ok": ok} if ok else {"ok": False, "error": "no voice (Piper from Switchboard)"}
        elif cmd == "forget" and len(pos) in (1, 2):
            if len(pos) == 2:
                store.update(pos[0], pos[1], lambda e: None)
                shutil.rmtree(store.episode_dir(pos[0], pos[1]), ignore_errors=True)
                result = {"ok": True}
            else:
                with store.lock():
                    shutil.rmtree(store.game_dir(pos[0]), ignore_errors=True)
                result = {"ok": True}
        elif cmd == "story" and len(pos) == 1:
            require_writer(settings)
            result = {"ok": True, "story": write_story(ctx, store, settings, pos[0])}
        elif cmd in ("pause", "resume"):
            path = os.path.join(private_dir(ctx.state_dir), "pause")
            if cmd == "pause":
                write_atomic(path, "1")
            else:
                try:
                    os.remove(path)
                except OSError:
                    pass
            result = {"ok": True, "paused": cmd == "pause"}
        elif cmd == "status":
            result = {"ok": True, "claude": bool(ctx.find_claude()), "piper": bool(ctx.find_piper()),
                      "voice": bool(ctx.voice_path(settings["voiceName"])), "grim": bool(ctx.which("grim")),
                      "magick": bool(ctx.which("magick")), "gamemode": os.path.isfile(ctx.gamemode_bridge),
                      "writer": settings["writer"], "games": len(store.slugs())}
        else:
            result = {"ok": False, "error": "unknown command"}
    except (RuntimeError, ValueError, OSError) as e:
        result = {"ok": False, "error": clean(str(e), 200)}
    emit_to(out, result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
