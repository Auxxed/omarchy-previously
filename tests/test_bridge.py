#!/usr/bin/python3 -I
"""Previously On bridge tests: a fake desk (Hyprland, grim, magick, Claude,
Piper), a fake clock, real files in a temp dir. Run: python3 -I tests/test_bridge.py"""

import io
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import wave

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bridge"))
import previously as P  # noqa: E402


class Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def tiny_wav(path, seconds=1.0, rate=22050):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack("<%dh" % int(seconds * rate), *([1000, -1000] * int(seconds * rate / 2))))


class FakeCtx(P.Ctx):
    """A desk: one game window, grim that writes a file, magick signatures
    that the test chooses, and a Claude that answers what the test says."""

    def __init__(self, root):
        env = {"XDG_DATA_HOME": os.path.join(root, "data"), "XDG_STATE_HOME": os.path.join(root, "state"),
               "PATH": "/usr/bin"}
        super().__init__(env)
        self.root = root
        self.t = 1_800_000_000.0
        self.win = {"address": "0xabc", "pid": 4242, "class": "steam_app_42", "at": [0, 0], "size": [1920, 1080],
                    "monitor": 0, "workspace": {"id": 1}, "hidden": False, "fullscreen": 0}
        self.monitors = [{"id": 0, "name": "DP-3", "scale": 1.25}]
        self.clients = None
        self.layers = None
        self.is_locked = False
        self.sigs = []          # next magick signatures (bytes of 144), None = no magick
        self.calls = []
        self.claude_out = None  # dict for structured_output, or Exception
        self.claude_inputs = []
        self.grim_ok = True
        self.gamemode_bridge = os.path.join(root, "no-gamemode.py")
        self.gamemode_manifest = os.path.join(root, "gm-manifest.json")
        self.shell_json = os.path.join(root, "shell.json")
        self.switchboard_data = os.path.join(root, "switchboard")
        os.makedirs(os.path.join(self.switchboard_data, "voices"))
        os.makedirs(os.path.join(self.switchboard_data, "piper/bin"))
        open(os.path.join(self.switchboard_data, "voices/en_US-ryan-high.onnx"), "w").close()
        piper = os.path.join(self.switchboard_data, "piper/bin/piper")
        open(piper, "w").close()
        os.chmod(piper, 0o755)
        claude = os.path.join(root, "claude")
        open(claude, "w").close()
        os.chmod(claude, 0o755)
        self.claude_path = claude
        self.piper_ok = True

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def which(self, name):
        if name == "magick":
            return "/usr/bin/magick" if self.sigs is not None else None
        return "/usr/bin/" + name

    def locked(self):
        return self.is_locked

    def hypr_json(self, what):
        if what == "activewindow":
            return dict(self.win) if self.win else {}
        if what == "monitors":
            return self.monitors
        if what == "clients":
            return self.clients
        if what == "layers":
            return self.layers
        return None

    def find_claude(self):
        return self.claude_path

    def run(self, argv, timeout=10, input=None, cwd=None, env=None, binary=False):
        self.calls.append(list(argv))
        exe = os.path.basename(argv[3]) if argv[:1] == ["nice"] and len(argv) > 3 else os.path.basename(argv[0])
        if exe == "grim":
            if not self.grim_ok:
                return Proc(1)
            with open(argv[-1], "wb") as f:
                f.write(b"\xff\xd8fakejpeg" + str(self.t).encode())
            return Proc(0)
        if exe == "magick":
            if self.sigs:
                sig = self.sigs.pop(0)
            else:
                # A different picture each time, never dark.
                self.shots = getattr(self, "shots", 0) + 1
                sig = bytes([40 + (self.shots * 50) % 160]) * 144
            return Proc(0, sig)
        if exe == "piper":
            if not self.piper_ok:
                return Proc(1)
            out = argv[argv.index("-f") + 1]
            tiny_wav(out, 2.0)
            return Proc(0)
        if argv[0] == self.claude_path:
            self.claude_inputs.append(input)
            if isinstance(self.claude_out, Exception):
                return None
            lines = [json.dumps({"type": "system"})]
            if isinstance(self.claude_out, dict) and self.claude_out.get("__error__"):
                lines.append(json.dumps({"type": "result", "is_error": True, "result": self.claude_out["__error__"]}))
            else:
                lines.append(json.dumps({"type": "result", "is_error": False, "result": json.dumps(self.claude_out),
                                         "structured_output": self.claude_out}))
            return Proc(0, "\n".join(lines))
        return Proc(127)


GAME = {"key": "steam:42", "name": "Phantom Blade", "appid": "42", "class": "steam_app_42", "pid": 4242,
        "fullscreen": True, "art": ""}


def snap(game=GAME, focused=True):
    if game is None:
        return {"type": "focus", "available": True, "focused": None, "fullscreen": None, "games": []}
    return {"type": "focus", "available": True, "focused": game if focused else None,
            "fullscreen": game if game.get("fullscreen") else None, "games": [game["name"]]}


def answer(**over):
    out = {"title": "The Long Night", "recap": "You walked into the dark.", "stoppedAt": "At the gate.",
           "nextUp": "Open the gate.", "spoken": "Previously, on Phantom Blade... you walked into the dark.",
           "kind": "story", "heroFrame": 2, "keyFrames": [1, 2, 3], "tags": ["The Gate"]}
    out.update(over)
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="previously-test-")
        self.ctx = FakeCtx(self.tmp)
        self.out = io.StringIO()
        # Frames on the dot: no jitter, so counts are exact.
        self.uniform = P.random.uniform
        P.random.uniform = lambda a, b: 0.0

    def tearDown(self):
        P.random.uniform = self.uniform
        shutil.rmtree(self.tmp, ignore_errors=True)

    def daemon(self, **settings):
        return P.Daemon(self.ctx, settings, out=self.out, worker=False)

    def events(self, kind=None):
        out = [json.loads(l) for l in self.out.getvalue().splitlines() if l.strip()]
        return [e for e in out if kind is None or e.get("type") == kind]

    def play(self, d, minutes, step=30):
        end = self.ctx.t + minutes * 60
        while self.ctx.t < end:
            self.ctx.t += step
            d.tick(self.ctx.t)

    def session_of(self, d, minutes=10, **kw):
        d.handle(snap(**kw), self.ctx.t)
        self.play(d, minutes)
        d.handle(snap(None), self.ctx.t)
        self.ctx.t += P.GRACE + 1
        d.tick(self.ctx.t)
        slug = P.slug_for(GAME["key"])
        return slug, d.store.episodes(slug)


