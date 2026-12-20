// Recap.js tests (the QML side's checks and timing). Run: node tests/test_recap.js
"use strict"
const fs = require("fs")
const path = require("path")
const assert = require("assert")

const src = fs.readFileSync(path.join(__dirname, "..", "Recap.js"), "utf8").replace(".pragma library", "")
const names = [...src.matchAll(/^function (\w+)/gm)].map(m => m[1]).concat(["GLYPH", "LEAD_MS", "TAIL_MS", "CAPTION_MAX"])
const R = new Function(src + "\nreturn {" + names.join(",") + "}")()

const ROOT = "/home/u/.local/share/auxxed.previously/"
const G = ROOT + "games/hades-ab12cd/"
let failed = 0, ran = 0
function test(name, fn) {
  ran++
  try { fn(); } catch (e) { failed++; console.log("FAIL " + name + "\n  " + (e.stack || e).split("\n").slice(0, 3).join("\n  ")) }
}

function episode(over) {
  return Object.assign({
    id: "1800000000", slug: "hades-ab12cd", number: 4, start: 1800000000, end: 1800003600, played: 3600,
    status: "done", title: "Out of Tartarus", recap: "You climbed.", stoppedAt: "At the gate.", nextUp: "",
    spoken: "Previously, on Hades... you climbed.", kind: "story", tags: ["Tartarus"],
    frames: [{ path: G + "1800000000/600.jpg", at: 600 }, { path: G + "1800000000/60.jpg", at: 60 }],
    heroPath: G + "1800000000/600.jpg", audioPath: G + "1800000000/voice.wav", audioSeconds: 20
  }, over || {})
}

// ------------------------------------------------------------ plain text

test("plain strips controls, direction marks and keeps markup as text", () => {
  assert.strictEqual(R.plain("a‮b\u0007c​d"), "a b c d")
  assert.strictEqual(R.plain("<img src=x>"), "<img src=x>")
  assert.strictEqual(R.plain("x".repeat(500), 10), "x".repeat(10))
  assert.strictEqual(R.plain(null), "")
  assert.strictEqual(R.plain("  two\n\nlines  "), "two lines")
  assert.strictEqual(R.plain("two\nlines", 50, true), "two\nlines")
})

test("pathOk keeps paths inside the journal", () => {
  assert.ok(R.pathOk(G + "1/2.jpg", ROOT))
  assert.ok(!R.pathOk(ROOT + "../x.jpg", ROOT))
  assert.ok(!R.pathOk("/etc/passwd", ROOT))
  assert.ok(!R.pathOk(G + "a\nb.jpg", ROOT))
  assert.ok(!R.pathOk("", ROOT))
  assert.strictEqual(R.frameFile(G + "1800000000/60.jpg"), "60.jpg")
  assert.strictEqual(R.frameFile(G + "1800000000/../60.jpg"), "60.jpg")
  assert.strictEqual(R.frameFile("/etc/passwd"), "")
  assert.strictEqual(R.frameFile(G + "1800000000/evil.png"), "")
})

// --------------------------------------------------------------- shapes

test("cleanEpisode drops frames and audio from elsewhere", () => {
  const e = R.cleanEpisode(episode({
    frames: [{ path: "/etc/x.jpg", at: 1 }, { path: G + "1/x.png", at: 2 }, { path: G + "1/60.jpg", at: "60" }],
    heroPath: "/tmp/evil.jpg", audioPath: G + "1800000000/other.wav", title: "T‮itle", kind: "evil",
    tags: Array(20).fill("t"), number: -5
  }), ROOT)
  assert.deepStrictEqual(e.frames, [{ path: G + "1/60.jpg", at: 60 }])
  assert.strictEqual(e.heroPath, "")
  assert.strictEqual(e.audioPath, "")
  assert.strictEqual(e.title, "T itle")
  assert.strictEqual(e.kind, "story")
  assert.strictEqual(e.tags.length, 6)
  assert.strictEqual(e.number, 1)
  assert.strictEqual(R.cleanEpisode(episode({ id: "../1" }), ROOT), null)
  assert.strictEqual(R.cleanEpisode(episode({ slug: "Bad Slug" }), ROOT), null)
  assert.strictEqual(R.cleanEpisode(episode({ status: "review" }), ROOT).status, "review")
  assert.strictEqual(R.cleanEpisode(episode({ status: "bogus" }), ROOT).status, "local")
})

