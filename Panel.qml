import QtQuick
import QtQuick.Controls
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Recap.js" as R

// Previously On in the bar: a film reel that goes red while it keeps frames
// of the game you're playing, and gets a star when a new episode is written.
// Left click opens the journal: every game you've played, each session an
// episode with its recap, where you stopped and the frames it was written
// from. Right click pauses or resumes keeping frames of this session.
Panel {
  id: root
  moduleName: "auxxed.previously"
  ipcTarget: ""
  manageIpc: false

  readonly property var service: (bar && bar.shell && typeof bar.shell.serviceFor === "function")
    ? bar.shell.serviceFor(moduleName) : null
  readonly property bool leader: service ? service.owner === root : false

  function claim() {
    if (service && !service.owner) service.owner = root
  }

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  readonly property color fg: Commons.Color.popups.text
  readonly property color dim: Qt.darker(fg, 1.45)
  readonly property color faint: Qt.darker(fg, 2.2)
  readonly property color accent: Commons.Color.accent
  readonly property color urgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property string fontFamily: Style.font.family
  readonly property string dataRoot: service ? service.dataRoot : ""

  // -------------------------------------------------------------- settings

  readonly property var defaults: service && service.manifest && service.manifest.barWidget
    && service.manifest.barWidget.defaults ? service.manifest.barWidget.defaults : ({})
  readonly property var current: {
    var out = {}
    var k
    for (k in defaults) out[k] = defaults[k]
    var src = settings || {}
    for (k in src) if (k !== "id") out[k] = src[k]
    return out
  }
  readonly property bool hideWhenIdle: current.hideWhenIdle === true
  readonly property bool writerEnabled: current.writer === "claude"

  function pushSettings() {
    if (!leader || !service) return
    if (JSON.stringify(service.settings) !== JSON.stringify(current)) service.settings = current
    service.configured = true
  }

  onLeaderChanged: pushSettings()
  onCurrentChanged: pushSettings()
  onServiceChanged: { claim(); pushSettings() }
  Component.onCompleted: { claim(); pushSettings() }
  Component.onDestruction: if (service && service.owner === root) service.owner = null

  Connections {
    target: root.service
    ignoreUnknownSignals: true
    function onOwnerChanged() { Qt.callLater(function() { if (root) root.claim() }) }
    function onLibraryStampChanged() { if (root.opened) root.reload() }
  }

  // ----------------------------------------------------------------- state

  property double tickNow: Date.now()
  readonly property var st: service ? service.status : R.cleanStatus(null)
  readonly property var look: R.barLook({
    session: st.session, writing: st.writing, fresh: service ? service.fresh : 0,
    hideWhenIdle: hideWhenIdle, opened: opened
  })

  property var games: []
  property bool loaded: false
  property int gameIndex: 0
  readonly property var game: games.length > 0 ? games[Math.max(0, Math.min(games.length - 1, gameIndex))] : null
  property var episodes: []
  property var story: null
  property int epIndex: 0
  readonly property var ep: episodes.length > 0 ? episodes[Math.max(0, Math.min(episodes.length - 1, epIndex))] : null
  property string heroOverride: ""
  property string confirmForget: ""
  property string busyNote: ""
  property bool storyBusy: false
  property bool rewriteBusy: false
  // The detail shows the story so far instead of one episode.
  property bool storyView: false
  readonly property int doneCount: {
    var n = 0
    for (var i = 0; i < episodes.length; i++) if (episodes[i].status === "done") n++
    return n
  }
  readonly property string activeFramePath: {
    if (heroOverride) return heroOverride
    if (ep && ep.heroPath) return ep.heroPath
    if (ep && ep.frames.length > 0) return ep.frames[ep.frames.length - 1].path
    return ""
  }
  readonly property int activeFrameIndex: {
    if (!ep || !activeFramePath) return -1
    for (var i = 0; i < ep.frames.length; i++) if (ep.frames[i].path === activeFramePath) return i
    return -1
  }
  readonly property bool writingThis: {
    if (!ep) return false
    for (var i = 0; i < st.writing.length; i++) if (st.writing[i][0] === ep.slug && st.writing[i][1] === ep.id) return true
    return rewriteBusy
  }

  Timer {
    interval: 1000
    running: root.opened && !!root.st.session
    repeat: true
    onTriggered: root.tickNow = Date.now()
  }

  function reload() {
    if (!service) return
    service.run(["list"], function(msg) {
      if (!root) return
      var list = []
      var raw = msg && msg.ok && msg.games instanceof Array ? msg.games : []
      for (var i = 0; i < raw.length && list.length < 200; i++) {
        var g = R.cleanGame(raw[i], root.dataRoot)
        if (g) list.push(g)
      }
      var keep = root.game ? root.game.slug : ""
      root.games = list
      root.loaded = true
      var idx = 0
      for (var j = 0; j < list.length; j++) if (list[j].slug === keep) idx = j
      root.gameIndex = idx
      root.loadGame()
    })
  }

  function loadGame() {
    if (!service || !game) { episodes = []; story = null; return }
    var slug = game.slug
    service.run(["game", slug], function(msg) {
      if (!root || !root.game || root.game.slug !== slug) return
      var list = []
      var raw = msg && msg.ok && msg.episodes instanceof Array ? msg.episodes : []
      for (var i = 0; i < raw.length && list.length < 500; i++) {
        var e = R.cleanEpisode(raw[i], root.dataRoot)
        if (e) list.push(e)
      }
      var keepId = root.ep ? root.ep.id : ""
      root.episodes = list
      var idx = 0
      for (var j = 0; j < list.length; j++) if (list[j].id === keepId) idx = j
      root.epIndex = idx
      var s = msg && msg.game && msg.game.story && typeof msg.game.story === "object" ? msg.game.story : null
      root.story = s ? { story: R.plain(s.story, 1600), standing: R.plain(s.standing, 400), episodes: Math.round(R.num(s.episodes, 0, 1e5, 0)) } : null
    })
  }

  function selectGame(i) {
    if (i < 0 || i >= games.length) return
    storyView = false
    gameIndex = i
    epIndex = 0
    heroOverride = ""
    confirmForget = ""
    episodes = []
    story = null
    loadGame()
  }

  function selectEpisode(i) {
    if (i < 0 || i >= episodes.length) return
    storyView = false
    epIndex = i
    heroOverride = ""
    confirmForget = ""
  }

  function playSample() {
    if (!service) return
    root.close()
    service.playSample(true)
  }

  function playEpisode() {
    if (!service) return
    if (storyView) {
      if (!game) return
      root.close()
      service.run(["premiere", game.slug, "story"], function(msg) {
        var p = msg && msg.ok ? R.cleanPayload(msg.payload, root.dataRoot) : null
        if (p && root.service) root.service.premiere(p, true)
      })
      return
    }
    if (!ep || ep.status !== "done") return
    var p = R.cleanPayload({ game: { slug: game.slug, name: game.name, art: game.art },
                             episode: rawFor(ep), monitor: "", away: 0, episodes: episodes.length }, dataRoot)
    if (!p) return
    root.close()
    service.premiere(p, true)
  }

  // cleanEpisode's output read back as a payload episode.
  function rawFor(e) {
    var frames = []
    for (var i = 0; i < e.frames.length; i++) frames.push({ path: e.frames[i].path, at: e.frames[i].at })
    return {
      id: e.id, slug: e.slug, number: e.number, start: e.start, end: e.end, played: e.played, status: e.status,
      title: e.title, recap: e.recap, stoppedAt: e.stoppedAt, nextUp: e.nextUp, spoken: e.spoken, kind: e.kind,
      tags: e.tags, frames: frames, heroPath: e.heroPath, audioPath: e.audioPath, audioSeconds: e.audioMs / 1000
    }
  }

  function writeEpisode(tone) {
    if (!service || !ep || rewriteBusy || ep.status === "writing" || !writerEnabled || ep.frames.length === 0) return
    var files = []
    for (var i = 0; i < ep.frames.length; i++) {
      var f = R.frameFile(ep.frames[i].path)
      if (f) files.push(f)
    }
    if (files.length === 0) return
    rewriteBusy = true
    busyNote = ""
    var cmd = ep.status === "done" ? "rewrite" : "write"
    var args = [cmd, ep.slug, ep.id, "--approve", "--frames", files.join(",")]
    if (tone) args = args.concat(["--tone", tone])
    service.run(args, function(msg) {
      if (!root) return
      root.rewriteBusy = false
      root.busyNote = msg && msg.ok ? "" : R.plain(msg && msg.error ? msg.error : "Couldn't write it", 160)
      root.heroOverride = ""
      root.loadGame()
    })
  }

  function dropActiveFrame() {
    if (!service || !ep || writingThis || storyView) return
    var file = R.frameFile(activeFramePath)
    if (!file) return
    busyNote = ""
    service.run(["drop-frame", ep.slug, ep.id, file], function(msg) {
      if (!root) return
      if (!msg || !msg.ok) {
        root.busyNote = R.plain(msg && msg.error ? msg.error : "Couldn't remove frame", 160)
        return
      }
      root.heroOverride = ""
      root.loadGame()
    })
  }

  function writeStory() {
    if (!service || !game || storyBusy || !writerEnabled) return
    storyBusy = true
    busyNote = ""
    service.run(["story", game.slug], function(msg) {
      if (!root) return
      root.storyBusy = false
      root.busyNote = msg && msg.ok ? "" : R.plain(msg && msg.error ? msg.error : "Couldn't write it", 160)
      if (msg && msg.ok) root.storyView = true
      root.loadGame()
    })
  }

  // S: the story so far. Written (again) when there's a newer episode and writer is enabled.
  function storyButton() {
    if (storyBusy || doneCount === 0) return
    if (!writerEnabled) {
      if (story) storyView = !storyView
      return
    }
    if (!story || story.episodes < doneCount) writeStory()
    else storyView = !storyView
  }

  function forget() {
    if (!service || !ep) return
    var key = ep.slug + "/" + ep.id
    if (confirmForget !== key) { confirmForget = key; return }
    confirmForget = ""
    service.run(["forget", ep.slug, ep.id], function() { if (root) root.reload() })
  }

  function togglePause() {
    if (!service || !st.session) return
    service.setPaused(!st.session.paused)
  }

  onOpenedChanged: {
    if (opened) {
      if (service) service.fresh = 0
      confirmForget = ""
      busyNote = ""
      reload()
      Qt.callLater(function() { if (root && root.opened && keyCatcher) keyCatcher.forceActiveFocus() })
    }
  }

  // ------------------------------------------------------------- bar button

  visible: !root.look.hidden
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.look.glyph
    tooltipText: R.tooltip({ session: root.st.session, writing: root.st.writing, fresh: root.service ? root.service.fresh : 0 }, root.tickNow)
    useActiveColor: true
    activeColor: root.look.phase === "rolling" ? root.urgent : Commons.Color.accent
    active: root.look.active
    dimmed: root.look.dimmed
    onPressed: function(b) {
      if (b === Qt.RightButton) root.togglePause()
      else root.toggle()
    }
  }

  // ------------------------------------------------------------------ panel

  component Label: Text {
    textFormat: Text.PlainText
    color: root.fg
    font.family: root.fontFamily
    font.pixelSize: Style.font.body
    wrapMode: Text.NoWrap
  }

  component Kicker: Text {
    textFormat: Text.PlainText
    color: root.accent
    font.family: root.fontFamily
    font.pixelSize: Style.font.caption
    font.bold: true
    font.letterSpacing: Style.space(1.5)
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(780))
    contentHeight: panel.fittedContentHeight(column.implicitHeight, Style.space(720))

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onMoveRequested: function(dx, dy) {
        if (dy !== 0) root.selectGame(root.gameIndex + dy)
        else if (dx !== 0) root.selectEpisode(root.epIndex + (dx > 0 ? 1 : -1))
      }
      onActivateRequested: root.games.length === 0 && root.loaded ? root.playSample() : root.playEpisode()
      onCloseRequested: root.close()
      onDeleteRequested: root.forget()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(text) {
        var k = text.toLowerCase()
        if (k === "r") root.writeEpisode("")
        else if (k === "s") root.storyButton()
        else if (k === "p") root.togglePause()
        else if (k === "x") root.forget()
        else if (k === "j") root.selectGame(root.gameIndex + 1)
        else if (k === "k") root.selectGame(root.gameIndex - 1)
      }

      Flickable {
        id: panelFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: column
          width: panelFlick.width
          spacing: Style.space(14)

          // ---------------------------------------------------------- header
          Item {
            width: parent.width
            implicitHeight: Math.max(heroGlyph.implicitHeight, heroText.implicitHeight, pauseButton.implicitHeight)

            Text {
              id: heroGlyph
              textFormat: Text.PlainText
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
              text: root.look.glyph
              color: root.look.phase === "rolling" ? root.urgent : (root.look.active ? root.accent : root.dim)
              font.family: root.fontFamily
              font.pixelSize: Style.font.display + Style.space(4)
            }

            Column {
              id: heroText
              anchors.left: heroGlyph.right
              anchors.leftMargin: Style.space(12)
              anchors.right: pauseButton.left
              anchors.rightMargin: Style.space(12)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(2)

              Label {
                text: strings.t("title")
                font.pixelSize: Style.font.heading
                font.bold: true
              }
              Label {
                width: parent.width
                text: R.statusLine({ session: root.st.session, writing: root.st.writing, broken: root.service && root.service.broken }, root.tickNow)
                  || (root.games.length ? strings.tn("panel.summary", root.games.length).arg(root.games.length) : strings.t("panel.idle"))
                color: root.dim
                font.pixelSize: Style.font.bodySmall
                elide: Text.ElideRight
              }
            }

            Button {
              id: pauseButton
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              visible: !!root.st.session && !root.st.session.skipped
              iconText: root.st.session && root.st.session.paused ? R.GLYPH.resume : R.GLYPH.pause
              text: root.st.session && root.st.session.paused ? strings.t("button.resume") : strings.t("button.pause")
              tooltipText: strings.t("tooltip.pause")
              onClicked: root.togglePause()
            }
          }

          PanelSeparator { width: parent.width }

          // ------------------------------------------------------ empty state
          Column {
            visible: root.loaded && root.games.length === 0
            width: parent.width
            spacing: Style.space(10)

            Label {
              width: parent.width
              text: strings.t("empty.title")
              font.pixelSize: Style.font.title
              font.bold: true
              wrapMode: Text.WordWrap
            }
            Label {
              width: parent.width
              text: strings.t("empty.body")
              color: root.dim
              wrapMode: Text.WordWrap
            }
            Button {
              iconText: R.GLYPH.play
              text: strings.t("button.sample")
              tooltipText: strings.t("tooltip.sample")
              enabled: !!root.service
              onClicked: root.playSample()
            }
          }

          // ---------------------------------------------------------- journal
          Row {
            id: journal
            visible: root.games.length > 0
            width: parent.width
            spacing: Style.space(16)

            // The games, most recently played first.
            Column {
              id: gameList
              width: Style.space(220)
              spacing: Style.space(4)

              Repeater {
                model: root.games
                delegate: Rectangle {
                  id: gameRow
                  required property var modelData
                  required property int index
                  readonly property bool selected: index === root.gameIndex
                  width: gameList.width
                  height: Style.space(54)
                  radius: Style.cornerRadius
                  color: selected ? Style.selectedFill : (rowMouse.containsMouse ? Style.hoverFill : "transparent")

                  Item {
                    id: thumb
                    anchors.left: parent.left
                    anchors.leftMargin: Style.space(6)
                    anchors.verticalCenter: parent.verticalCenter
                    width: Style.space(72)
                    height: Style.space(40)
                    clip: true

                    Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.35) }
                    Image {
                      anchors.fill: parent
                      source: gameRow.modelData.latest && gameRow.modelData.latest.heroPath
                        ? R.fileUrl(gameRow.modelData.latest.heroPath) : R.fileUrl(gameRow.modelData.art)
                      sourceSize.width: 160
                      fillMode: Image.PreserveAspectCrop
                      asynchronous: true
                    }
                    Text {
                      anchors.centerIn: parent
                      visible: !(gameRow.modelData.latest && gameRow.modelData.latest.heroPath) && !gameRow.modelData.art
                      textFormat: Text.PlainText
                      text: R.GLYPH.film
                      color: root.faint
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.iconLarge
                    }
                  }

                  Column {
                    anchors.left: thumb.right
                    anchors.leftMargin: Style.space(10)
                    anchors.right: parent.right
                    anchors.rightMargin: Style.space(6)
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Style.space(2)

                    Label {
                      width: parent.width
                      text: gameRow.modelData.name
                      font.bold: gameRow.selected
                      color: gameRow.selected ? root.fg : Qt.lighter(root.dim, 1.15)
                      elide: Text.ElideRight
                    }
                    Label {
                      width: parent.width
                      // When it was played first: the end is what a narrow list cuts off.
                      text: R.ago(gameRow.modelData.last, root.tickNow) + " · "
                        + strings.tn("game.episodes", gameRow.modelData.episodes).arg(gameRow.modelData.episodes)
                      color: root.faint
                      font.pixelSize: Style.font.caption
                      elide: Text.ElideRight
                    }
                  }

                  MouseArea {
                    id: rowMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.selectGame(gameRow.index)
                  }
                }
              }

              Item { width: 1; height: Style.space(8); visible: root.episodes.length > 0 }

              Kicker {
                visible: root.episodes.length > 0
                leftPadding: Style.space(6)
                text: strings.t("episodes.all")
              }

              Repeater {
                model: root.episodes
                delegate: Rectangle {
                  id: epRow
                  required property var modelData
                  required property int index
                  width: gameList.width
                  height: Style.space(40)
                  radius: Style.cornerRadius
                  color: index === root.epIndex ? Style.selectedFill : (epMouse.containsMouse ? Style.hoverFill : "transparent")

                  Label {
                    id: epNum
                    anchors.left: parent.left
                    anchors.leftMargin: Style.space(6)
                    anchors.verticalCenter: parent.verticalCenter
                    width: Style.space(22)
                    text: String(epRow.modelData.number)
                    color: epRow.index === root.epIndex ? root.accent : root.faint
                    font.pixelSize: Style.font.bodySmall
                    font.bold: true
                  }
                  Column {
                    anchors.left: epNum.right
                    anchors.right: parent.right
                    anchors.rightMargin: Style.space(6)
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Style.space(1)
                    Label {
                      width: parent.width
                      text: epRow.modelData.title || (epRow.modelData.status === "writing" ? strings.t("episode.writing") : strings.t("episode.untitled"))
                      color: epRow.index === root.epIndex ? root.fg : root.dim
                      font.pixelSize: Style.font.bodySmall
                      elide: Text.ElideRight
                    }
                    Label {
                      width: parent.width
                      text: R.ago(epRow.modelData.end, root.tickNow) + " · " + R.duration(epRow.modelData.played)
                        + (epRow.modelData.status === "review" && root.writerEnabled ? " · " + strings.t("episode.reviewShort")
                          : (epRow.modelData.status === "local" || (epRow.modelData.status === "review" && !root.writerEnabled)
                            ? " · " + strings.t("episode.localShort") : ""))
                      color: root.faint
                      font.pixelSize: Style.font.caption
                      elide: Text.ElideRight
                    }
                  }
                  MouseArea {
                    id: epMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.selectEpisode(epRow.index)
                  }
                }
              }
            }

            Rectangle {
              width: Math.max(1, Style.space(1))
              height: Math.max(gameList.height, detail.height)
              color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08)
            }

            // The selected episode.
            Column {
              id: detail
              width: journal.width - gameList.width - journal.spacing * 2 - Style.space(1)
              spacing: Style.space(10)

              Item {
                id: heroBox
                width: parent.width
                height: Math.round(width * 9 / 16)
                clip: true
                visible: !!root.ep

                Rectangle { anchors.fill: parent; color: "#000000" }
                Image {
                  id: heroImage
                  anchors.fill: parent
                  source: R.fileUrl(root.activeFramePath)
                  sourceSize.width: 1280
                  fillMode: Image.PreserveAspectCrop
                  asynchronous: true
                }
                Rectangle {
                  anchors.fill: parent
                  gradient: Gradient {
                    GradientStop { position: 0.0; color: "#00000000" }
                    GradientStop { position: 0.55; color: "#00000000" }
                    GradientStop { position: 1.0; color: "#e0000000" }
                  }
                }
                Column {
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.bottom: parent.bottom
                  anchors.margins: Style.space(14)
                  spacing: Style.space(2)

                  Kicker {
                    text: root.storyView ? strings.t("story.kicker") : (root.ep ? (R.kindLabel(root.ep.kind) + " " + root.ep.number).toUpperCase() : "")
                  }
                  Text {
                    width: parent.width
                    textFormat: Text.PlainText
                    text: root.storyView && root.game ? root.game.name
                      : (root.ep ? (root.ep.title || (root.ep.status === "writing" ? strings.t("episode.writing") : strings.t("episode.untitled"))) : "")
                    color: "#f3efe8"
                    font.family: Qt.fontFamilies().indexOf("Noto Serif") >= 0 ? "Noto Serif" : root.fontFamily
                    font.pixelSize: Style.font.display
                    font.italic: true
                    elide: Text.ElideRight
                  }
                }
              }

              Label {
                width: parent.width
                visible: !!root.ep && !root.storyView
                text: root.ep ? R.metaLine(root.ep) + (root.ep.tags.length ? "  ·  " + root.ep.tags.join(", ") : "") : ""
                color: root.faint
                font.pixelSize: Style.font.caption
                elide: Text.ElideRight
              }

              // The story so far, in story view.
              Rectangle {
                width: parent.width
                visible: root.storyView && !!root.story
                height: storyCol.implicitHeight + Style.space(20)
                radius: Style.cornerRadius
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.05)

                Column {
                  id: storyCol
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.top: parent.top
                  anchors.margins: Style.space(10)
                  spacing: Style.space(6)

                  Kicker {
                    text: (root.story ? strings.tn("story.count", root.story.episodes).arg(root.story.episodes) : "")
                      + (root.story && root.story.episodes < root.doneCount ? "  ·  " + strings.t("story.stale") : "")
                  }
                  Label {
                    width: parent.width
                    text: root.story ? root.story.story : ""
                    wrapMode: Text.WordWrap
                    lineHeight: 1.15
                  }
                  Label {
                    width: parent.width
                    text: root.story ? root.story.standing : ""
                    color: root.dim
                    font.pixelSize: Style.font.bodySmall
                    wrapMode: Text.WordWrap
                  }
                }
              }

              Label {
                width: parent.width
                visible: !root.storyView && (root.writingThis || (!!root.ep && root.ep.status === "writing"))
                text: strings.t("episode.writingLong")
                color: root.accent
                wrapMode: Text.WordWrap
              }

              Label {
                width: parent.width
                visible: !root.storyView && !!root.ep && root.ep.status === "failed" && !root.writingThis
                text: strings.t("episode.failed").arg(root.ep ? root.ep.error : "")
                color: root.urgent
                wrapMode: Text.WordWrap
              }

              Rectangle {
                width: parent.width
                visible: !root.storyView && !root.writingThis && !!root.ep && root.writerEnabled
                  && (root.ep.status === "review" || root.ep.status === "local")
                height: reviewCol.implicitHeight + Style.space(16)
                radius: Style.cornerRadius
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.05)

                Column {
                  id: reviewCol
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.top: parent.top
                  anchors.margins: Style.space(8)
                  spacing: Style.space(4)

                  Kicker { text: strings.t("episode.reviewKicker") }
                  Label {
                    width: parent.width
                    text: root.ep && root.ep.frames.length > 0
                      ? strings.tn("episode.reviewBody", root.ep.frames.length).arg(root.ep.frames.length)
                      : strings.t("episode.noFrames")
                    color: root.dim
                    font.pixelSize: Style.font.bodySmall
                    wrapMode: Text.WordWrap
                  }
                }
              }

              Label {
                width: parent.width
                visible: !root.storyView && !root.writingThis && !!root.ep && !root.writerEnabled
                  && (root.ep.status === "local" || root.ep.status === "review")
                text: strings.t("episode.localOnly")
                color: root.dim
                font.pixelSize: Style.font.bodySmall
                wrapMode: Text.WordWrap
              }

              Label {
                width: parent.width
                visible: !root.storyView && !!root.ep && root.ep.recap !== ""
                text: root.ep ? root.ep.recap : ""
                wrapMode: Text.WordWrap
                lineHeight: 1.15
              }

              Row {
                width: parent.width
                spacing: Style.space(16)
                visible: !root.storyView && !!root.ep && (root.ep.stoppedAt !== "" || root.ep.nextUp !== "")
                readonly property bool both: !!root.ep && root.ep.nextUp !== ""
                readonly property real block: both ? (width - spacing) / 2 : width

                Column {
                  width: parent.block
                  spacing: Style.space(3)
                  visible: !!root.ep && root.ep.stoppedAt !== ""
                  Kicker { text: strings.t("episode.stopped") }
                  Label {
                    width: parent.width
                    text: root.ep ? root.ep.stoppedAt : ""
                    color: root.dim
                    font.pixelSize: Style.font.bodySmall
                    wrapMode: Text.WordWrap
                  }
                }
                Column {
                  width: parent.block
                  spacing: Style.space(3)
                  visible: parent.both
                  Kicker { text: strings.t("episode.next") }
                  Label {
                    width: parent.width
                    text: root.ep ? root.ep.nextUp : ""
                    color: root.dim
                    font.pixelSize: Style.font.bodySmall
                    wrapMode: Text.WordWrap
                  }
                }
              }

              // Captured frames: click any thumbnail to inspect it, or remove frames before sending.
              Column {
                width: parent.width
                spacing: Style.space(6)
                visible: !root.storyView && !!root.ep && root.ep.frames.length > 0

                Item {
                  width: parent.width
                  implicitHeight: Math.max(frameInfo.implicitHeight, dropFrameBtn.implicitHeight)

                  Label {
                    id: frameInfo
                    anchors.left: parent.left
                    anchors.right: dropFrameBtn.left
                    anchors.rightMargin: Style.space(8)
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.ep && root.activeFrameIndex >= 0
                      ? strings.t("frames.selected")
                          .arg(root.activeFrameIndex + 1)
                          .arg(root.ep.frames.length)
                          .arg(R.duration(root.ep.frames[root.activeFrameIndex].at))
                      : ""
                    color: root.faint
                    font.pixelSize: Style.font.caption
                    elide: Text.ElideRight
                  }

                  Button {
                    id: dropFrameBtn
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    iconText: R.GLYPH.forget
                    text: strings.t("button.removeFrame")
                    tooltipText: strings.t("tooltip.removeFrame")
                    enabled: !root.writingThis && root.activeFramePath !== ""
                    onClicked: root.dropActiveFrame()
                  }
                }

                Grid {
                  columns: 5
                  spacing: Style.space(6)
                  Repeater {
                    model: root.ep ? root.ep.frames : []
                    delegate: Item {
                      id: strip
                      required property var modelData
                      readonly property bool on: root.activeFramePath === modelData.path
                      width: Math.floor((detail.width - Style.space(6) * 4) / 5)
                      height: Math.round(width * 9 / 16)
                      clip: true
                      Image {
                        anchors.fill: parent
                        source: R.fileUrl(strip.modelData.path)
                        sourceSize.width: 240
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true
                        opacity: strip.on ? 1 : 0.65
                      }
                      Rectangle {
                        anchors.fill: parent
                        color: "transparent"
                        border.width: Math.max(1, Style.space(2))
                        border.color: strip.on ? root.accent : "transparent"
                      }
                      MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.heroOverride = strip.modelData.path
                      }
                    }
                  }
                }
              }

              Flow {
                width: parent.width
                spacing: Style.space(6)
                visible: !!root.ep

                Button {
                  iconText: R.GLYPH.play
                  text: strings.t("button.play")
                  tooltipText: strings.t("tooltip.play")
                  enabled: root.storyView ? !!root.story : (!!root.ep && root.ep.status === "done")
                  onClicked: root.playEpisode()
                }
                Button {
                  iconText: root.ep && root.ep.status === "done" ? R.GLYPH.rewrite : R.GLYPH.writing
                  text: root.rewriteBusy ? strings.t("button.rewriting")
                    : (root.ep && root.ep.status === "done" ? strings.t("button.rewrite")
                      : strings.tn("button.sendFrames", root.ep ? root.ep.frames.length : 0).arg(root.ep ? root.ep.frames.length : 0))
                  tooltipText: !root.writerEnabled ? strings.t("tooltip.writerOff")
                    : (root.ep && root.ep.status === "done" ? strings.t("tooltip.rewrite") : strings.t("tooltip.sendFrames"))
                  visible: !root.storyView
                  enabled: root.writerEnabled && !!root.ep && !root.writingThis && root.ep.frames.length > 0
                  iconSpinning: root.rewriteBusy
                  onClicked: root.writeEpisode("")
                }
                Button {
                  iconText: R.GLYPH.story
                  text: root.storyBusy ? strings.t("button.storyBusy") : (root.storyView ? strings.t("button.episode") : strings.t("button.story"))
                  tooltipText: !root.writerEnabled && !root.story ? strings.t("tooltip.writerOff") : strings.t("tooltip.story")
                  selected: root.storyView
                  enabled: !root.storyBusy && root.doneCount > 0 && (root.writerEnabled || !!root.story)
                  iconSpinning: root.storyBusy
                  onClicked: root.storyButton()
                }
                Button {
                  iconText: R.GLYPH.forget
                  visible: !root.storyView
                  text: root.ep && root.confirmForget === root.ep.slug + "/" + root.ep.id ? strings.t("button.forgetSure") : strings.t("button.forget")
                  tooltipText: strings.t("tooltip.forget")
                  active: !!root.ep && root.confirmForget === root.ep.slug + "/" + root.ep.id
                  onClicked: root.forget()
                }
              }

              Label {
                width: parent.width
                visible: root.busyNote !== ""
                text: root.busyNote
                color: root.urgent
                wrapMode: Text.WordWrap
              }

            }
          }

          Label {
            width: parent.width
            visible: root.games.length > 0
            text: strings.t("panel.keys")
            color: root.faint
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
          }
        }
      }
    }
  }
}