# ------------------------------------------------------------------ pure

class Pure(unittest.TestCase):
    def test_settings_clamped_and_checked(self):
        s = P.clean_settings({"interval": 5, "minMinutes": 9999, "gapHours": -3, "model": "gpt", "tone": "evil",
                              "voiceName": "../../etc/x", "writer": "rm -rf", "record": "yes", "skip": "a\x00b"})
        self.assertEqual(s["interval"], 20)
        self.assertEqual(s["minMinutes"], 240)
        self.assertEqual(s["gapHours"], 0)
        self.assertEqual(s["model"], "sonnet")
        self.assertEqual(s["tone"], "dark")
        self.assertEqual(s["voiceName"], "en_US-ryan-high")
        self.assertEqual(s["writer"], "off")
        self.assertIs(s["record"], True)
        self.assertNotIn("\x00", s["skip"])
        self.assertEqual(P.clean_settings(None), P.clean_settings({}))
        self.assertEqual(P.clean_settings({})["writer"], "off")
        self.assertEqual(P.clean_settings({"writer": "claude"})["writer"], "claude")
        self.assertEqual(P.clean_settings({"interval": float("nan")})["interval"], 60)

    def test_slug_is_safe_and_stable(self):
        for key in ["steam:42", "name:../../etc/passwd", "name:Café ☕ / game", "", "name:" + "x" * 500]:
            s = P.slug_for(key)
            self.assertRegex(s, P.SLUG_RE)
            self.assertEqual(s, P.slug_for(key))
        self.assertNotEqual(P.slug_for("name:a b"), P.slug_for("name:a-b"))

    def test_clean_strips_controls_and_direction_marks(self):
        self.assertEqual(P.clean("a‮b\x1bc\nd", 50), "a b c d")
        self.assertEqual(P.clean("x" * 500, 10), "x" * 10)
        self.assertEqual(P.clean(None), "")

    def test_choose_frames_keeps_the_end_and_spreads_the_rest(self):
        frames = [{"file": "%d.jpg" % i, "at": i * 60} for i in range(1, 41)]
        got = P.choose_frames(frames, 10)
        self.assertEqual(len(got), 10)
        self.assertEqual(got[-3:], frames[-3:])
        self.assertEqual(got[0], frames[0])
        ats = [f["at"] for f in got]
        self.assertEqual(ats, sorted(ats))
        self.assertEqual(P.choose_frames(frames[:5], 10), frames[:5])

    def test_thin_keeps_limit_start_and_dense_end(self):
        frames = [{"file": "%d.jpg" % i, "at": i * 60} for i in range(200)]
        kept, dropped = P.thin(frames, 120)
        self.assertEqual(len(kept), 120)
        self.assertEqual(len(dropped), 80)
        self.assertEqual(kept[0], frames[0])
        self.assertEqual(kept[-40:], frames[-40:])
        self.assertEqual([f["at"] for f in kept], sorted(f["at"] for f in kept))

    def test_clean_episode_rejects_bad_shapes(self):
        self.assertIsNone(P.clean_episode({"id": "../x", "start": 1, "end": 2}))
        self.assertIsNone(P.clean_episode({"id": "1800000000", "start": "x", "end": 2}))
        ep = P.clean_episode({"id": "1800000000", "start": 5, "end": 1, "frames": [
            {"file": "../../x.jpg", "at": 1}, {"file": "12.jpg", "at": "nope"}, {"file": "60.jpg", "at": 60}],
            "hero": "../../x.jpg", "status": "evil", "kind": "weird", "audio": "../x.wav",
            "title": "<b>T</b>‮", "tags": ["a", 3, "<img src=x>"]})
        self.assertEqual(ep["end"], ep["start"])
        self.assertEqual(ep["frames"], [{"file": "60.jpg", "at": 60}])
        self.assertNotIn("hero", ep)
        self.assertNotIn("kind", ep)
        self.assertNotIn("audio", ep)
        self.assertEqual(ep["status"], "local")
        self.assertEqual(ep["title"], "<b>T</b>")   # plain text: QML shows it as text
        self.assertEqual(ep["tags"], ["a", "<img src=x>"])
        self.assertEqual(P.clean_episode({"id": "1800000000", "start": 1, "end": 2, "status": "review"})["status"], "review")

    def test_apply_written_maps_frames(self):
        frames = [{"file": "%d.jpg" % (i * 60), "at": i * 60} for i in range(1, 21)]
        ep = {"number": 3, "frames": list(frames)}
        sent = P.choose_frames(frames)
        P.apply_written(ep, answer(heroFrame=99, keyFrames=[0, 2, 2, "x", 5, 11]), sent)
        files = [f["file"] for f in ep["frames"]]
        self.assertIn(sent[-1]["file"], files)            # where you stopped, always
        self.assertEqual(ep["hero"], sent[4]["file"])      # bad hero: the last good key frame
        self.assertEqual(len(files), len(set(files)))
        self.assertLessEqual(len(files), P.KEEP)
        self.assertEqual(files, sorted(files, key=lambda f: int(f[:-4])))

    def test_apply_written_caps_kept_frames(self):
        frames = [{"file": "%d.jpg" % (i * 60), "at": i * 60} for i in range(1, 11)]
        ep = {"number": 1, "frames": list(frames)}
        P.apply_written(ep, answer(heroFrame=5, keyFrames=list(range(1, 11))), frames)
        self.assertLessEqual(len(ep["frames"]), P.KEEP)
        self.assertIn("300.jpg", [f["file"] for f in ep["frames"]])
        self.assertIn("600.jpg", [f["file"] for f in ep["frames"]])

    def test_skip_list(self):
        s = P.clean_settings({"skip": "Call of Duty, cod"})
        self.assertTrue(P.skipped(s, "Call of Duty Modern Warfare 4"))
        self.assertFalse(P.skipped(s, "Codename X"))    # 3 letters only match whole names
        self.assertTrue(P.skipped(s, "COD"))

    def test_sentences_of_prompts(self):
        sp = P.system_prompt("Hellraiser", "dark")
        self.assertIn("Previously, on Hellraiser...", sp)
        self.assertIn("Never invent", sp)
        ep = {"start": 1_800_000_000, "number": 2, "played": 3000}
        prev = [{"start": 1_799_900_000, "number": 1, "title": "One", "recap": "R.", "stoppedAt": "S.", "nextUp": ""}]
        text = P.episode_prompt("G", ep, prev, [])
        self.assertIn("Episode 2", text)
        self.assertIn('"One"', text)
        self.assertIn("50 min", text)


