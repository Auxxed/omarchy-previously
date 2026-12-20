# Previously On…

**Come back to a game after a few days and get a TV-style "Previously on…" recap.**

While you play, this Omarchy shell plugin keeps a small picture of the game
window about once a minute in a local journal. By default, **everything stays
local** (*Episode writer: off*). If you enable Claude in the widget settings,
ended sessions are staged for review — frames are **never sent automatically**.
You inspect the captured thumbnails in the journal, remove any frame that
caught a notification or overlay, and explicitly click **Send frames to Claude**
to generate a title, recap, where you stopped, what was next, and local Piper
narration.

The next time you open that game, at least three hours later, the screen goes
dark for twenty seconds. **PREVIOUSLY ON**, the game's name and how long you've
been away appear, the session's best frames drift past, and the recap plays
with subtitles. It ends on where you stopped. Click to skip it.

Every episode is kept in a journal in the bar, so you can rewatch one or hear
the whole story of a game when you return after weeks away.

## What you get

- **The cold open.** A full-screen overlay on the game's monitor when you
  return after a gap: slow pans over the session's frames, narration,
  subtitles timed to the voice, then *Where you stopped* and *Next*.
- **The journal** (bar widget). Every game and its episodes, newest first.
  Each episode has a full-size frame preview, a thumbnail grid of every staged
  frame, per-frame removal before sending, and buttons to send reviewed frames
  to Claude, play a written recap, rewrite it, or forget it.
- **The story so far.** Every episode of a game condensed into one narrated
  recap with one frame per session, for after a long break.
- **Match reports.** Competitive and multiplayer sessions get a short match
  report instead of a story. Sandbox sessions get a plain summary.
- **Tones**: dark (the default), deadpan, hype, cozy, plain.
- **A sample episode** (from Graveyard Shift) ships with the plugin: *Watch a
  sample* in the empty journal, or `omarchy-shell previously sample`, shows
  what a recap looks like before your first one exists.

## How it knows you're playing

The plugin uses the Game Mode plugin's (`auxxed.gamemode`)
watcher when it's installed, so it recognises the same games: Steam, Lutris,
Heroic, emulators, and anything listed in Game Mode's *extra games*. Without
Game Mode, it polls the focused window for Steam games, gamescope and Windows
`.exe` windows.

A session starts when a game is focused and ends 90 seconds after the game
closes. Pictures are kept only while the game window is focused, the screen
isn't locked, and no floating/pinned window or transient overlay overlaps the
game window. Alt-tab away and nothing is captured. Sessions shorter than 8
minutes are thrown away.

## Privacy

- **Local-only by default (`Writer: off`).** Nothing leaves this computer out
  of the box. All outbound paths (`write`, `rewrite`, `story`, and daemon
  startup/recovery) strictly enforce the `writer` setting and are blocked when
  `writer` is `off`.
- **No automatic uploads — review before sending.** Even when you switch
  *Episode writer* to `claude`, ending a play session only stages up to 10
  candidate frames locally in `~/.local/share/auxxed.previously/`. Because
  compositor region capture can still include desktop notifications or overlays,
  the journal lets you inspect every staged frame at full size and delete any
  individual frame before explicitly clicking **Send frames to Claude** (or
  running `previously.py write SLUG ID --approve` with `writer: "claude"`).
- **Frames stay on this computer** in `~/.local/share/auxxed.previously/`.
  Extra intermediate frames are deleted when the session ends, and once an
  episode is written at most 8 key frames are kept.
- **When you explicitly send an episode to Claude**, only the reviewed frames
  (up to 10) go in one request via Claude Code (`claude -p`) with your own
  login, `--tools ""`, `--strict-mcp-config`, and `--no-session-persistence`.
- **Skip list**: games whose names match are never recorded (for example
  `Steam, Discord` or a game with personal information on screen).
- **Pause** (right-click the bar icon, or `P` in the journal) stops recording
  until the session ends.
- Narration is generated locally with Piper.

## Needs

- Omarchy (Quickshell shell), Hyprland
- `grim` (screenshots), `python3`, `pw-play` (PipeWire)
- **Claude Code** signed in, to write episodes (optional: *Writer: off*)
- **Piper** with a voice, for narration (optional). The plugin uses the copy
  installed by the Switchboard plugin (`auxxed.switchboard`),
  or `piper` on the `PATH` with voices in `~/.local/share/piper/voices`.
- ImageMagick (`magick`), optional, to skip black and repeated frames
- The Game Mode plugin (`auxxed.gamemode`), optional, for better game
  detection and cover art

## Install & Remove

```bash
omarchy plugin add https://github.com/Auxxed/omarchy-previously --enable
```

Or put this folder at `~/.config/omarchy/plugins/auxxed.previously`, then:

```bash
omarchy bar put auxxed.previously --section left
```

To remove the plugin:

```bash
omarchy plugin remove auxxed.previously
```

## Settings

Open the bar's settings for the widget:

| Setting | Default | |
| --- | --- | --- |
| Record | on | Keep frames while a game is focused |
| Every | 60 s | Time between frames (20–600) |
| Shortest session | 8 min | Shorter sessions leave nothing |
| Recap after | 3 h | The overlay plays when you return after this long (0 = always) |
| Recap on return | on | The full-screen overlay |
| Narration / Voice / Volume | on / en_US-ryan-high / 0.9 | Piper |
| Writer | off | Local-only by default; set `claude` to unlock manual review-and-send in the journal |
| Model | sonnet | haiku is faster, opus is slower and costs more |
| Tone | dark | dark, deadpan, hype, cozy, plain |
| Skip | | Comma-separated game names never recorded |
| Notify | on | A notification when an episode is written |
| Hide when idle | off | Hide the bar icon when no game is running |

## Keys (journal)

`↑ ↓` games · `← →` episodes · `Enter` play · `R` send / rewrite (when Claude writer is enabled) · `S` story so far ·
`P` pause · `X` forget (press twice)

## From the command line

```bash
omarchy-shell previously show            # replay the last episode
omarchy-shell previously sample          # the sample episode
omarchy-shell previously story ""        # the story so far of the last game
omarchy-shell previously skip            # stop the overlay
omarchy-shell previously pause           # stop recording this session
omarchy-shell previously status
```

The bridge also runs on its own:

```bash
python3 bridge/previously.py list        # games and their latest episode
python3 bridge/previously.py status      # what it can use (Claude, Piper, Game Mode)
```

## Tests

```bash
python3 -I tests/test_bridge.py          # sessions, capture, writing, commands (fakes, fake clock)
node tests/test_recap.js                 # what the overlay and journal show
```

## License

MIT
