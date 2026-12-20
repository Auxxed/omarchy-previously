.pragma library

// Decisions and wording for Previously On, kept out of QML so node can test
// them. Everything here takes plain values and returns plain values.

var GLYPH = {
  idle: "\u{F0FCF}",      // md-movie_open_outline
  rolling: "\u{F0FCE}",   // md-movie_open
  writing: "\u{F1700}",   // md-movie_open_edit_outline
  fresh: "\u{F170D}",     // md-movie_open_star
  paused: "\u{F1704}",    // md-movie_open_off_outline
  play: "\u{F040A}",      // md-play
  rewrite: "\u{F0450}",   // md-refresh
  story: "\u{F05DA}",     // md-book_open_page_variant
  forget: "\u{F0A7A}",    // md-trash_can_outline
  pause: "\u{F03E4}",     // md-pause
  resume: "\u{F040A}",    // md-play
  dot: "\u{F09DE}",       // md-circle_medium
  film: "\u{F0230}"       // md-filmstrip
}

var PLAIN_RE = /[\u0000-\u0009\u000b-\u001f\u007f-\u009f؜​-‏‪-‮⁠-⁩﻿]/g
var SLUG_RE = /^[a-z0-9][a-z0-9-]{0,80}$/
var ID_RE = /^[0-9]{9,12}$/
var KINDS = ["story", "match", "sandbox", "unclear"]
var TONES = ["dark", "deadpan", "hype", "cozy", "plain"]
var MODELS = ["haiku", "sonnet", "opus"]

// Voice lead-in and tail around the narration in voice.wav (bridge: narrate()).
var LEAD_MS = 1600
var TAIL_MS = 2200

// ------------------------------------------------------------------ text

function plain(value, limit, keepLines) {
  var s = String(value === undefined || value === null ? "" : value).replace(PLAIN_RE, keepLines ? "" : " ")
  if (!keepLines) s = s.replace(/\s+/g, " ")
  s = s.replace(/^\s+|\s+$/g, "")
  return s.slice(0, limit || 200)
}

function num(value, lo, hi, fallback) {
  var n = Number(value)
  if (value === null || value === undefined || value === "" || !isFinite(n)) return fallback
  return Math.max(lo, Math.min(hi, n))
}

function pathOk(path, root) {
  var p = String(path || "")
  if (p === "" || p.indexOf("..") >= 0 || p.indexOf("\n") >= 0) return false
  return !root || p.indexOf(root) === 0
}

function frameFile(path) {
  var m = /\/([0-9]{1,6}\.jpg)$/.exec(String(path || ""))
  return m ? m[1] : ""
}