# --------------------------------------------------------------- sessions

class Sessions(Base):
    def test_frames_only_while_focused_and_on_schedule(self):
        d = self.daemon(interval=60)
        d.handle(snap(), self.ctx.t)
        self.ctx.t += P.FIRST_FRAME - 5
        d.tick(self.ctx.t)
        self.assertEqual(len(d.session["frames"]), 0)
        self.ctx.t += 10
        d.tick(self.ctx.t)
        self.assertEqual(len(d.session["frames"]), 1)
        # Alt-tabbed away: nothing kept.
        d.handle(snap(focused=False), self.ctx.t)
        self.play(d, 5)
        self.assertEqual(len(d.session["frames"]), 1)
        self.assertIsNone(d.gone_since)
        d.handle(snap(), self.ctx.t)
        self.play(d, 5)
        self.assertEqual(len(d.session["frames"]), 6)

    def test_no_frames_when_locked_or_another_window(self):
        d = self.daemon()
        d.handle(snap(), self.ctx.t)
        self.ctx.is_locked = True
        self.play(d, 5)
        self.assertEqual(len(d.session["frames"]), 0)
        self.ctx.is_locked = False
        self.ctx.win = dict(self.ctx.win, pid=1, **{"class": "firefox"})
        self.play(d, 5)
        self.assertEqual(len(d.session["frames"]), 0)
        self.assertEqual(d.last_why, "not-focused")

    def test_dark_and_repeated_frames_are_dropped(self):
        d = self.daemon(interval=60)
        d.handle(snap(), self.ctx.t)
        self.ctx.sigs = [bytes([2]) * 144, bytes([100]) * 144, bytes([101]) * 144, bytes([180]) * 144]
        whys, kept = [], []
        for _ in range(4):
            self.ctx.t += 60
            frame, why = P.capture(self.ctx, d.store, d.session, self.ctx.t)
            whys.append(why)
            if frame:
                kept.append(frame)
        self.assertEqual(whys, ["dark", "kept", "same", "kept"])
        folder = d.store.episode_dir(d.session["slug"], d.session["id"])
        self.assertEqual(sorted(os.listdir(folder)), sorted(f["file"] for f in kept))

    def test_short_session_leaves_nothing(self):
        d = self.daemon(minMinutes=8)
        slug, eps = self.session_of(d, minutes=4)
        self.assertEqual(eps, [])
        self.assertFalse(os.path.isdir(os.path.join(d.store.game_dir(slug), str(int(1_800_000_000)))))

    def test_no_frames_when_occluded_by_floating_window_or_overlay(self):
        d = self.daemon()
        d.handle(snap(), self.ctx.t)
        # Overlapping floating window on same workspace blocks capture.
        self.ctx.clients = [
            dict(self.ctx.win),
            {"address": "0xdef", "mapped": True, "hidden": False, "visible": True,
             "floating": True, "pinned": False, "workspace": {"id": 1}, "at": [100, 100], "size": [400, 300]},
        ]
        self.ctx.t += 60
        frame, why = P.capture(self.ctx, d.store, d.session, self.ctx.t)
        self.assertIsNone(frame)
        self.assertEqual(why, "occluded")
        # Floating window on a different workspace does not block capture.
        self.ctx.clients[1]["workspace"] = {"id": 2}
        self.ctx.t += 60
        frame, why = P.capture(self.ctx, d.store, d.session, self.ctx.t)
        self.assertIsNotNone(frame)
        self.assertEqual(why, "kept")
        # Pinned window overlapping even a fullscreen game blocks capture.
        self.ctx.win["fullscreen"] = 1
        self.ctx.clients[1]["pinned"] = True
        self.ctx.t += 60
        frame, why = P.capture(self.ctx, d.store, d.session, self.ctx.t)
        self.assertIsNone(frame)
        self.assertEqual(why, "occluded")
        # Persistent shell chrome does not block capture; transient overlay does.
        self.ctx.clients = [dict(self.ctx.win)]
        self.ctx.layers = {"DP-3": {"levels": {
            "2": [{"namespace": "omarchy-bar", "x": 0, "y": 0, "w": 1920, "h": 26, "alpha": 1}],
            "3": [{"namespace": "omarchy-notifications", "x": 1400, "y": 0, "w": 520, "h": 1080, "alpha": 1}],
        }}}
        self.ctx.t += 60
        frame, why = P.capture(self.ctx, d.store, d.session, self.ctx.t)
        self.assertIsNotNone(frame)
        self.assertEqual(why, "kept")
        self.ctx.layers["DP-3"]["levels"]["3"].append(
            {"namespace": "dunst", "x": 1400, "y": 20, "w": 400, "h": 120, "alpha": 1}
        )
        self.ctx.t += 60
        frame, why = P.capture(self.ctx, d.store, d.session, self.ctx.t)
        self.assertIsNone(frame)
        self.assertEqual(why, "overlay")

    def test_session_becomes_staged_local_episode_after_grace_without_auto_upload(self):
        # Default settings: writer is off -> saved as local, nothing sent.
        d = self.daemon(minMinutes=8)
        d.handle(snap(), self.ctx.t)
        self.play(d, 12)
        d.handle(snap(None), self.ctx.t)
        self.ctx.t += P.GRACE - 5
        d.tick(self.ctx.t)
        self.assertIsNotNone(d.session)     # still in grace: a restart joins back
        d.handle(snap(), self.ctx.t)
        self.assertIsNone(d.gone_since)
        self.play(d, 2)
        d.handle(snap(None), self.ctx.t)
        self.ctx.t += P.GRACE + 1
        d.tick(self.ctx.t)
        slug = P.slug_for(GAME["key"])
        eps = d.store.episodes(slug)
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]["status"], "local")
        self.assertGreater(eps[0]["played"], 13 * 60)
        self.assertEqual(eps[0]["number"], 1)
        self.assertEqual(d.writing, set())
        self.assertEqual(self.ctx.claude_inputs, [])
        self.assertLessEqual(len(eps[0]["frames"]), P.MAX_SEND)
        folder = d.store.episode_dir(slug, eps[0]["id"])
        self.assertEqual(sorted(os.listdir(folder)), sorted(f["file"] for f in eps[0]["frames"]))
        self.assertFalse(os.path.exists(d.session_path()))

    def test_writer_claude_stages_for_review_and_never_auto_sends(self):
        d = self.daemon(writer="claude", minMinutes=8)
        slug, eps = self.session_of(d, minutes=15)
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]["status"], "review")
        self.assertEqual(d.writing, set())
        self.assertTrue(d.jobs.empty())
        self.assertEqual(self.ctx.claude_inputs, [])
        self.assertTrue(eps[0]["hero"])
        self.assertLessEqual(len(eps[0]["frames"]), P.MAX_SEND)
        folder = d.store.episode_dir(slug, eps[0]["id"])
        self.assertEqual(sorted(os.listdir(folder)), sorted(f["file"] for f in eps[0]["frames"]))

    def test_writer_off_keeps_frames_only(self):
        d = self.daemon(writer="off")
        slug, eps = self.session_of(d, minutes=10)
        self.assertEqual(eps[0]["status"], "local")
        self.assertEqual(d.writing, set())
        self.assertEqual(self.ctx.claude_inputs, [])
        self.assertTrue(eps[0]["hero"])

    def test_skip_list_keeps_nothing(self):
        d = self.daemon(skip="phantom")
        d.handle(snap(), self.ctx.t)
        self.assertTrue(d.session["skipped"])
        self.play(d, 10)
        self.assertEqual(d.session["frames"], [])

    def test_pause_flag_stops_frames_for_this_session_only(self):
        d = self.daemon()
        d.handle(snap(), self.ctx.t)
        P.main(["pause"], ctx=self.ctx, out=io.StringIO())
        self.play(d, 5)
        self.assertTrue(d.session["paused"])
        self.assertEqual(d.session["frames"], [])
        P.main(["resume"], ctx=self.ctx, out=io.StringIO())
        self.play(d, 3)
        self.assertGreater(len(d.session["frames"]), 0)
        P.main(["pause"], ctx=self.ctx, out=io.StringIO())
        d.handle(snap(None), self.ctx.t)
        self.ctx.t += P.GRACE + 1
        d.tick(self.ctx.t)
        self.assertFalse(os.path.exists(os.path.join(self.ctx.state_dir, "pause")))

    def test_another_game_takes_over(self):
        d = self.daemon()
        d.handle(snap(), self.ctx.t)
        self.play(d, 10)
        other = dict(GAME, key="name:other", name="Other", appid="", pid=7)
        d.handle(snap(other), self.ctx.t)
        self.assertEqual(d.session["name"], "Other")
        self.assertEqual(len(d.store.episodes(P.slug_for(GAME["key"]))), 1)

    def test_frames_thin_in_long_sessions(self):
        d = self.daemon(interval=20)
        d.handle(snap(), self.ctx.t)
        self.ctx.sigs = None   # no magick: every frame kept
        self.play(d, 60, step=20)
        self.assertLessEqual(len(d.session["frames"]), P.MAX_FRAMES)
        folder = d.store.episode_dir(d.session["slug"], d.session["id"])
        self.assertEqual(len(os.listdir(folder)), len(d.session["frames"]))

    def test_shell_restart_continues_the_session(self):
        d = self.daemon()
        d.handle(snap(), self.ctx.t)
        self.play(d, 6)
        frames = len(d.session["frames"])
        # The shell restarts: a new daemon picks the session up.
        d2 = self.daemon()
        d2.recover(self.ctx.t)
        self.assertEqual(len(d2.session["frames"]), frames)
        d2.handle(snap(), self.ctx.t + 5)
        self.assertIsNone(d2.gone_since)
        self.play(d2, 6)
        self.assertGreater(len(d2.session["frames"]), frames)

    def test_session_left_by_a_crash_is_closed(self):
        d = self.daemon()
        d.handle(snap(), self.ctx.t)
        self.play(d, 12)
        seen = d.session["seen"]
        self.ctx.t += 3600         # the shell was down for an hour
        d2 = self.daemon()
        d2.recover(self.ctx.t)
        d2.handle(snap(None), self.ctx.t)
        d2.tick(self.ctx.t)
        eps = d2.store.episodes(P.slug_for(GAME["key"]))
        self.assertEqual(len(eps), 1)
        self.assertLessEqual(seen - eps[0]["end"], P.SEEN_SAVE)
        self.assertGreater(eps[0]["played"], 11 * 60)


