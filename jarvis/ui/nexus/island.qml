// JARVIS Dynamic Island — Qt Quick
// Compact pill (icon + status + waveform) that expands on click / Win+J
// into the full companion: robot face, greeting, chat input, mic + menu.
// Deep-black glass, thin cyan glow, spring animations. No dashboard.
import QtQuick

Item {
    id: root
    anchors.fill: parent
    focus: true

    // ---- design tokens -----------------------------------------------
    readonly property color bgTop: "#0a1219"
    readonly property color bgMain: "#05080d"
    readonly property color bgBot: "#060a10"
    readonly property color edge:  "#123647"
    readonly property color ink:   "#F3F8FC"
    readonly property color dim:   "#8495a8"
    readonly property color cy:    py ? py.accent : "#00E5FF"

    readonly property int mode: py ? py.companionState : 0
    readonly property bool open: mode === 2
    readonly property bool alerting: py ? py.notifActive : false
    readonly property bool active: py ? py.islandVisible : true
    readonly property bool motionEnabled: active &&
        !(py && (py.animationsPaused || py.reducedMotion))

    Keys.onEscapePressed: py.collapse()
    function fmtTime(value) {
        const seconds = Math.max(0, Math.floor(Number(value) || 0))
        return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0")
    }

    // =========================== the glass body ========================
    Rectangle {
        id: island
        anchors.fill: parent
        radius: root.mode === 2 ? 19 : (root.mode === 0 ? 34 : 30)
        antialiasing: true

        gradient: Gradient {
            GradientStop { position: 0.0;  color: root.bgTop }
            GradientStop { position: 0.55; color: root.bgMain }
            GradientStop { position: 1.0;  color: root.bgBot }
        }
        border.width: 1
        border.color: py && py.stateWord === "ERROR"
                      ? Qt.rgba(1, .32, .40, .52)
                      : py && py.stateWord === "SUCCESS"
                        ? Qt.rgba(.30, 1, .75, .48)
                        : Qt.rgba(0, 229/255, 255/255, 0.30)
        Behavior on border.color {
            enabled: root.motionEnabled
            ColorAnimation { duration: 220 }
        }

        // thin top reflection
        Rectangle {
            x: 24; y: 2
            width: parent.width - 48; height: 1
            color: Qt.rgba(1, 1, 1, 0.09)
        }
        // faint cyan bottom rim
        Rectangle {
            x: 70; y: parent.height - 3
            width: parent.width - 140; height: 1
            color: Qt.rgba(0, 229/255, 255/255, 0.14)
        }

        // ===================== click / drag surface =====================
        MouseArea {
            id: grab
            anchors.fill: parent
            acceptedButtons: Qt.LeftButton
            property real pressX: 0
            property real pressY: 0
            property bool moved: false
            onPressed: (m) => {
                pressX = m.x; pressY = m.y; moved = false
                py.dragPress(m.x, m.y)
            }
            onPositionChanged: (m) => {
                if (pressed) {
                    py.dragMove(m.x, m.y)
                    if (Math.abs(m.x - pressX) > 5 || Math.abs(m.y - pressY) > 5)
                        moved = true
                }
            }
            onReleased: (m) => {
                py.dragRelease(m.x, m.y)
                if (moved) return
                // clicks on interactive controls never reach here (control
                // areas are above this surface), so a clean tap = toggle
                py.toggleExpanded()
            }
        }

        // ========================== compact row =========================
        Item {
            id: miniFace
            anchors.fill: parent
            visible: root.mode === 0
            Rectangle {
                width: 52; height: 52; radius: 18
                anchors.centerIn: parent
                color: "#0b141d"
                border.color: Qt.rgba(0, 229/255, 255/255, 0.42)
                gradient: Gradient {
                    GradientStop { position: 0; color: "#102231" }
                    GradientStop { position: 1; color: "#070d14" }
                }
                RobotEyePair {
                    anchors.centerIn: parent
                    scale: 0.78
                    state: py ? py.stateWord : "ONLINE"
                }
            }
            Rectangle {
                width: 9; height: 9; radius: 5
                anchors.right: parent.right; anchors.bottom: parent.bottom
                anchors.rightMargin: 8; anchors.bottomMargin: 8
                color: py && py.stateWord === "ERROR" ? "#ff687b" : root.cy
                border.color: "#061018"; border.width: 2
            }
        }

        Row {
            id: compactRow
            anchors.left: parent.left
            anchors.leftMargin: 11
            anchors.right: parent.right
            anchors.rightMargin: 10
            anchors.verticalCenter: parent.verticalCenter
            spacing: 8
            opacity: root.mode === 1 ? 1 : 0
            Behavior on opacity {
                enabled: root.motionEnabled
                NumberAnimation { duration: 160 }
            }
            visible: opacity > 0.02

            // badge with the tiny robot face
            Rectangle {
                width: 36; height: 36; radius: 12
                color: "#0b141d"
                border.color: Qt.rgba(0, 229/255, 255/255, 0.35)
                gradient: Gradient {
                    GradientStop { position: 0; color: "#0d1822" }
                    GradientStop { position: 1; color: "#080f16" }
                }
                RobotEyePair {
                    anchors.centerIn: parent
                    scale: 0.35
                    state: py ? py.stateWord : "ONLINE"
                }
            }

            Column {
                anchors.verticalCenter: parent.verticalCenter
                spacing: 4
                Text {
                    text: "◆ JARVIS"
                    color: root.cy
                    font.family: "Consolas"
                    font.pixelSize: 13
                    font.letterSpacing: 2.4
                }
                Row {
                    spacing: 6
                    Rectangle {
                        width: 6; height: 6; radius: 3
                        y: 5
                        color: root.cy
                        SequentialAnimation on opacity {
                            running: root.motionEnabled && root.mode === 1
                            loops: Animation.Infinite
                            NumberAnimation { from: 1; to: 0.35; duration: 900 }
                            NumberAnimation { from: 0.35; to: 1; duration: 900 }
                        }
                    }
                    Text {
                        text: py ? py.statusText : "JARVIS ONLINE"
                        color: root.ink
                        font.family: "Segoe UI"
                        font.pixelSize: 9
                        elide: Text.ElideRight
                        width: 94
                    }
                }
            }

            MiniWave {
                width: 48; height: 24
                visible: !(py && py.musicAvailable)
                anchors.verticalCenter: parent.verticalCenter
                accent: root.cy
                sourceLevel: py ? py.audioLevel : 0
                sourceMuted: py ? py.muted : false
                live: py ? py.stateWord === "LISTENING"
                           || py.stateWord === "SPEAKING" : false
            }

            Rectangle {
                visible: py ? py.musicAvailable : false
                width: 42; height: 30; radius: 15
                anchors.verticalCenter: parent.verticalCenter
                color: "#0b141d"
                border.color: Qt.rgba(0, 229/255, 255/255, 0.42)
                Text {
                    anchors.centerIn: parent
                    text: py && py.musicPlaying ? "♫" : "♪"
                    color: root.cy; font.pixelSize: 17
                }
                scale: ma.pressed && root.motionEnabled ? 0.92 : 1
                Behavior on scale { NumberAnimation { duration: 120 } }
                MouseArea { id: ma; anchors.fill: parent; onClicked: py.openMusic() }
            }

            // mic chip
            Rectangle {
                width: 25; height: 25; radius: 13
                anchors.verticalCenter: parent.verticalCenter
                color: py && py.muted ? "#1c1017" : "#0b141d"
                border.color: py && py.muted
                              ? Qt.rgba(1, .36, .45, .55)
                              : Qt.rgba(0, 229/255, 255/255, 0.28)
                Text {
                    anchors.centerIn: parent
                    text: py && py.muted ? "⏸" : "🎙"
                    font.pixelSize: 12
                    color: py && py.muted ? "#ff5d73" : root.cy
                }
                MouseArea { anchors.fill: parent; onClicked: py.toggleMic() }
            }

            // pending-approval dot
            Item {
                visible: py ? py.pending : false
                width: 12; height: 30
                Rectangle {
                    width: 9; height: 9; radius: 4.5
                    color: "#ffb454"
                    anchors.centerIn: parent
                    Rectangle {
                        width: 9; height: 9; radius: 4.5
                        anchors.centerIn: parent
                        color: "#ffb454"; opacity: .4
                        SequentialAnimation on scale {
                            running: root.motionEnabled && py && py.pending
                            loops: Animation.Infinite
                            NumberAnimation { from: 1; to: 2; duration: 700 }
                            NumberAnimation { from: 2; to: 1; duration: 700 }
                        }
                    }
                }
            }
        }
    }

    // ======================= compact assistant ========================
    Item {
        id: deck
        anchors.fill: parent
        opacity: root.open && !root.alerting && !(py && py.musicOpen) ? 1 : 0
        Behavior on opacity {
            enabled: root.motionEnabled
            NumberAnimation { duration: 170 }
        }
        enabled: root.open && !root.alerting && !(py && py.musicOpen)

        Column {
            anchors.fill: parent
            anchors.margins: 14
            spacing: 8

            Row {
                width: parent.width
                height: 44
                spacing: 10
                Rectangle {
                    width: 42; height: 42; radius: 14
                    color: "#0b141d"
                    border.color: Qt.rgba(0, 229/255, 255/255, 0.34)
                    RobotEyePair {
                        anchors.centerIn: parent
                        scale: 0.48
                        state: py ? py.stateWord : "ONLINE"
                    }
                }
                Column {
                    width: parent.width - 90
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 3
                    Text {
                        text: py ? py.greeting : "JARVIS"
                        color: root.ink
                        font.family: "Segoe UI"
                        font.pixelSize: 13
                        font.bold: true
                        elide: Text.ElideRight
                        width: parent.width
                    }
                    Text {
                        text: py ? py.statusText : "JARVIS ONLINE"
                        color: root.cy
                        font.family: "Consolas"
                        font.pixelSize: 8
                        elide: Text.ElideRight
                        width: parent.width
                    }
                }
                Row {
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 8
                    Rectangle {
                        visible: py ? py.musicAvailable : false
                        width: 30; height: 30; radius: 15
                        color: "#0b141d"; border.color: Qt.rgba(0, 229/255, 255/255, 0.34)
                        Text { anchors.centerIn: parent; text: py && py.musicPlaying ? "♫" : "♪"; color: root.cy; font.pixelSize: 15 }
                        MouseArea { anchors.fill: parent; onClicked: py.openMusic() }
                    }
                    Text {
                        text: "⌄"
                        color: root.dim
                        font.pixelSize: 18
                        MouseArea { anchors.fill: parent; onClicked: py.collapse() }
                    }
                }
            }

            Row {
                width: parent.width
                height: 24
                spacing: 5
                Text {
                    text: "MODEL"
                    color: root.dim
                    font.family: "Consolas"
                    font.pixelSize: 8
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: py ? py.modelText : "MODEL ROUTER"
                    color: "#c5e1eb"
                    font.family: "Consolas"
                    font.pixelSize: 8
                    elide: Text.ElideMiddle
                    width: parent.width - 100
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: "CHANGE"
                    color: root.cy
                    font.family: "Consolas"
                    font.pixelSize: 8
                    MouseArea { anchors.fill: parent; onClicked: py.cycleModel() }
                }
            }

            ListView {
                id: chatList
                width: parent.width
                height: Math.max(100, parent.height - 190
                                  - Math.max(0, quickActions.height - 52))
                clip: true
                spacing: 6
                model: py ? py.chatMessages : []
                onCountChanged: if (count > 0) positionViewAtEnd()
                delegate: Item {
                    width: chatList.width
                    height: Math.max(28, messageText.implicitHeight + 10)
                    Rectangle {
                        anchors.fill: parent
                        radius: 8
                        color: modelData.role === "you"
                               ? Qt.rgba(0, 229/255, 255/255, .08)
                               : modelData.role === "error"
                                 ? Qt.rgba(1, .32, .40, .08)
                                 : Qt.rgba(1, 1, 1, .035)
                    }
                    Text {
                        id: messageText
                        anchors.fill: parent
                        anchors.margins: 8
                        text: modelData.text
                        color: modelData.role === "you" ? "#a8dceb"
                               : modelData.role === "error" ? "#ff9ba7" : root.ink
                        font.family: "Segoe UI"
                        font.pixelSize: 10
                        wrapMode: Text.Wrap
                    }
                }
            }

            Row {
                width: parent.width
                height: 38
                spacing: 7
                Rectangle {
                    width: parent.width - 76
                    height: 38; radius: 11
                    color: "#0b141d"
                    border.color: field.activeFocus
                                  ? Qt.rgba(0, 229/255, 255/255, .55) : root.edge
                    Text {
                        visible: field.text === "" && !field.activeFocus
                        text: "Ask JARVIS anything…"
                        color: root.dim
                        font.family: "Segoe UI"
                        font.pixelSize: 11
                        anchors.fill: parent
                        anchors.leftMargin: 10
                        verticalAlignment: Text.AlignVCenter
                    }
                    TextInput {
                        id: field
                        anchors.fill: parent
                        anchors.leftMargin: 10
                        anchors.rightMargin: 7
                        color: root.ink
                        font.family: "Segoe UI"
                        font.pixelSize: 11
                        selectByMouse: true
                        cursorVisible: activeFocus
                        verticalAlignment: TextInput.AlignVCenter
                        clip: true
                        Keys.onReturnPressed: root.submitChat()
                        Keys.onEnterPressed: root.submitChat()
                        Keys.onEscapePressed: py.collapse()
                    }
                }
                Rectangle {
                    width: 32; height: 38; radius: 10
                    color: py && py.muted ? "#251018" : "#0b141d"
                    border.color: py && py.muted ? "#ff5d73" : root.edge
                    Text {
                        anchors.centerIn: parent
                        text: py && py.muted ? "×" : "🎙"
                        color: py && py.muted ? "#ff5d73" : root.cy
                        font.pixelSize: 13
                    }
                    MouseArea { anchors.fill: parent; onClicked: py.toggleMic() }
                }
                Rectangle {
                    width: 30; height: 38; radius: 10
                    color: root.cy
                    Text { anchors.centerIn: parent; text: "›"; color: "#05131c"; font.pixelSize: 20 }
                    MouseArea { anchors.fill: parent; onClicked: root.submitChat() }
                }
            }

            Flow {
                id: quickActions
                width: parent.width
                spacing: 5
                height: childrenRect.height
                IslandChip { label: "3D EXPLAIN"; kind: "3d" }
                IslandChip { label: "WORKSPACE"; kind: "window" }
                IslandChip { label: "AGENTS"; kind: "agents" }
                IslandChip { label: "GESTURES"; kind: "gestures" }
                IslandChip { label: "SYSTEM"; kind: "system" }
                IslandChip { label: "FLIGHTS"; kind: "flights" }
                IslandChip { label: "TOOLS"; kind: "tools" }
                IslandChip { label: "POSITION: TOP CENTRE"; kind: "reset-position" }
                IslandChip { label: py && py.alwaysOnTop ? "TOP ON" : "TOP OFF"; kind: "top" }
                IslandChip { label: "CLEAR"; kind: "clear" }
                IslandChip { label: py && py.pinned ? "PINNED" : "PIN"; kind: "pin" }
            }
        }
    }

    function submitChat() {
        const t = (field.text || "").trim()
        if (!t) return
        field.text = ""
        py.sendChat(t)
    }

    // ======================= notification surface =====================
    Item {
        objectName: "notifSurf"
        anchors.fill: parent
        opacity: root.alerting ? 1 : 0
        Behavior on opacity {
            enabled: root.motionEnabled
            NumberAnimation { duration: 160 }
        }
        enabled: root.alerting

        Row {
            anchors.fill: parent
            anchors.leftMargin: 24
            anchors.rightMargin: 24
            spacing: 14

            Rectangle {
                width: 48; height: 48; radius: 13
                anchors.verticalCenter: parent.verticalCenter
                color: "#191008"
                border.color: Qt.rgba(1, .71, .33, .5)
                Text {
                    anchors.centerIn: parent
                    text: "⚠"; color: "#ffb454"; font.pixelSize: 17
                }
            }
            Column {
                anchors.verticalCenter: parent.verticalCenter
                spacing: 4
                width: parent.width - 66
                Text {
                    text: py ? py.notifTitle : ""
                    color: "#ffb454"
                    font.family: "Segoe UI"
                    font.bold: true
                    font.pixelSize: 13
                    elide: Text.ElideRight
                    width: parent.width
                }
                Text {
                    text: py ? py.notifDetail : ""
                    color: root.dim
                    font.family: "Segoe UI"
                    font.pixelSize: 11
                    wrapMode: Text.Wrap
                    elide: Text.ElideRight
                    width: parent.width
                }
                Text {
                    text: "APPROVAL REQUESTED — opens the JARVIS window"
                    color: "#6d7d8c"
                    font.family: "Consolas"
                    font.pixelSize: 9
                    font.letterSpacing: 1.2
                }
            }
        }
        MouseArea {
            anchors.fill: parent
            onClicked: py.menuAction("window")
        }
    }

    // Contextual VYNEX controls share the Island's animated compact surface.
    Item {
        id: musicPanel
        anchors.fill: parent
        visible: py ? (py.musicOpen || opacity > 0.01) : false
        opacity: py && py.musicOpen && py.musicAvailable ? 1 : 0
        enabled: py ? (py.musicOpen && py.musicAvailable) : false
        Behavior on opacity { enabled: root.motionEnabled; NumberAnimation { duration: 180 } }

        Column {
            anchors.fill: parent
            anchors.margins: 18
            spacing: 13
            Row {
                width: parent.width; height: 25
                Text { text: "VYNEX"; color: root.cy; font.pixelSize: 11; font.letterSpacing: 2; anchors.verticalCenter: parent.verticalCenter }
                Item { width: parent.width - 110; height: 1 }
                Text {
                    text: "⌄"; color: root.dim; font.pixelSize: 20
                    MouseArea { anchors.fill: parent; onClicked: py.collapse() }
                }
                Text {
                    text: "↗"; color: root.dim; font.pixelSize: 16
                    MouseArea { anchors.fill: parent; onClicked: py.openVynex() }
                }
            }
            Row {
                width: parent.width; height: 180; spacing: 14
                Rectangle {
                    width: 168; height: 168; radius: 16
                    color: "#0b141d"; border.color: root.edge
                    Image { anchors.fill: parent; anchors.margins: 1; source: py ? py.musicArtwork : ""; fillMode: Image.PreserveAspectCrop; cache: true; asynchronous: true }
                    Text { anchors.centerIn: parent; text: "♫"; color: root.cy; font.pixelSize: 40; visible: !py || !py.musicArtwork }
                }
                Column {
                    width: parent.width - 182; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                    Text { text: py ? py.musicTitle : ""; color: root.ink; font.pixelSize: 17; font.bold: true; elide: Text.ElideRight; width: parent.width }
                    Text { text: py ? py.musicArtist : ""; color: root.dim; font.pixelSize: 12; elide: Text.ElideRight; width: parent.width }
                    Text { text: py && py.musicPlaylist ? "Playlist · " + py.musicPlaylist : ""; color: root.dim; font.pixelSize: 9; elide: Text.ElideRight; width: parent.width; visible: !!(py && py.musicPlaylist) }
                    Text { text: py ? (py.musicPlaying ? "PLAYING" : "PAUSED") : ""; color: root.cy; font.pixelSize: 9; font.letterSpacing: 1.5 }
                }
            }
            Item {
                width: parent.width; height: 28
                Rectangle { x: 0; y: 12; width: parent.width; height: 4; radius: 2; color: "#1b2a35" }
                Rectangle { x: 0; y: 12; width: parent.width * (py && py.musicDuration > 0 ? Math.min(1, py.musicPosition / py.musicDuration) : 0); height: 4; radius: 2; color: root.cy }
                MouseArea { anchors.fill: parent; onClicked: py.musicSeek((mouse.x / width) * py.musicDuration) }
                Text { anchors.left: parent.left; anchors.bottom: parent.bottom; text: py ? fmtTime(py.musicPosition) : "0:00"; color: root.dim; font.pixelSize: 9 }
                Text { anchors.right: parent.right; anchors.bottom: parent.bottom; text: py ? fmtTime(py.musicDuration) : "0:00"; color: root.dim; font.pixelSize: 9 }
            }
            Row {
                anchors.horizontalCenter: parent.horizontalCenter; spacing: 23; height: 44
                Repeater {
                    model: [{ label: "|◀", action: "previous" }, { label: py && py.musicPlaying ? "Ⅱ" : "▶", action: "toggle" }, { label: "▶|", action: "next" }]
                    delegate: Rectangle {
                        width: index === 1 ? 44 : 38; height: width; radius: width / 2
                        anchors.verticalCenter: parent.verticalCenter
                        color: index === 1 ? root.cy : "#111d27"
                        Text { anchors.centerIn: parent; text: modelData.label; color: index === 1 ? "#061018" : root.ink; font.pixelSize: 15 }
                        MouseArea { anchors.fill: parent; onClicked: py.musicControl(modelData.action) }
                    }
                }
            }
            Row {
                width: parent.width; spacing: 10
                Text { text: "VOL"; color: root.dim; font.pixelSize: 9; anchors.verticalCenter: parent.verticalCenter }
                Rectangle {
                    width: parent.width - 70; height: 24; color: "transparent"
                    Rectangle { x: 0; y: 10; width: parent.width; height: 4; radius: 2; color: "#1b2a35" }
                    Rectangle { x: 0; y: 10; width: parent.width * (py ? py.musicVolume : 0); height: 4; radius: 2; color: root.cy }
                    MouseArea {
                        anchors.fill: parent
                        function setFromMouse(mouse) { py.musicSetVolume(Math.max(0, Math.min(1, mouse.x / width))) }
                        onClicked: setFromMouse(mouse)
                        onPositionChanged: if (pressed) setFromMouse(mouse)
                    }
                }
                Text { text: py ? Math.round(py.musicVolume * 100) + "%" : ""; color: root.dim; font.pixelSize: 9; anchors.verticalCenter: parent.verticalCenter }
            }
        }
    }

    // ====================== inline components ==========================
    component RobotEyePair: Item {
        id: pair
        width: 46; height: 30
        property string state: "ONLINE"
        property bool active: root.active

        // Eye offset in pixels, driven by the bridge's gaze values (-1..1).
        // A spring makes the look feel alive rather than snapping frame to
        // frame; the clamp keeps the pupils inside the sockets.
        property real eyeShiftX: (py ? py.gazeX : 0) * 3.2
        property real eyeShiftY: (py ? py.gazeY : 0) * 2.4

        Behavior on eyeShiftX {
            enabled: root.motionEnabled
            SpringAnimation { spring: 6; damping: 0.55 }
        }
        Behavior on eyeShiftY {
            enabled: root.motionEnabled
            SpringAnimation { spring: 6; damping: 0.55 }
        }

        readonly property bool listening: state === "LISTENING"
        readonly property bool thinking: state === "THINKING" || state === "WORKING"
        readonly property bool speaking: state === "SPEAKING"
        readonly property bool success: state === "SUCCESS"
        readonly property bool down: state === "IDLE" || state === "ERROR"
        property real thinkingPhase: 0
        Timer {
            interval: 40
            repeat: true
            running: pair.active && pair.thinking && root.motionEnabled
            onTriggered: {
                pair.thinkingPhase = (pair.thinkingPhase + 0.18) % (Math.PI * 2)
                thoughtRing.requestPaint()
            }
        }
        Canvas {
            id: thoughtRing
            x: 2; y: 1; width: 42; height: 28
            visible: pair.thinking
            opacity: 0.9
            onPaint: {
                const ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                if (!pair.thinking) return
                ctx.beginPath()
                ctx.lineWidth = 1.5
                ctx.lineCap = "round"
                ctx.strokeStyle = "#69dff5"
                ctx.arc(width / 2, height / 2, 11,
                        pair.thinkingPhase, pair.thinkingPhase + Math.PI * 1.35)
                ctx.stroke()
            }
        }
        property bool blink: false
        Timer {
            running: pair.active && root.motionEnabled
                     && !pair.thinking && !pair.down
            interval: 2600
            repeat: true
            onTriggered: {
                pair.blink = true
                backTimer.start()
            }
        }
        Timer {
            id: backTimer
            interval: 130
            onTriggered: pair.blink = false
        }

        Rectangle {
            id: eyeL
            x: 6 + pair.eyeShiftX; y: 5 + pair.eyeShiftY
            width: pair.thinking ? 12 : 13
            height: pair.down ? 3 : (pair.blink ? 3 : 16)
            radius: pair.down || pair.blink ? 1.5 : 6
            color: pair.down ? "#33475a" : "#8ff3ff"
            Behavior on width {
                enabled: root.motionEnabled
                NumberAnimation { duration: 180 }
            }
            Behavior on height {
                enabled: root.motionEnabled
                NumberAnimation { duration: 90 }
            }
            Rectangle {
                id: sparkleL
                x: 2; y: 2
                width: 4; height: 4; radius: 2
                color: "#ffffff"
                visible: !pair.down && !pair.thinking && !pair.blink
            }
        }
        Rectangle {
            x: pair.width - 19 + pair.eyeShiftX; y: 5 + pair.eyeShiftY
            width: eyeL.width
            height: eyeL.height
            radius: eyeL.radius
            color: eyeL.color
            Rectangle {
                x: 2; y: 2
                width: 4; height: 4; radius: 2
                color: "#ffffff"
                visible: sparkleL.visible
            }
        }
        Canvas {
            id: mouth
            x: 13; y: 21
            width: 20; height: 9
            antialiasing: true
            property real talkPhase: 0
            SequentialAnimation on talkPhase {
                running: pair.speaking && root.motionEnabled
                loops: Animation.Infinite
                NumberAnimation { from: 0; to: 1; duration: 130 }
                NumberAnimation { from: 1; to: 0; duration: 130 }
            }
            onTalkPhaseChanged: requestPaint()
            onStateChanged: requestPaint()
            function prepaint() {
                requestPaint()
            }
            onPaint: {
                const ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                ctx.lineWidth = 2
                ctx.lineCap = "round"
                if (pair.thinking) {
                    ctx.strokeStyle = "#3aa6c4"
                    ctx.beginPath()
                    ctx.moveTo(2, 5); ctx.lineTo(width - 2, 5)
                    ctx.stroke()
                } else if (pair.speaking) {
                    ctx.strokeStyle = "#5be6ff"
                    ctx.beginPath()
                    ctx.moveTo(2, 4)
                    ctx.quadraticCurveTo(width/2, 2 + talkPhase * 6, width - 2, 4)
                    ctx.stroke()
                } else if (pair.success) {
                    ctx.strokeStyle = "#70ffd0"
                    ctx.beginPath()
                    ctx.moveTo(2, 2); ctx.lineTo(8, 6); ctx.lineTo(18, 1)
                    ctx.stroke()
                } else if (state === "ERROR") {
                    ctx.strokeStyle = "#ff7583"
                    ctx.beginPath()
                    ctx.moveTo(2, 2); ctx.lineTo(8, 7); ctx.lineTo(13, 2); ctx.lineTo(18, 7)
                    ctx.stroke()
                } else {
                    ctx.strokeStyle = pair.down ? "#33475a" : "#49e2ff"
                    ctx.beginPath()
                    ctx.moveTo(3, 2)
                    ctx.quadraticCurveTo(width/2, 8, width - 3, 2)
                    ctx.stroke()
                }
            }
        }
        onStateChanged: mouth.requestPaint()
    }
    // Small reactive waveform: reads the shared audio level; live shortcut
    component MiniWave: Canvas {
        id: wave
        property real sourceLevel: 0
        property bool sourceMuted: false
        property bool live: false
        property color accent: "#00E5FF"
        property var bars: []
        antialiasing: true

        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            const cy = height / 2
            const step = width / bars.length
            for (let i = 0; i < bars.length; i++) {
                const h = Math.max(2, bars[i] * height * 0.9)
                ctx.fillStyle = accent
                ctx.globalAlpha = 0.3 + bars[i] * 0.7
                roundRect(ctx, i * step + 2, cy - h/2, Math.max(2, step - 3), h, 2)
                ctx.fill()
            }
            ctx.globalAlpha = 1
        }
        function roundRect(c, x, y, w, h, r) {
            c.beginPath()
            c.moveTo(x + r, y)
            c.arcTo(x + w, y, x + w, y + h, r)
            c.arcTo(x + w, y + h, x, y + h, r)
            c.arcTo(x, y + h, x, y, r)
            c.arcTo(x, y, x + w, y, r)
            c.closePath()
        }
        function pushSample() {
            bars.push(sourceMuted ? 0 : sourceLevel)
            while (bars.length > 24) bars.shift()
            requestPaint()
        }
        Timer {
            interval: 62
            repeat: true
            running: wave.visible && root.motionEnabled
            onTriggered: wave.pushSample()
        }
    }

    component IslandChip: Rectangle {
        id: chip
        width: labelTx.width + 20
        height: 24
        radius: 12
        color: "#0b141d"
        border.color: Qt.rgba(0, 229/255, 255/255, 0.26)

        property string label: ""
        property string kind: ""

        Row {
            anchors.centerIn: parent
            spacing: 5
            Rectangle {
                width: 4; height: 4; radius: 2
                anchors.verticalCenter: parent.verticalCenter
                color: root.cy
            }
            Text {
                id: labelTx
                anchors.verticalCenter: parent.verticalCenter
                text: chip.label
                color: "#cfe6f2"
                font.family: "Consolas"
                font.pixelSize: 9
                font.letterSpacing: 1.8
            }
        }
        MouseArea {
            id: chipClick
            anchors.fill: parent
            hoverEnabled: true
            onEntered: chip.border.color = Qt.rgba(0, 229/255, 255/255, 0.55)
            onExited: chip.border.color = Qt.rgba(0, 229/255, 255/255, 0.26)
            onClicked: {
            if (chip.kind === "pin") py.togglePin()
            else py.menuAction(chip.kind)
        }
        }
        scale: chipClick.pressed && root.motionEnabled ? 0.93 : 1
        Behavior on scale {
            enabled: root.motionEnabled
            SpringAnimation { spring: 5; damping: 0.4 }
        }
    }

    // focus chat input when the island expands
    Connections {
        target: py
        function onExpandedChanged() {
            if (py.expanded && !py.notifActive)
                field.forceActiveFocus()
        }
        function onChatChanged() {
            Qt.callLater(function() { chatList.positionViewAtEnd() })
        }
    }
}
