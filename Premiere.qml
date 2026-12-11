import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import "Recap.js" as R

// "Previously on…" over the game while it loads: the frames you left off
// with, slow-panned like a TV cold open, the narration captioned line by
// line, then where you stopped and what was next. Click anywhere to skip;
// it leaves on its own when the narration ends. It never takes the
// keyboard, so the game keeps every key.
//
// Everything shown arrives through Recap.cleanPayload(): plain short text,
// and only image paths inside the journal's own folder.
PanelWindow {
  id: win

  signal finished()

  property var payload: null
  readonly property var ep: payload ? payload.episode : null
  property bool withVoice: false
  property var slides: []
  property int slide: 0
  property int slideDur: 4000
  property var captions: []
  property var captionAt: []
  property int caption: -1
  property double startedAt: 0
  property double elapsed: 0
  property int hold: 15000
  property bool shown: false
  property bool leaving: false

  color: "transparent"
  exclusionMode: ExclusionMode.Ignore
  WlrLayershell.namespace: "previously-on"
  WlrLayershell.layer: WlrLayer.Overlay
  WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
  anchors {
    top: true
    bottom: true
    left: true
    right: true
  }

  // One unit per 1536 logical px of a 16:9 screen, so it reads the same on
  // the desk and on the living-room TV.
  readonly property real u: Math.max(0.6, Math.min(width, height * 16 / 9) / 1536)
  readonly property color accent: Commons.Color.accent
  // Fixed light ink: this always sits on a near-black scrim, whatever the theme.
  readonly property color ink: "#f3efe8"
  readonly property color inkDim: "#b9b3aa"
  readonly property color inkFaint: "#7d776f"
  readonly property string serif: Qt.fontFamilies().indexOf("Noto Serif") >= 0 ? "Noto Serif" : Style.font.family
  readonly property string sans: Qt.fontFamilies().indexOf("Noto Sans") >= 0 ? "Noto Sans" : Style.font.family
  readonly property bool motion: Style.duration(1000) > 0

  function play(p, voice) {
    payload = p
    withVoice = voice
    slides = R.slideshow(p.episode)
    hold = R.holdMs(p.episode, voice)
    slideDur = R.slideMs(slides.length, Math.max(4000, hold - 1500))
    captions = voice ? R.sentences(p.episode.spoken) : []
    captionAt = R.captionTimes(captions, p.episode.audioMs)
    caption = -1
    slide = 0
    startedAt = Date.now()
    elapsed = 0
    leaving = false
    shown = true
    clock.restart()
  }

  function dismiss() {
    if (leaving) return
    leaving = true
    shown = false
    clock.stop()
    outTimer.restart()
  }

  function step() {
    elapsed = Date.now() - startedAt
    var c = -1
    for (var i = 0; i < captionAt.length; i++) if (elapsed >= captionAt[i]) c = i
    if (c !== caption) caption = c
    var s = slides.length > 0 ? Math.min(slides.length - 1, Math.floor(elapsed / slideDur)) : 0
    if (s !== slide) slide = s
    if (elapsed >= hold) dismiss()
  }

  Timer {
    id: clock
    interval: 80
    repeat: true
    onTriggered: if (win) win.step()
  }

  Timer {
    id: outTimer
    interval: Style.duration(180) + 40
    onTriggered: if (win) win.finished()
  }

  // Click anywhere to skip.
  MouseArea {
    id: clickArea
    anchors.fill: parent
    cursorShape: Qt.PointingHandCursor
    onClicked: win.dismiss()
  }

  // ------------------------------------------------------------------ scrim

  Rectangle {
    anchors.fill: parent
    color: "#050505"
    opacity: win.shown ? 0.92 : 0
    Behavior on opacity {
      NumberAnimation { duration: win.shown ? Style.duration(280) : Style.duration(160); easing.type: Easing.OutCubic }
    }
  }

  // ------------------------------------------------------------------ stage

  Item {
    id: stage
    anchors.centerIn: parent
    width: screenBox.width
    height: column.implicitHeight
    opacity: win.shown ? 1 : 0
    scale: win.shown ? 1 : 0.97
    Behavior on opacity {
      NumberAnimation { duration: win.shown ? Style.duration(280) : Style.duration(140); easing.type: Easing.OutCubic }
    }
    Behavior on scale {
      NumberAnimation { duration: Style.duration(280); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
    }

    Column {
      id: column
      width: parent.width
      spacing: 0

      // Kicker: PREVIOUSLY ON ............................. 3 DAYS LATER
      Item {
        width: parent.width
        height: kicker.implicitHeight

        Text {
          id: kicker
          textFormat: Text.PlainText
          text: "PREVIOUSLY ON"
          color: win.accent
          font.family: win.sans
          font.pixelSize: Math.round(15 * win.u)
          font.weight: Font.DemiBold
          font.letterSpacing: 6 * win.u
        }
        Text {
          anchors.right: parent.right
          anchors.baseline: kicker.baseline
          textFormat: Text.PlainText
          text: !win.payload ? "" : (win.payload.sample ? "A SAMPLE EPISODE" : R.away(win.payload.away).toUpperCase())
          color: win.inkFaint
          font.family: win.sans
          font.pixelSize: Math.round(13 * win.u)
          font.letterSpacing: 4 * win.u
        }
      }

      Item { width: 1; height: Math.round(6 * win.u) }

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: win.payload ? win.payload.game.name : ""
        color: win.ink
        font.family: win.serif
        font.pixelSize: Math.round(46 * win.u)
        font.weight: Font.Medium
        elide: Text.ElideRight
        maximumLineCount: 1
      }

      Item { width: 1; height: Math.round(14 * win.u) }

      // ------------------------------------------------------- the screen
      Item {
        id: screenBox
        // Whatever room the words leave, up to 62 % of the width.
        width: Math.round(Math.max(320 * win.u, Math.min(win.width * 0.62, (win.height - 400 * win.u) * 16 / 9)))
        height: Math.round(width * 9 / 16)
        clip: true

        Rectangle { anchors.fill: parent; color: "#000000" }

        Repeater {
          model: win.slides
          delegate: Image {
            id: shot
            required property string modelData
            required property int index
            readonly property bool current: index === win.slide
            // Each frame drifts its own way: in, then out, left, then right.
            readonly property real dir: index % 2 === 0 ? 1 : -1
            property real kb: 0
            anchors.fill: parent
            source: R.fileUrl(modelData)
            sourceSize.width: 1280
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            cache: false
            smooth: true
            opacity: current ? 1 : 0
            scale: 1.02 + 0.07 * (index % 2 === 0 ? kb : 1 - kb)
            transform: Translate { x: shot.dir * (shot.kb - 0.5) * screenBox.width * 0.025 }
            Behavior on opacity {
              NumberAnimation { duration: win.motion ? 700 : 0; easing.type: Easing.InOutSine }
            }
            NumberAnimation on kb {
              id: drift
              running: false
              from: 0
              to: 1
              duration: win.slideDur + 900
              easing.type: Easing.Linear
            }
            onCurrentChanged: if (current && win.motion) drift.restart()
            Component.onCompleted: if (current && win.motion) drift.restart()
          }
        }

        // Film grain and a vignette so the frames read as a cold open.
        Rectangle {
          anchors.fill: parent
          gradient: Gradient {
            GradientStop { position: 0.0; color: "#00000000" }
            GradientStop { position: 0.58; color: "#00000000" }
            GradientStop { position: 1.0; color: "#d8000000" }
          }
        }
        Rectangle {
          anchors.fill: parent
          color: "transparent"
          border.width: Math.max(1, Math.round(win.u))
          border.color: Qt.rgba(1, 1, 1, 0.12)
        }

        // EPISODE 4 · THE DRAIN TUNNEL FOREMAN
        Column {
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.bottom: parent.bottom
          anchors.margins: Math.round(22 * win.u)
          spacing: Math.round(4 * win.u)

          Text {
            width: parent.width
            textFormat: Text.PlainText
            text: R.badge(win.payload).toUpperCase()
            color: win.accent
            font.family: win.sans
            font.pixelSize: Math.round(12 * win.u)
            font.weight: Font.DemiBold
            font.letterSpacing: 4 * win.u
          }
          Text {
            width: parent.width
            textFormat: Text.PlainText
            text: win.payload && win.payload.season ? R.duration(win.ep.played) + " played" : (win.ep ? win.ep.title : "")
            color: win.ink
            font.family: win.serif
            font.pixelSize: Math.round(30 * win.u)
            font.italic: true
            elide: Text.ElideRight
            maximumLineCount: 1
          }
        }

        Text {
          anchors.right: parent.right
          anchors.top: parent.top
          anchors.margins: Math.round(14 * win.u)
          textFormat: Text.PlainText
          text: "Click to skip"
          color: Qt.rgba(1, 1, 1, 0.45)
          font.family: win.sans
          font.pixelSize: Math.round(12 * win.u)
          style: Text.Raised
          styleColor: Qt.rgba(0, 0, 0, 0.6)
        }

        // Progress: a hairline along the bottom edge.
        Rectangle {
          anchors.left: parent.left
          anchors.bottom: parent.bottom
          height: Math.max(2, Math.round(2 * win.u))
          width: parent.width * Math.max(0, Math.min(1, win.elapsed / Math.max(1, win.hold)))
          color: win.accent
          opacity: 0.85
        }
      }

      Item { width: 1; height: Math.round(20 * win.u) }

      // ---------------------------------------------------------- captions
      Item {
        width: parent.width
        height: Math.round(86 * win.u)

        Repeater {
          model: win.captions
          delegate: Text {
            required property string modelData
            required property int index
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.top
            width: parent.width * 0.9
            textFormat: Text.PlainText
            text: modelData
            color: win.ink
            font.family: win.sans
            font.pixelSize: Math.round(25 * win.u)
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            maximumLineCount: 2
            elide: Text.ElideRight
            lineHeight: 1.15
            opacity: index === win.caption ? 1 : 0
            Behavior on opacity {
              NumberAnimation { duration: Style.duration(240); easing.type: Easing.OutCubic }
            }
          }
        }

        // Without the voice: the recap to read.
        Text {
          visible: !win.withVoice
          anchors.fill: parent
          textFormat: Text.PlainText
          text: win.ep ? win.ep.recap : ""
          color: win.ink
          font.family: win.sans
          font.pixelSize: Math.round(21 * win.u)
          horizontalAlignment: Text.AlignHCenter
          wrapMode: Text.WordWrap
          maximumLineCount: 4
          elide: Text.ElideRight
          lineHeight: 1.15
        }
      }

      Item { width: 1; height: Math.round(14 * win.u) }

      Rectangle {
        width: parent.width
        height: Math.max(1, Math.round(win.u))
        color: Qt.rgba(1, 1, 1, 0.10)
      }

      Item { width: 1; height: Math.round(16 * win.u) }

      // --------------------------------------- where you stopped / next
      Row {
        id: footer
        width: parent.width
        spacing: Math.round(36 * win.u)
        readonly property bool hasNext: !!(win.ep && win.ep.nextUp)
        readonly property real blockWidth: hasNext ? (width - spacing) / 2 : width

        Column {
          width: footer.blockWidth
          spacing: Math.round(6 * win.u)
          Text {
            textFormat: Text.PlainText
            text: "WHERE YOU STOPPED"
            color: win.accent
            font.family: win.sans
            font.pixelSize: Math.round(11 * win.u)
            font.weight: Font.DemiBold
            font.letterSpacing: 3 * win.u
          }
          Text {
            width: parent.width
            textFormat: Text.PlainText
            text: win.ep ? win.ep.stoppedAt : ""
            color: win.inkDim
            font.family: win.sans
            font.pixelSize: Math.round(16 * win.u)
            wrapMode: Text.WordWrap
            maximumLineCount: 3
            elide: Text.ElideRight
          }
        }

        Column {
          visible: footer.hasNext
          width: footer.blockWidth
          spacing: Math.round(6 * win.u)
          Text {
            textFormat: Text.PlainText
            text: "NEXT"
            color: win.accent
            font.family: win.sans
            font.pixelSize: Math.round(11 * win.u)
            font.weight: Font.DemiBold
            font.letterSpacing: 3 * win.u
          }
          Text {
            width: parent.width
            textFormat: Text.PlainText
            text: win.ep ? win.ep.nextUp : ""
            color: win.inkDim
            font.family: win.sans
            font.pixelSize: Math.round(16 * win.u)
            wrapMode: Text.WordWrap
            maximumLineCount: 3
            elide: Text.ElideRight
          }
        }
      }


    }
  }
}