# ------------------------------------------------------------- premieres

class Premieres(Base):
    def write(self, d, slug, ep):
        self.ctx.claude_out = answer()
        settings = dict(d.settings, writer="claude")
        return P.write_episode(self.ctx, d.store, settings, slug, ep["id"], approved=True)

    def test_premiere_after_a_gap_only(self):
        d = self.daemon(gapHours=3)
        slug, eps = self.session_of(d, minutes=10)
        self.write(d, slug, eps[0])
        self.ctx.t += 3600
        d.handle(snap(), self.ctx.t)
        self.assertEqual(self.events("premiere"), [])
        self.play(d, 1)
        d.handle(snap(None), self.ctx.t)
        self.ctx.t += P.GRACE + 1
        d.tick(self.ctx.t)
        self.ctx.t += 4 * 3600
        d.handle(snap(), self.ctx.t)
        prem = self.events("premiere")
        self.assertEqual(len(prem), 1)
        p = prem[0]["payload"]
        self.assertEqual(p["game"]["name"], "Phantom Blade")
        self.assertEqual(p["episode"]["title"], "The Long Night")
        self.assertEqual(p["monitor"], "DP-3")
        self.assertGreater(p["away"], 4 * 3600 - 1)
        self.assertTrue(p["episode"]["heroPath"].startswith(self.ctx.data_dir))
        self.assertTrue(p["episode"]["audioPath"].endswith("voice.wav"))
        self.assertGreater(p["episode"]["audioSeconds"], 2)

    def test_no_premiere_without_a_written_episode_or_when_off(self):
        d = self.daemon(gapHours=0)
        self.session_of(d, minutes=10)     # left "writing"
        self.ctx.t += 86400
        d.handle(snap(), self.ctx.t)
        self.assertEqual(self.events("premiere"), [])
        self.out.seek(0)
        self.out.truncate(0)
        d2 = self.daemon(premiere=False, gapHours=0)
        slug = P.slug_for(GAME["key"])
        self.write(d2, slug, d2.store.episodes(slug)[0])
        d.end_session(self.ctx.t)
        self.ctx.t += 86400
        d2.handle(snap(), self.ctx.t)
        self.assertEqual(self.events("premiere"), [])


