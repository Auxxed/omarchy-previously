import QtQuick
import Quickshell
import Quickshell.Io
import "Recap.js" as R

// One per shell, shared by the bar widget on every monitor. It runs the
// bridge's daemon (which follows the games Game Mode sees, keeps frames and
// writes the episodes), plays "previously on" over the game when you come
// back to one, answers IPC, and runs the panel's one-off commands.
//
// Calm at rest: the daemon sleeps on Game Mode's watcher between window
// events; nothing in here ticks unless the overlay is up.
Item {
  id: root

  property var shell: null
  property var manifest: null

  // The bar widget that pushes the settings (the leader, as in Game Mode).
  property var owner: null
  property var settings: null
  property bool configured: false

  readonly property string pluginId: "auxxed.previously"
  readonly property string home: Quickshell.env("HOME") || ""
  readonly property string dataRoot: home + "/.local/share/auxxed.previously/"
  // The sample episode that ships with the plugin.
  readonly property string sampleRoot: decodeURIComponent(String(Qt.resolvedUrl("sample/")).replace(/^file:\/\//, ""))

  readonly property string bridgePath: {
    var url = String(Qt.resolvedUrl("bridge/previously.py"))
    return url.indexOf("file://") === 0 ? decodeURIComponent(url.slice(7)) : url
  }

  function bridge(args) {
    return ["/usr/bin/python3", "-I", "-S", root.bridgePath].concat(args)
  }

  // ------------------------------------------------------------------ state

  property var status: R.cleanStatus(null)
  property int fresh: 0          // episodes written since the panel was last opened
  property double libraryStamp: 0  // bumped whenever the journal changed on disk
  property bool broken: false
  property int failures: 0
  property double startedAt: 0
  property string runningArgs: ""

  signal episodeReady(string slug, string id, string status)

  readonly property var defaults: manifest && manifest.barWidget && manifest.barWidget.defaults
    ? manifest.barWidget.defaults : ({})

  function effective() {
    var s = {}
    var k
    for (k in defaults) s[k] = defaults[k]
    if (settings) for (k in settings) s[k] = settings[k]
    return s
  }

  onSettingsChanged: if (configured) restartDaemon()
  onConfiguredChanged: if (configured) restartDaemon()

  // Without a bar widget nobody pushes settings: run on the defaults.
  Timer {
    interval: 4000
    running: !root.configured
    onTriggered: if (root) root.configured = true
  }

  // ----------------------------------------------------------------- daemon

  function restartDaemon() {
    var arg = R.settingsArg(effective())
    if (daemon.running && arg === runningArgs) return
    runningArgs = arg
    if (daemon.running) {
      wantRestart = true
      daemon.signal(15)
      return
    }
    startDaemon()
  }

  property bool wantRestart: false

  function startDaemon() {
    daemon.command = bridge(["daemon", "--settings", runningArgs])
    startedAt = Date.now()
    daemon.running = true
  }

  Process {
    id: daemon
    stdout: SplitParser {
      onRead: function(line) { if (root && line.length <= 1048576) root.onDaemonLine(line) }
    }
    onExited: function(code) {
      if (!root) return
      if (root.wantRestart) {
        root.wantRestart = false
        root.failures = 0
        root.startDaemon()
        return
      }
      root.failures = Date.now() - root.startedAt > 60000 ? 1 : root.failures + 1
      root.broken = root.failures >= 3
      retry.interval = Math.min(60000, 2000 * Math.pow(2, Math.min(5, root.failures - 1)))
      retry.restart()
    }
  }

  Timer {
    id: retry
    onTriggered: if (root && !daemon.running) root.startDaemon()
  }

  function parse(text) {
    var t = String(text || "")
    if (t === "" || t.length > 8 * 1024 * 1024) return null
    try {
      var m = JSON.parse(t)
      return m && typeof m === "object" && !(m instanceof Array) ? m : null
    } catch (e) {
      return null
    }
  }

  function onDaemonLine(line) {
    var m = parse(line)
    if (!m) return
    if (m.type === "status") {
      status = R.cleanStatus(m)
      broken = false
    } else if (m.type === "premiere") {
      var p = R.cleanPayload(m.payload, dataRoot)
      if (p) premiere(p, false)
    } else if (m.type === "episode") {
      var slug = String(m.slug || "")
      var id = String(m.id || "")
      if (m.status === "done" || m.status === "local" || m.status === "review") fresh = fresh + 1
      libraryStamp = Date.now()
      episodeReady(slug, id, String(m.status || ""))
      if (m.status === "done" && effective().notify !== false) noticeFor(slug, id)
    }
  }

  // "Episode 4 of Hellraiser is in the journal", once notifications are back.
  property var pendingNotice: null
  function noticeFor(slug, id) {
    run(["premiere", slug, id], function(msg) {
      var p = msg && msg.ok ? R.cleanPayload(msg.payload, root.dataRoot) : null
      if (!p) return
      root.pendingNotice = p
      noticeTimer.restart()
    })
  }

  Timer {
    id: noticeTimer
    interval: 25000
    onTriggered: {
      var p = root.pendingNotice
      root.pendingNotice = null
      if (!p) return
      // Still playing something: wait for it.
      if (root.status.session) { root.pendingNotice = p; noticeTimer.restart(); return }
      var ep = p.episode
      Quickshell.execDetached([
        "/usr/bin/omarchy-notification-send", "-g", R.GLYPH.fresh, "-u", "low",
        R.plain(p.game.name, 60) + ": " + R.plain("Episode " + ep.number + (ep.title ? " · " + ep.title : ""), 80),
        R.plain(ep.recap, 220)
      ])
    }
  }

  // ------------------------------------------------------- one-off commands

  // Two lanes: quick reads, and slow ones that wait on Claude or the voice,
  // so the panel never waits behind a rewrite.
  property var quickQueue: []
  property var slowQueue: []
  property var quickCb: null
  property var slowCb: null
  property string quickBuf: ""
  property string slowBuf: ""
  property bool slowBusy: false
  property string slowWhat: ""

  function isSlow(args) {
    return ["write", "rewrite", "story", "narrate"].indexOf(args[0]) >= 0
  }

  function run(args, cb) {
    if (isSlow(args)) {
      slowQueue = slowQueue.concat([{ args: args, cb: cb }])
      nextSlow()
    } else {
      quickQueue = quickQueue.concat([{ args: args, cb: cb }])
      nextQuick()
    }
  }

  function nextQuick() {
    if (quickProc.running || quickQueue.length === 0) return
    var job = quickQueue[0]
    quickQueue = quickQueue.slice(1)
    quickCb = job.cb || null
    quickBuf = ""
    quickProc.command = bridge(job.args)
    quickProc.running = true
  }

  function nextSlow() {
    if (slowProc.running || slowQueue.length === 0) return
    var job = slowQueue[0]
    slowQueue = slowQueue.slice(1)
    slowCb = job.cb || null
    slowBuf = ""
    slowWhat = job.args.join(" ")
    slowBusy = true
    // The panel's rewrite runs on the same model, tone and voice as the daemon.
    slowProc.command = bridge(job.args.concat(["--settings", R.settingsArg(effective())]))
    slowProc.running = true
  }

  Process {
    id: quickProc
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) { if (root && root.quickBuf.length + chunk.length <= 8 * 1024 * 1024) root.quickBuf += chunk }
    }
    onExited: function() {
      if (!root) return
      var cb = root.quickCb
      var msg = root.parse(root.quickBuf)
      root.quickCb = null
      root.quickBuf = ""
      if (cb) cb(msg)
      root.nextQuick()
    }
  }

  Process {
    id: slowProc
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) { if (root && root.slowBuf.length + chunk.length <= 8 * 1024 * 1024) root.slowBuf += chunk }
    }
    onExited: function() {
      if (!root) return
      var cb = root.slowCb
      var msg = root.parse(root.slowBuf)
      root.slowCb = null
      root.slowBuf = ""
      root.slowBusy = false
      root.slowWhat = ""
      root.libraryStamp = Date.now()
      if (cb) cb(msg)
      root.nextSlow()
    }
  }

  function setPaused(on) {
    run([on ? "pause" : "resume"], null)
  }

  // ------------------------------------------------------------ the show

  property var showing: null

  function premiere(payload, fromPanel) {
    if (!payload) return
    var s = effective()
    overlayLoader.active = false
    overlayLoader.active = true
    var show = overlayLoader.item
    if (!show) return
    var screens = Quickshell.screens
    var target = null
    for (var i = 0; i < screens.length; i++) if (screens[i].name === payload.monitor) target = screens[i]
    if (!target && fromPanel && root.owner && root.owner.QsWindow && root.owner.QsWindow.window)
      target = root.owner.QsWindow.window.screen
    if (target) show.screen = target
    var withVoice = s.voice !== false && payload.episode.audioPath !== ""
    showing = payload
    show.play(payload, withVoice)
    if (withVoice) playAudio(payload.episode.audioPath)
  }

  LazyLoader {
    id: overlayLoader
    active: false
    source: Qt.resolvedUrl("Premiere.qml")
  }

  Connections {
    target: overlayLoader.item
    ignoreUnknownSignals: true
    function onFinished() {
      root.stopAudio()
      root.showing = null
      overlayLoader.active = false
    }
  }

  function playAudio(path) {
    if (!R.pathOk(path, dataRoot)) return
    stopAudio()
    player.command = ["/usr/bin/pw-play", "--volume", String(R.num(effective().volume, 0.05, 1.5, 0.9)), path]
    player.running = true
  }

  function stopAudio() {
    if (player.running) player.signal(15)
  }

  Process { id: player }

  // Show the last episode of a game (or the last game played).
  function playSample(fromPanel) {
    run(["premiere", "sample"], function(msg) {
      var p = msg && msg.ok ? R.cleanPayload(msg.payload, root.sampleRoot) : null
      if (p) root.premiere(p, fromPanel)
    })
  }

  function showLatest(slug, story) {
    var args = ["premiere"]
    if (slug) args.push(slug)
    if (story) args.push("story")
    run(args, function(msg) {
      var p = msg && msg.ok ? R.cleanPayload(msg.payload, root.dataRoot) : null
      if (p) root.premiere(p, true)
    })
  }

  // -------------------------------------------------------------------- IPC

  function viaShell(action) {
    if (!shell || typeof shell[action] !== "function") return false
    if (action === "hide") shell.hide(pluginId)
    else shell[action](pluginId, "{}")
    return true
  }

  IpcHandler {
    target: "previously"

    function open(): void { root.viaShell("summon") }
    function close(): void { root.viaShell("hide") }
    function toggle(): void { root.viaShell("toggle") }
    // "Previously on" for the last game played, or one by its journal slug.
    function show(): void { root.showLatest("", false) }
    function showGame(slug: string): void { root.showLatest(R.SLUG_RE.test(slug) ? slug : "", false) }
    // The story so far of a game (the last one with a story when empty).
    function story(slug: string): void { root.showLatest(R.SLUG_RE.test(slug) ? slug : "", true) }
    // The sample episode, to see what a recap looks like.
    function sample(): void { root.playSample(false) }
    function skip(): void { if (overlayLoader.item) overlayLoader.item.dismiss() }
    function pause(): string { root.setPaused(true); return "paused" }
    function resume(): string { root.setPaused(false); return "rolling" }
    function status(): string {
      return JSON.stringify({
        session: root.status.session,
        writing: root.status.writing.length,
        fresh: root.fresh,
        broken: root.broken,
        showing: root.showing ? root.showing.game.name : ""
      })
    }
  }

  Component.onDestruction: {
    if (daemon.running) daemon.signal(15)
    stopAudio()
  }
}