test("story audio is allowed, other wav files are not", () => {
  assert.strictEqual(R.cleanEpisode(episode({ audioPath: G + "story.wav" }), ROOT).audioPath, G + "story.wav")
  assert.strictEqual(R.cleanEpisode(episode({ audioPath: G + "mystory.wav" }), ROOT).audioPath, "")
})

test("the sample plays from the plugin folder, with its Opus narration", () => {
  const S = "/home/u/.config/omarchy/plugins/auxxed.previously/sample/"
  const p = R.cleanPayload({ game: { slug: "sample-000000", name: "Graveyard Shift" }, sample: true, episodes: 3,
    episode: episode({ slug: "sample-000000", frames: [{ path: S + "60.jpg", at: 60 }], heroPath: S + "60.jpg", audioPath: S + "voice.ogg" }) }, S)
  assert.strictEqual(p.sample, true)
  assert.strictEqual(p.episode.audioPath, S + "voice.ogg")
  assert.strictEqual(p.episode.frames.length, 1)
  // The journal's root doesn't let sample paths through, nor the other way round.
  assert.strictEqual(R.cleanPayload({ game: { slug: "sample-000000" }, episode: episode({ slug: "sample-000000", heroPath: S + "60.jpg" }) }, ROOT).episode.heroPath, "")
  assert.strictEqual(R.cleanEpisode(episode({ audioPath: G + "voice.mp3" }), ROOT).audioPath, "")
})

test("cleanPayload plays written episodes only", () => {
  const p = R.cleanPayload({ game: { slug: "hades-ab12cd", name: "Hades" }, episode: episode(), monitor: "DP-3", away: 7200, episodes: 4 }, ROOT)
  assert.strictEqual(p.game.name, "Hades")
  assert.strictEqual(p.episode.audioMs, 20000)
  assert.strictEqual(p.season, false)
  assert.strictEqual(R.cleanPayload({ game: { slug: "hades-ab12cd" }, episode: episode({ status: "writing" }) }, ROOT), null)
  assert.strictEqual(R.cleanPayload({ game: null, episode: episode() }, ROOT), null)
  assert.strictEqual(R.cleanPayload("x", ROOT), null)
})

test("cleanStatus", () => {
  const s = R.cleanStatus({ session: { slug: "hades-ab12cd", name: "Hades", recording: true, focused: true, frames: 3 },
    writing: [["hades-ab12cd", "1800000000"], ["../x", "1"], "nope"], record: false, writer: "claude" })
  assert.strictEqual(s.session.frames, 3)
  assert.deepStrictEqual(s.writing, [["hades-ab12cd", "1800000000"]])
  assert.strictEqual(s.record, false)
  assert.strictEqual(s.writer, "claude")
  assert.strictEqual(R.cleanStatus(null).session, null)
  assert.strictEqual(R.cleanStatus(null).writer, "off")
  assert.strictEqual(R.cleanStatus({ writer: "bogus" }).writer, "off")
})

// ------------------------------------------------------------- captions

test("sentences become subtitles of two lines at most", () => {
  const t = "Previously, on Graveyard Shift... the cannery's corridors gave up another warning, scrawled on a wall: " +
    "it knows your name. Foreman Pruitt climbed from the floor, glowing and armoured, and the voice on the speakers " +
    "said the machines would keep you working. He did not look pleased. Run."
  const s = R.sentences(t)
  assert.ok(s.length >= 4, s)
  for (const line of s) assert.ok(line.length <= R.CAPTION_MAX, line)
  assert.strictEqual(s.join(" ").replace(/\s+/g, " "), t)
  assert.ok(s[s.length - 1].endsWith("Run."))
  assert.deepStrictEqual(R.sentences(""), [])
})

test("a sentence with no place to break is kept whole", () => {
  const w = "a".repeat(150)
  assert.deepStrictEqual(R.sentences(w), [w])
})

test("caption times start after the sting and spread over the voice", () => {
  const lines = ["One two three.", "Four five six seven eight nine.", "Ten."]
  const t = R.captionTimes(lines, 20000)
  assert.strictEqual(t[0], R.LEAD_MS)
  for (let i = 1; i < t.length; i++) assert.ok(t[i] > t[i - 1])
  assert.ok(t[t.length - 1] < 20000 - R.TAIL_MS)
  assert.deepStrictEqual(R.captionTimes([], 1000), [])
  assert.strictEqual(R.captionTimes(["x"], 0).length, 1)
})