# ---------------------------------------------------------------- writing

class Lock(unittest.TestCase):
    """Omarchy locks inside the shell: there is no hyprlock process to find."""

    def ctx(self, shell="false", blockers=("WINDOWED", "CANDIDATE"), hyprlock=False):
        class Desk(P.Ctx):
            def hypr_json(self, what):
                return [{"id": 0, "solitaryBlockedBy": list(blockers)}] if what == "monitors" else None

            def run(self, argv, **kw):
                if os.path.basename(argv[0]) == "omarchy-shell" and argv[1:] == ["lock", "isLocked"]:
                    return Proc(0, shell + "\n") if shell is not None else None
                if argv[0] == "pgrep":
                    return Proc(0, "77\n") if hyprlock else Proc(1)
                return Proc(127)
        return Desk({})

    def test_the_shell_lock_counts(self):
        self.assertTrue(self.ctx(shell="true").locked())
        self.assertTrue(self.ctx(shell=None, blockers=["LOCK"]).locked())
        self.assertTrue(self.ctx(hyprlock=True).locked())
        self.assertFalse(self.ctx().locked())
        self.assertFalse(self.ctx(shell=None).locked())


class Writing(Base):
    def test_a_failed_rewrite_keeps_the_episode_that_was_there(self):
        d = self.daemon(writer="claude")
        slug, eps = self.session_of(d, minutes=10)
        self.ctx.claude_out = answer(title="Kept")
        written = P.write_episode(self.ctx, d.store, d.settings, slug, eps[0]["id"], approved=True)
        self.ctx.claude_out = {"__error__": "You've hit your 5-hour limit"}
        out = io.StringIO()
        rc = P.main(["rewrite", slug, written["id"], "--approve", "--settings", json.dumps({"writer": "claude"})],
                    self.ctx, out)
        self.assertEqual(rc, 1)
        self.assertIn("5-hour limit", json.loads(out.getvalue())["error"])
        ep = d.store.episodes(slug)[0]
        self.assertEqual((ep["status"], ep["title"], ep["audio"]), ("done", "Kept", "voice.wav"))
        # Cut off mid-rewrite (a shell reload): still the written episode.
        d.store.update(slug, ep["id"], lambda e: dict(e, status="writing"))
        self.daemon(writer="claude").recover(self.ctx.t)
        self.assertEqual(d.store.episodes(slug)[0]["status"], "done")
        # The daemon's own worker leaves it alone as well.
        d.jobs.put((slug, ep["id"], True))
        d.jobs.put(None)
        d.work()
        self.assertEqual(d.store.episodes(slug)[0]["status"], "done")

    def test_write_episode_requires_writer_enabled_and_approval(self):
        d = self.daemon(writer="off")
        slug, eps = self.session_of(d, minutes=10)
        self.ctx.claude_out = answer()
        with self.assertRaisesRegex(RuntimeError, "writer is off"):
            P.write_episode(self.ctx, d.store, d.settings, slug, eps[0]["id"], approved=True)
        with self.assertRaisesRegex(RuntimeError, "writer is off"):
            P.claude_json(self.ctx, d.settings, "s", [], P.SCHEMA)
        enabled = P.clean_settings({"writer": "claude"})
        with self.assertRaisesRegex(RuntimeError, "Review and approve"):
            P.write_episode(self.ctx, d.store, enabled, slug, eps[0]["id"], approved=False)
        self.assertEqual(self.ctx.claude_inputs, [])

    def test_write_episode_keeps_shown_frames_and_voices_it(self):
        d = self.daemon(writer="claude")
        slug, eps = self.session_of(d, minutes=15)
        folder = d.store.episode_dir(slug, eps[0]["id"])
        before = len(os.listdir(folder))
        self.assertGreater(before, 6)
        self.ctx.claude_out = answer(title="T‮itle", heroFrame=2, keyFrames=[1, 2])
        ep = P.write_episode(self.ctx, d.store, d.settings, slug, eps[0]["id"], approved=True)
        self.assertEqual(ep["status"], "done")
        self.assertEqual(ep["title"], "T itle")
        self.assertEqual(ep["audio"], "voice.wav")
        names = sorted(os.listdir(folder))
        self.assertIn("voice.wav", names)
        self.assertEqual(len(names) - 1, len(ep["frames"]))
        self.assertLessEqual(len(ep["frames"]), 3)
        # One turn, images inline, no tools, nothing saved.
        argv = next(c for c in self.ctx.calls if c[0] == self.ctx.claude_path)
        for flag in ["--tools", "--no-session-persistence", "--strict-mcp-config", "--json-schema"]:
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        msg = json.loads(self.ctx.claude_inputs[0])
        kinds = [c["type"] for c in msg["message"]["content"]]
        self.assertGreaterEqual(kinds.count("image"), 3)
        self.assertLessEqual(kinds.count("image"), P.MAX_SEND)

    def test_previous_episodes_go_along_for_continuity(self):
        d = self.daemon(writer="claude")
        slug, eps = self.session_of(d, minutes=10)
        self.ctx.claude_out = answer(title="First Night")
        P.write_episode(self.ctx, d.store, d.settings, slug, eps[0]["id"], approved=True)
        self.ctx.t += 86400
        slug, eps = self.session_of(d, minutes=10)
        self.assertEqual(eps[-1]["number"], 2)
        self.ctx.claude_out = answer(title="Second Night")
        P.write_episode(self.ctx, d.store, d.settings, slug, eps[-1]["id"], approved=True)
        msg = json.loads(self.ctx.claude_inputs[-1])
        self.assertIn('"First Night"', msg["message"]["content"][0]["text"])

    def test_recover_never_auto_queues_or_sends_outbound(self):
        d = self.daemon(writer="off")
        slug, eps = self.session_of(d, minutes=10)
        ep_id = eps[0]["id"]
        # Simulate stale "writing" and "failed" states left on disk.
        d.store.update(slug, ep_id, lambda e: dict(e, status="writing"))
        d_off = self.daemon(writer="off")
        d_off.recover(self.ctx.t)
        self.assertEqual(d_off.writing, set())
        self.assertTrue(d_off.jobs.empty())
        self.assertEqual(d_off.store.episodes(slug)[0]["status"], "local")
        # Even with writer=claude, recover never auto-sends stale writing or failed episodes.
        d.store.update(slug, ep_id, lambda e: dict(e, status="writing"))
        d_on = self.daemon(writer="claude")
        d_on.recover(self.ctx.t)
        self.assertEqual(d_on.writing, set())
        self.assertTrue(d_on.jobs.empty())
        self.assertEqual(d_on.store.episodes(slug)[0]["status"], "review")
        d.store.update(slug, ep_id, lambda e: dict(e, status="failed", attempts=1, error="x"))
        d_on2 = self.daemon(writer="claude")
        d_on2.recover(self.ctx.t)
        self.assertEqual(d_on2.writing, set())
        self.assertTrue(d_on2.jobs.empty())
        self.assertEqual(self.ctx.claude_inputs, [])

    def test_queue_and_work_block_when_writer_off_or_unapproved(self):
        d_off = self.daemon(writer="off")
        slug, eps = self.session_of(d_off, minutes=10)
        ep_id = eps[0]["id"]
        self.assertFalse(d_off.queue(slug, ep_id, approved=True))
        self.assertEqual(d_off.writing, set())
        self.assertTrue(d_off.jobs.empty())
        # Even if a job were injected directly into d_off.jobs, work() refuses and never invokes Claude.
        d_off.jobs.put((slug, ep_id, True))
        d_off.jobs.put(None)
        d_off.work()
        self.assertEqual(self.ctx.claude_inputs, [])
        self.assertEqual(d_off.store.episodes(slug)[0]["status"], "failed")
        self.assertIn("writer is off", d_off.store.episodes(slug)[0]["error"].lower())
        # With writer=claude, unapproved jobs are also rejected by both queue() and work().
        d_on = self.daemon(writer="claude")
        self.assertFalse(d_on.queue(slug, ep_id, approved=False))
        self.assertEqual(d_on.writing, set())
        self.assertTrue(d_on.jobs.empty())
        d_on.jobs.put((slug, ep_id, False))
        d_on.jobs.put(None)
        d_on.work()
        self.assertEqual(self.ctx.claude_inputs, [])
        self.assertIn("review and approve", d_on.store.episodes(slug)[0]["error"].lower())

    def test_claude_errors(self):
        enabled = P.clean_settings({"writer": "claude", "model": "sonnet"})
        self.ctx.claude_out = TimeoutError()
        with self.assertRaises(RuntimeError):
            P.claude_json(self.ctx, enabled, "s", [], P.SCHEMA)
        self.ctx.claude_out = {"__error__": "boom"}
        with self.assertRaisesRegex(RuntimeError, "boom"):
            P.claude_json(self.ctx, enabled, "s", [], P.SCHEMA)
        self.ctx.claude_path = None
        self.ctx.find_claude = lambda: None
        with self.assertRaisesRegex(RuntimeError, "isn't installed"):
            P.claude_json(self.ctx, enabled, "s", [], P.SCHEMA)

    def test_no_voice_is_fine(self):
        self.ctx.piper_ok = False
        d = self.daemon(writer="claude")
        slug, eps = self.session_of(d, minutes=10)
        self.ctx.claude_out = answer()
        ep = P.write_episode(self.ctx, d.store, d.settings, slug, eps[0]["id"], approved=True)
        self.assertEqual(ep["status"], "done")
        self.assertNotIn("audio", ep)

    def test_narration_has_lead_and_tail(self):
        out = os.path.join(self.tmp, "n.wav")
        self.assertTrue(P.narrate(self.ctx, P.clean_settings({}), "Previously, on it.", out))
        self.assertAlmostEqual(P.wav_seconds(out), 2.0 + 1.6 + 2.2, delta=0.1)
        self.assertFalse(os.path.exists(out + ".raw.wav"))

    def test_story_so_far(self):
        d = self.daemon(writer="claude")
        for title in ("One", "Two"):
            slug, eps = self.session_of(d, minutes=10)
            self.ctx.claude_out = answer(title=title)
            P.write_episode(self.ctx, d.store, d.settings, slug, eps[-1]["id"], approved=True)
            self.ctx.t += 86400
        # Blocked when writer is off.
        with self.assertRaisesRegex(RuntimeError, "writer is off"):
            P.write_story(self.ctx, d.store, P.clean_settings({"writer": "off"}), slug)
        self.ctx.claude_out = {"story": "It all went dark.", "standing": "At the gate.", "spoken": "The story so far..."}
        st = P.write_story(self.ctx, d.store, d.settings, slug)
        self.assertEqual(st["episodes"], 2)
        self.assertEqual(st["audio"], "story.wav")
        p = P.story_payload(d.store, slug)
        self.assertTrue(p["season"])
        self.assertEqual(len(p["episode"]["frames"]), 2)
        self.assertTrue(p["episode"]["audioPath"].endswith("story.wav"))
        self.assertIn("Two", json.loads(self.ctx.claude_inputs[-1])["message"]["content"][0]["text"])
        # From the desk: the last game with a story, no slug needed.
        out = io.StringIO()
        self.assertEqual(P.main(["premiere", "story"], ctx=self.ctx, out=out), 0)
        self.assertEqual(json.loads(out.getvalue())["payload"]["game"]["slug"], slug)