function fileUrl(path) {
  return path ? "file://" + encodeURI(String(path)).replace(/#/g, "%23").replace(/\?/g, "%3F") : ""
}

// Art may live in Steam's or Lutris's folders.
function artOk(path) {
  var p = String(path || "")
  return p.charAt(0) === "/" && p.indexOf("..") < 0 && /\.(jpe?g|png|webp)$/i.test(p)
}

// ------------------------------------------------------------------ time

function ago(seconds, nowMs) {
  var s = Math.max(0, Math.floor(nowMs / 1000) - Number(seconds || 0))
  if (!isFinite(s)) return ""
  if (s < 90) return "just now"
  if (s < 3600) return Math.round(s / 60) + " min ago"
  if (s < 2 * 3600) return "an hour ago"
  if (s < 20 * 3600) return Math.round(s / 3600) + " hours ago"
  var d = Math.round(s / 86400)
  if (d <= 1) return "yesterday"
  if (d < 14) return d + " days ago"
  if (d < 60) return Math.round(d / 7) + " weeks ago"
  if (d < 365) return Math.round(d / 30) + " months ago"
  return Math.round(d / 365) === 1 ? "a year ago" : Math.round(d / 365) + " years ago"
}

// How long you were away, for the overlay's kicker: "3 days later".
function away(seconds) {
  var s = Number(seconds || 0)
  if (!isFinite(s) || s < 3600) return ""
  var h = Math.round(s / 3600)
  if (h < 20) return h === 1 ? "An hour later" : h + " hours later"
  var d = Math.round(s / 86400)
  if (d <= 1) return "The next day"
  if (d < 14) return d + " days later"
  if (d < 60) return Math.round(d / 7) + " weeks later"
  if (d < 365) return Math.round(d / 30) === 1 ? "A month later" : Math.round(d / 30) + " months later"
  return "A year later"
}

function duration(seconds) {
  var m = Math.round(Number(seconds || 0) / 60)
  if (!isFinite(m) || m < 1) return "under a minute"
  if (m < 60) return m + " min"
  var h = Math.floor(m / 60)
  var r = m % 60
  return r === 0 ? h + " h" : h + " h " + (r < 10 ? "0" : "") + r + " min"
}

// ------------------------------------------------------------ the bar

// What the bar shows: rolling (keeping frames), writing, a fresh episode
// waiting to be seen, paused, or idle.
function barLook(st) {
  st = st || {}
  var s = st.session
  if (s && s.recording && s.focused) return { glyph: GLYPH.rolling, active: true, dimmed: false, hidden: false, phase: "rolling" }
  if (s && s.paused) return { glyph: GLYPH.paused, active: false, dimmed: true, hidden: false, phase: "paused" }
  if (st.writing && st.writing.length > 0) return { glyph: GLYPH.writing, active: false, dimmed: false, hidden: false, phase: "writing" }
  if (st.fresh > 0) return { glyph: GLYPH.fresh, active: true, dimmed: false, hidden: false, phase: "fresh" }
  if (s) return { glyph: GLYPH.idle, active: false, dimmed: false, hidden: false, phase: "playing" }
  return { glyph: GLYPH.idle, active: false, dimmed: true, hidden: !!st.hideWhenIdle && !st.opened, phase: "idle" }
}

function tooltip(st, nowMs) {
  st = st || {}
  var s = st.session
  var lines = ["Previously On"]
  if (s && s.skipped) lines.push(plain(s.name, 80) + ": not kept (in your skip list)")
  else if (s && s.paused) lines.push(plain(s.name, 80) + ": paused, no frames kept")
  else if (s && s.recording) lines.push((s.focused ? "Rolling on " : "Waiting for ") + plain(s.name, 80) + " · " + framesText(s.frames))
  else if (s) lines.push(plain(s.name, 80) + ": frames are off in the settings")
  if (st.writing && st.writing.length) lines.push(st.writing.length === 1 ? "Writing an episode" : "Writing " + st.writing.length + " episodes")
  if (st.fresh > 0) lines.push(st.fresh === 1 ? "A new episode is ready" : st.fresh + " new episodes are ready")
  if (lines.length === 1) lines.push("Your game journal. Click to open")
  return lines.join("\n")
}

function framesText(n) {
  n = Number(n || 0)
  return n === 1 ? "1 frame" : n + " frames"
}

function statusLine(st, nowMs) {
  st = st || {}
  var s = st.session
  if (st.broken) return "Can't start the journal's helper · trying again"
  if (s && s.skipped) return plain(s.name, 60) + " is in your skip list"
  if (s && s.paused) return "Paused · nothing kept of " + plain(s.name, 60)
  if (s && s.recording) return (s.focused ? "Rolling · " : "Waiting · ") + plain(s.name, 60) + " · " + framesText(s.frames) + " · " + duration(nowMs / 1000 - s.start)
  if (st.writing && st.writing.length) return "Writing the episode…"
  return ""
}

// ------------------------------------------------------------- payloads

function cleanFrames(list, root) {
  var out = []
  if (!(list instanceof Array)) return out
  for (var i = 0; i < list.length && out.length < 12; i++) {
    var f = list[i]
    if (!f || !pathOk(f.path, root) || !/\.jpg$/.test(String(f.path))) continue
    out.push({ path: String(f.path), at: num(f.at, 0, 1e7, 0) })
  }
  return out
}

function cleanEpisode(e, root) {
  if (!e || typeof e !== "object" || !ID_RE.test(String(e.id || "")) || !SLUG_RE.test(String(e.slug || ""))) return null
  var tags = []
  if (e.tags instanceof Array) for (var i = 0; i < e.tags.length && tags.length < 6; i++) { var t = plain(e.tags[i], 40); if (t) tags.push(t) }
  var status = ["review", "writing", "done", "failed", "local"].indexOf(e.status) >= 0 ? e.status : "local"
  return {
    id: String(e.id),
    slug: String(e.slug),
    number: Math.round(num(e.number, 1, 100000, 1)),
    start: num(e.start, 0, 1e11, 0),
    end: num(e.end, 0, 1e11, 0),
    played: num(e.played, 0, 1e7, 0),
    status: status,
    title: plain(e.title, 80),
    recap: plain(e.recap, 900),
    stoppedAt: plain(e.stoppedAt, 300),
    nextUp: plain(e.nextUp, 300),
    spoken: plain(e.spoken, 700),
    kind: KINDS.indexOf(e.kind) >= 0 ? e.kind : "story",
    tags: tags,
    error: plain(e.error, 200),
    model: MODELS.indexOf(e.model) >= 0 ? e.model : "",
    tone: TONES.indexOf(e.tone) >= 0 ? e.tone : "",
    frames: cleanFrames(e.frames, root),
    heroPath: pathOk(e.heroPath, root) ? String(e.heroPath) : "",
    audioPath: pathOk(e.audioPath, root) && /\/(voice|story)\.(wav|ogg)$/.test(String(e.audioPath)) ? String(e.audioPath) : "",
    audioMs: Math.round(num(e.audioSeconds, 0, 600, 0) * 1000)
  }
}

function cleanGame(g, root) {
  if (!g || typeof g !== "object" || !SLUG_RE.test(String(g.slug || ""))) return null
  return {
    slug: String(g.slug),
    name: plain(g.name, 80) || "Game",
    art: artOk(g.art) ? String(g.art) : "",
    episodes: Math.round(num(g.episodes, 0, 100000, 0)),
    played: num(g.played, 0, 1e9, 0),
    last: num(g.last, 0, 1e11, 0),
    latest: g.latest ? cleanEpisode(g.latest, root) : null
  }
}

function cleanPayload(p, root) {
  if (!p || typeof p !== "object" || !p.game || !p.episode) return null
  var game = cleanGame({ slug: p.game.slug, name: p.game.name, art: p.game.art }, root)
  var ep = cleanEpisode(p.episode, root)
  if (!game || !ep || ep.status !== "done") return null
  return {
    game: game,
    episode: ep,
    monitor: plain(p.monitor, 40),
    away: num(p.away, 0, 1e10, 0),
    episodes: Math.round(num(p.episodes, 0, 100000, 0)),
    season: p.season === true,
    sample: p.sample === true
  }
}

function cleanStatus(m) {
  var out = { session: null, writing: [], record: true, writer: "off" }
  if (!m || typeof m !== "object") return out
  var s = m.session
  if (s && typeof s === "object" && SLUG_RE.test(String(s.slug || ""))) {
    out.session = {
      slug: String(s.slug),
      name: plain(s.name, 80),
      start: num(s.start, 0, 1e11, 0),
      frames: Math.round(num(s.frames, 0, 100000, 0)),
      paused: s.paused === true,
      focused: s.focused === true,
      recording: s.recording === true,
      skipped: s.skipped === true
    }
  }
  if (m.writing instanceof Array) {
    for (var i = 0; i < m.writing.length && out.writing.length < 20; i++) {
      var w = m.writing[i]
      if (w instanceof Array && SLUG_RE.test(String(w[0])) && ID_RE.test(String(w[1]))) out.writing.push([String(w[0]), String(w[1])])
    }
  }
  out.record = m.record !== false
  out.writer = m.writer === "claude" ? "claude" : "off"
  return out
}

// ----------------------------------------------------------- the show

// Sentences of the narration, for captions.
function sentences(text) {
  var t = plain(text, 900)
  if (!t) return []
  var parts = t.match(/[^.!?…]+(?:\.\.\.|[.!?…]+)?["'”’)]*\s*/g) || [t]
  var out = []
  for (var i = 0; i < parts.length; i++) {
    var p = parts[i].replace(/^\s+|\s+$/g, "")
    if (!p) continue
    // Fold tiny fragments ("He did not." "Yes.") into the one before.
    if (out.length && (p.length < 18 || out[out.length - 1].length < 18) && out[out.length - 1].length + p.length < 100)
      out[out.length - 1] += " " + p
    else out.push(p)
  }
  // Subtitles are two lines at most: long sentences break at the comma,
  // colon or "and" nearest their middle.
  var fitted = []
  for (var k = 0; k < out.length; k++) splitLong(out[k], fitted, 0)
  return fitted
}

var CAPTION_MAX = 96

function splitLong(text, into, depth) {
  if (text.length <= CAPTION_MAX || depth > 4) { into.push(text); return }
  var mid = text.length / 2
  var best = -1
  var re = /(, |; |: | — | and | but | then )/g
  var m
  while ((m = re.exec(text)) !== null) {
    var cut = m[1].charAt(0) === " " ? m.index : m.index + 1
    if (cut < 20 || text.length - cut < 20) continue
    if (best < 0 || Math.abs(cut - mid) < Math.abs(best - mid)) best = cut
  }
  if (best < 0) {
    // No comma to break at: the space nearest the middle.
    var left = text.lastIndexOf(" ", Math.floor(mid))
    best = left > 20 ? left : -1
  }
  if (best < 0) { into.push(text); return }
  splitLong(text.slice(0, best).replace(/\s+$/, ""), into, depth + 1)
  splitLong(text.slice(best).replace(/^\s+/, ""), into, depth + 1)
}

// When each caption starts, in ms from the start of voice.wav: spread over
// the narration in proportion to length, with Piper's half second between.
function captionTimes(lines, audioMs) {
  var n = lines.length
  if (!n) return []
  var voiceMs = Math.max(1000, (audioMs || 0) - LEAD_MS - TAIL_MS)
  var chars = 0
  for (var i = 0; i < n; i++) chars += lines[i].length
  var out = []
  var t = LEAD_MS
  for (var j = 0; j < n; j++) {
    out.push(Math.round(t))
    t += voiceMs * (lines[j].length / Math.max(1, chars))
  }
  return out
}

// How long the overlay stays: the narration, or reading time without it.
function holdMs(ep, withAudio) {
  if (withAudio && ep && ep.audioMs > 0) return ep.audioMs + 600
  var words = String((ep && (ep.recap || ep.spoken)) || "").split(/\s+/).length
  return Math.max(12000, Math.min(45000, Math.round(words / 2.6 * 1000) + 5000))
}

// The frames the overlay shows, in the order they were played, ending on
// where you stopped.
function slideshow(ep) {
  if (!ep) return []
  var list = ep.frames ? ep.frames.slice() : []
  list.sort(function(a, b) { return a.at - b.at })
  var out = []
  for (var i = 0; i < list.length; i++) out.push(list[i].path)
  if (!out.length && ep.heroPath) out.push(ep.heroPath)
  return out
}

function slideMs(count, totalMs) {
  if (count <= 1) return totalMs
  return Math.max(2200, Math.min(6000, Math.round(totalMs / count)))
}

function episodeLine(ep, nowMs) {
  if (!ep) return ""
  var bits = ["Episode " + ep.number]
  if (ep.title) bits.push(ep.title)
  return bits.join(" · ")
}

function metaLine(ep) {
  if (!ep) return ""
  var d = new Date(ep.start * 1000)
  var days = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
  var months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
  var when = isNaN(d.getTime()) ? "" : days[d.getDay()] + " " + months[d.getMonth()] + " " + d.getDate()
  var bits = []
  if (when) bits.push(when)
  bits.push(duration(ep.played))
  if (ep.status === "local") bits.push("frames only")
  if (ep.status === "review") bits.push("ready to review")
  return bits.join(" · ")
}

// The overlay's line over the frames: EPISODE 4, MATCH REPORT 2, or THE
// STORY SO FAR · 3 EPISODES.
function badge(payload) {
  if (!payload || !payload.episode) return ""
  if (payload.season) return "The story so far · " + payload.episodes + (payload.episodes === 1 ? " episode" : " episodes")
  return kindLabel(payload.episode.kind) + " " + payload.episode.number
}

function kindLabel(kind) {
  return kind === "match" ? "Match report" : kind === "sandbox" ? "Session" : kind === "unclear" ? "Not much to go on" : "Episode"
}

// The bridge's command line from the settings (JSON in one argument).
function settingsArg(s) {
  s = s || {}
  return JSON.stringify({
    record: s.record !== false,
    interval: Math.round(num(s.interval, 20, 600, 60)),
    minMinutes: num(s.minMinutes, 1, 240, 8),
    gapHours: num(s.gapHours, 0, 720, 3),
    writer: s.writer === "claude" ? "claude" : "off",
    model: MODELS.indexOf(s.model) >= 0 ? s.model : "sonnet",
    tone: TONES.indexOf(s.tone) >= 0 ? s.tone : "dark",
    premiere: s.premiere !== false,
    voice: s.voice !== false,
    voiceName: /^[A-Za-z0-9_.-]{1,80}$/.test(String(s.voiceName || "")) ? String(s.voiceName) : "en_US-ryan-high",
    skip: plain(s.skip, 1000)
  })
}
