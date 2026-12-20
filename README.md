# Previously On…

**Come back to a game after a few days and get a TV-style "Previously on…" recap.**

While you play, this Omarchy shell plugin keeps a small picture of the game
window about once a minute. When you stop, Claude looks at a handful of them
and writes the session up as an episode: a title, what happened, exactly where
you stopped, and what you were about to do. A narrator reads it over a short
sting.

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
  Each episode has a hero frame, the recap, a filmstrip of the key frames, and
  buttons to play it, rewrite it in another tone, or forget it.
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
closes. Pictures are kept only while the game window is focused and the screen
isn't locked. Alt-tab away and nothing is captured. Sessions shorter than 8
minutes are thrown away.

## Privacy

- **Frames stay on this computer** in `~/.local/share/auxxed.previously/`.
  Each episode keeps 8 frames at most; the rest are deleted once it's written.
- **To write an episode, up to 10 frames go to Claude**: one request per
  session, made by Claude Code (`claude -p`) with your own login. It uses no
  tools and saves no session.
- **Writer: off** keeps everything local: episodes are just frames, with no
  recap and no voice.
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
| Writer | Claude | `off` keeps everything local |
| Model | sonnet | haiku is faster, opus is slower and costs more |
| Tone | dark | dark, deadpan, hype, cozy, plain |
| Skip | | Comma-separated game names never recorded |
| Notify | on | A notification when an episode is written |
| Hide when idle | off | Hide the bar icon when no game is running |

## Keys (journal)

`↑ ↓` games · `← →` episodes · `Enter` play · `R` rewrite · `S` story so far ·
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