# ---------------------------------------------------------------- commands

class Commands(Base):
    def cmd(self, *argv):
        out = io.StringIO()
        rc = P.main(list(argv), ctx=self.ctx, out=out)
        return rc, json.loads(out.getvalue())

    def test_list_game_forget(self):
        d = self.daemon(writer="claude")
        slug, eps = self.session_of(d, minutes=10)
        self.ctx.claude_out = answer()
        P.write_episode(self.ctx, d.store, d.settings, slug, eps[0]["id"], approved=True)
        rc, lib = self.cmd("list")
        self.assertEqual(rc, 0)
        self.assertEqual(lib["games"][0]["name"], "Phantom Blade")
        self.assertEqual(lib["games"][0]["latest"]["title"], "The Long Night")
        rc, g = self.cmd("game", slug)
        self.assertEqual(g["episodes"][0]["id"], eps[0]["id"])
        rc, p = self.cmd("premiere")
        self.assertTrue(p["ok"])
        rc, _ = self.cmd("forget", slug, eps[0]["id"])
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(d.store.episode_dir(slug, eps[0]["id"])))
        rc, lib = self.cmd("list")
        self.assertEqual(lib["games"], [])
        rc, _ = self.cmd("forget", slug)
        self.assertFalse(os.path.exists(d.store.game_dir(slug)))

    def test_drop_frame_and_approved_subset_send(self):
        d = self.daemon(writer="claude")
        slug, eps = self.session_of(d, minutes=10)
        ep = eps[0]
        ep_id = ep["id"]
        frames_before = [f["file"] for f in ep["frames"]]
        self.assertGreaterEqual(len(frames_before), 4)
        # Drop the last (hero) frame locally before sending.
        dropped = frames_before[-1]
        rc, res = self.cmd("drop-frame", slug, ep_id, dropped)
        self.assertEqual(rc, 0)
        self.assertTrue(res["ok"])
        self.assertFalse(os.path.exists(d.store.frame_path(slug, ep_id, dropped)))
        remaining = [f["file"] for f in d.store.episodes(slug)[0]["frames"]]
        self.assertNotIn(dropped, remaining)
        self.assertEqual(d.store.episodes(slug)[0]["hero"], remaining[-1])
        # Send only a 2-frame reviewed subset with explicit approval.
        chosen = remaining[:2]
        self.ctx.claude_out = answer(heroFrame=1, keyFrames=[1, 2])
        rc, res = self.cmd("write", slug, ep_id, "--approve", "--frames", ",".join(chosen),
                           "--settings", json.dumps({"writer": "claude"}))
        self.assertEqual(rc, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["episode"]["status"], "done")
        msg = json.loads(self.ctx.claude_inputs[-1])
        self.assertEqual([c["type"] for c in msg["message"]["content"]].count("image"), 2)

    def test_cli_outbound_commands_blocked_when_writer_off_or_unapproved(self):
        d = self.daemon(writer="claude")
        slug, eps = self.session_of(d, minutes=10)
        ep_id = eps[0]["id"]
        self.ctx.claude_out = answer()
        # Default settings (omitted --settings -> writer=off) block write, rewrite, story.
        for argv in (
            ["write", slug, ep_id, "--approve"],
            ["rewrite", slug, ep_id, "--approve"],
            ["write", slug, ep_id, "--approve", "--settings", json.dumps({"writer": "off"})],
            ["rewrite", slug, ep_id, "--approve", "--settings", json.dumps({"writer": "off"})],
            ["story", slug],
            ["story", slug, "--settings", json.dumps({"writer": "off"})],
        ):
            rc, out = self.cmd(*argv)
            self.assertEqual(rc, 1, argv)
            self.assertFalse(out["ok"], argv)
            self.assertIn("writer is off", out["error"].lower())
        # Episode status was not mutated to "writing".
        self.assertEqual(d.store.episodes(slug)[0]["status"], "review")
        # Even with writer=claude, missing --approve blocks write & rewrite.
        for argv in (
            ["write", slug, ep_id, "--settings", json.dumps({"writer": "claude"})],
            ["rewrite", slug, ep_id, "--settings", json.dumps({"writer": "claude"})],
        ):
            rc, out = self.cmd(*argv)
            self.assertEqual(rc, 1, argv)
            self.assertFalse(out["ok"], argv)
            self.assertIn("review and approve", out["error"].lower())
        self.assertEqual(d.store.episodes(slug)[0]["status"], "review")
        self.assertEqual(self.ctx.claude_inputs, [])
        # On Claude error during approved write, episode is marked failed (never stuck in writing).
        self.ctx.claude_out = {"__error__": "rate limit"}
        rc, out = self.cmd("write", slug, ep_id, "--approve", "--settings", json.dumps({"writer": "claude"}))
        self.assertEqual(rc, 1)
        self.assertFalse(out["ok"])
        self.assertEqual(d.store.episodes(slug)[0]["status"], "failed")
        self.assertIn("rate limit", d.store.episodes(slug)[0]["error"])

    def test_bad_names_are_refused(self):
        for argv in (["game", "../../x"], ["forget", "../.."], ["forget", "ok-slug", "../1"],
                     ["drop-frame", "ok-slug", "1800000000", "../1.jpg"],
                     ["rewrite", "a", "b", "--approve", "--settings", json.dumps({"writer": "claude"})],
                     ["write", "ok-slug", "1800000000", "--approve", "--frames", "../1.jpg",
                      "--settings", json.dumps({"writer": "claude"})],
                     ["narrate", "x/y", "1"], ["nope"]):
            rc, out = self.cmd(*argv)
            self.assertEqual(rc, 1, argv)
            self.assertFalse(out["ok"])
        self.assertTrue(os.path.isdir(self.tmp))

    def test_voices_from_piper_folder_too(self):
        shutil.rmtree(os.path.join(self.ctx.switchboard_data, "voices"))
        self.assertIsNone(self.ctx.voice_path("en_US-ryan-high"))
        vdir = os.path.join(self.tmp, "data", "piper", "voices")
        os.makedirs(vdir)
        open(os.path.join(vdir, "en_GB-alan-low.onnx"), "w").close()
        self.assertEqual(self.ctx.voice_path("en_US-ryan-high"), os.path.join(vdir, "en_GB-alan-low.onnx"))

    def test_sample_plays_from_the_plugin_folder(self):
        rc, p = self.cmd("premiere", "sample")
        self.assertEqual(rc, 0)
        p = p["payload"]
        self.assertTrue(p["sample"])
        self.assertEqual(p["game"]["name"], "Graveyard Shift")
        root = P.SAMPLE_DIR + os.sep
        self.assertGreaterEqual(len(p["episode"]["frames"]), 3)
        for f in p["episode"]["frames"]:
            self.assertTrue(f["path"].startswith(root) and os.path.isfile(f["path"]))
        self.assertTrue(p["episode"]["heroPath"].startswith(root))
        self.assertTrue(p["episode"]["audioPath"].endswith("/voice.ogg"))
        self.assertGreater(p["episode"]["audioSeconds"], 10)
        self.assertTrue(p["episode"]["spoken"].startswith("Previously, on Graveyard Shift"))
        self.assertFalse(os.path.exists(self.ctx.data_dir))   # nothing written to the journal

    def test_status(self):
        rc, st = self.cmd("status")
        self.assertTrue(st["ok"])
        self.assertTrue(st["claude"])
        self.assertTrue(st["voice"])
        self.assertFalse(st["gamemode"])

    def test_gamemode_rules_follow_its_settings(self):
        with open(self.ctx.gamemode_manifest, "w") as f:
            json.dump({"barWidget": {"defaults": {"extraGames": "cmd:a = A, # off"}}}, f)
        self.assertEqual(P.gamemode_rules(self.ctx), ["cmd:a = A"])
        with open(self.ctx.shell_json, "w") as f:
            json.dump({"bar": {"layout": {"left": [{"id": "auxxed.gamemode", "extraGames": "cmd:b\ncmd:c = C"}]}}}, f)
        self.assertEqual(P.gamemode_rules(self.ctx), ["cmd:b", "cmd:c = C"])

    def test_poll_snapshot_without_gamemode(self):
        self.ctx.win = dict(self.ctx.win, **{"class": "steam_app_99"})
        s = P.poll_snapshot(self.ctx)
        self.assertEqual(s["focused"]["key"], "steam:99")
        self.ctx.win = dict(self.ctx.win, **{"class": "firefox"})
        self.assertIsNone(P.poll_snapshot(self.ctx)["focused"])
        self.ctx.win = dict(self.ctx.win, **{"class": "Game.exe"})
        self.assertEqual(P.poll_snapshot(self.ctx)["focused"]["name"], "Game")


if __name__ == "__main__":
    unittest.main(verbosity=1)