test("hold time follows the narration or the words", () => {
  assert.strictEqual(R.holdMs({ audioMs: 20000 }, true), 20600)
  assert.strictEqual(R.holdMs({ audioMs: 20000, recap: "short" }, false), 12000)
  assert.strictEqual(R.holdMs({ recap: Array(400).fill("w").join(" ") }, false), 45000)
})

test("slideshow plays frames in order, hero alone if none", () => {
  const e = R.cleanEpisode(episode(), ROOT)
  assert.deepStrictEqual(R.slideshow(e), [G + "1800000000/60.jpg", G + "1800000000/600.jpg"])
  assert.deepStrictEqual(R.slideshow({ frames: [], heroPath: "h.jpg" }), ["h.jpg"])
  assert.deepStrictEqual(R.slideshow(null), [])
  assert.strictEqual(R.slideMs(1, 9000), 9000)
  assert.strictEqual(R.slideMs(100, 9000), 2200)
  assert.strictEqual(R.slideMs(2, 30000), 6000)
})

// ------------------------------------------------------------- the words

test("time words", () => {
  const now = 1800000000 * 1000
  assert.strictEqual(R.ago(1800000000 - 30, now), "just now")
  assert.strictEqual(R.ago(1800000000 - 600, now), "10 min ago")
  assert.strictEqual(R.ago(1800000000 - 3 * 86400, now), "3 days ago")
  assert.strictEqual(R.away(1800), "")
  assert.strictEqual(R.away(5 * 3600), "5 hours later")
  assert.strictEqual(R.away(86400), "The next day")
  assert.strictEqual(R.away(40 * 86400), "6 weeks later")
  assert.strictEqual(R.duration(20), "under a minute")
  assert.strictEqual(R.duration(42 * 60), "42 min")
  assert.strictEqual(R.duration(119 * 60), "1 h 59 min")
  assert.strictEqual(R.duration(120 * 60), "2 h")
})

test("badge names the kind, or the story so far", () => {
  const p = { episode: { kind: "match", number: 2 }, episodes: 3 }
  assert.strictEqual(R.badge(p), "Match report 2")
  assert.strictEqual(R.badge(Object.assign({}, p, { season: true })), "The story so far · 3 episodes")
  assert.strictEqual(R.badge(Object.assign({}, p, { season: true, episodes: 1 })), "The story so far · 1 episode")
  assert.strictEqual(R.badge(null), "")
})

test("bar look", () => {
  assert.strictEqual(R.barLook({ session: { recording: true, focused: true } }).phase, "rolling")
  assert.strictEqual(R.barLook({ session: { recording: true, focused: false } }).phase, "playing")
  assert.strictEqual(R.barLook({ session: { paused: true } }).phase, "paused")
  assert.strictEqual(R.barLook({ writing: [["a", "1"]] }).phase, "writing")
  assert.strictEqual(R.barLook({ fresh: 2 }).phase, "fresh")
  assert.strictEqual(R.barLook({ hideWhenIdle: true }).hidden, true)
  assert.strictEqual(R.barLook({ hideWhenIdle: true, opened: true }).hidden, false)
  assert.strictEqual(R.barLook(null).phase, "idle")
})

test("settings go to the bridge clamped, local-only by default, as one JSON argument", () => {
  const s = JSON.parse(R.settingsArg({ interval: 1, model: "gpt", tone: "evil", voiceName: "../x", writer: "bogus", skip: "a\u0000b" }))
  assert.strictEqual(s.interval, 20)
  assert.strictEqual(s.model, "sonnet")
  assert.strictEqual(s.tone, "dark")
  assert.strictEqual(s.voiceName, "en_US-ryan-high")
  assert.strictEqual(s.writer, "off")
  assert.strictEqual(s.skip, "a b")
  assert.strictEqual(JSON.parse(R.settingsArg(undefined)).record, true)
  assert.strictEqual(JSON.parse(R.settingsArg(undefined)).writer, "off")
  assert.strictEqual(JSON.parse(R.settingsArg({ writer: "claude" })).writer, "claude")
  assert.ok(R.metaLine(episode({ status: "review" })).includes("ready to review"))
  assert.ok(R.metaLine(episode({ status: "local" })).includes("frames only"))
  const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "manifest.json"), "utf8"))
  assert.strictEqual(manifest.barWidget.defaults.writer, "off")
  const writerSchema = manifest.barWidget.schema.find(x => x.key === "writer")
  assert.strictEqual(writerSchema.defaultValue, "off")
})

console.log(failed ? failed + " of " + ran + " failed" : ran + " passed")
process.exit(failed ? 1 : 0)
