// NEO floating companion — original Windows-first liquid-glass interface.
import QtQuick

Item {
    id: root
    anchors.fill: parent
    focus: true
    readonly property var assistantBridge: py

    readonly property color ink: "#F3F7FF"
    readonly property color mutedInk: "#99A6BA"
    readonly property color accent: py ? py.accent : "#52D8F5"
    readonly property color panel: "#10141D"
    readonly property color panelRaised: "#171D29"
    readonly property int mode: py ? py.companionState : 0
    readonly property bool expanded: mode === 2
    readonly property bool musicOpen: py ? py.musicOpen : false
    readonly property bool musicReady: py ? py.musicAvailable : false
    readonly property bool notificationOpen: py ? py.notifActive : false
    readonly property bool motion: py && py.islandVisible
                                  && !py.animationsPaused && !py.reducedMotion

    Keys.onEscapePressed: py.collapse()

    function fmtTime(value) {
        const seconds = Math.max(0, Math.floor(Number(value) || 0))
        return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0")
    }
    function submitChat() {
        const message = (field.text || "").trim()
        if (!message) return
        field.text = ""
        py.sendChat(message)
    }

    Timer {
        id: hoverCollapse
        interval: 320
        onTriggered: if (py) py.hoverCompact(false)
    }
    HoverHandler {
        onHoveredChanged: {
            if (hovered) {
                hoverCollapse.stop()
                if (py) py.hoverCompact(true)
            } else {
                hoverCollapse.start()
            }
        }
    }

    // One native glass surface morphs between the icon, glance bar and deck.
    Rectangle {
        id: glass
        anchors.fill: parent
        radius: root.expanded ? 24 : (root.mode === 0 ? 30 : 38)
        antialiasing: true
        gradient: Gradient {
            GradientStop { position: 0.0; color: root.expanded ? "#171B27" : "#161A24" }
            GradientStop { position: 0.52; color: "#0C1018" }
            GradientStop { position: 1.0; color: "#090C12" }
        }
        border.width: 1
        border.color: root.notificationOpen ? "#EFB862"
                    : py && py.stateWord === "ERROR" ? "#E86C82"
                    : Qt.rgba(root.accent.r, root.accent.g, root.accent.b,
                              root.mode === 2 ? 0.34 : 0.55)
        Behavior on radius { enabled: root.motion; NumberAnimation { duration: 240; easing.type: Easing.OutCubic } }
        Behavior on border.color { enabled: root.motion; ColorAnimation { duration: 220 } }
        Behavior on scale { enabled: root.motion; SpringAnimation { spring: 5; damping: 0.45 } }
        scale: root.mode === 0 && pointer.containsMouse && root.motion ? 1.035 : 1

        Rectangle {
            x: 22; y: 1; width: Math.max(0, parent.width - 44); height: 1
            radius: 1; color: "#FFFFFF"; opacity: 0.10
        }
        Rectangle {
            x: 52; y: parent.height - 2; width: Math.max(0, parent.width - 104); height: 1
            radius: 1; color: root.accent; opacity: 0.26
        }

        MouseArea {
            id: pointer
            anchors.fill: parent
            acceptedButtons: Qt.LeftButton
            hoverEnabled: true
            property real originX: 0
            property real originY: 0
            property bool dragged: false
            onPressed: (mouse) => {
                originX = mouse.x; originY = mouse.y; dragged = false
                py.dragPress(mouse.x, mouse.y)
            }
            onPositionChanged: (mouse) => {
                if (!pressed) return
                py.dragMove(mouse.x, mouse.y)
                if (Math.abs(mouse.x - originX) > 5 || Math.abs(mouse.y - originY) > 5)
                    dragged = true
            }
            onReleased: (mouse) => {
                py.dragRelease(mouse.x, mouse.y)
                if (!dragged) py.toggleExpanded()
            }
        }

        // Tiny companion: a calm branded mark with a real state light.
        Item {
            anchors.fill: parent
            visible: root.mode === 0 && !root.notificationOpen
            Rectangle {
                width: 48; height: 48; radius: 17; anchors.centerIn: parent
                gradient: Gradient {
                    GradientStop { position: 0; color: "#283A59" }
                    GradientStop { position: 1; color: "#111927" }
                }
                border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, .62)
                Text {
                    anchors.centerIn: parent; text: "N"
                    color: root.ink; font.family: "Segoe UI Variable Display"
                    font.pixelSize: 28; font.weight: Font.DemiBold
                }
            }
            Rectangle {
                width: 9; height: 9; radius: 5
                anchors.right: parent.right; anchors.bottom: parent.bottom
                anchors.rightMargin: 7; anchors.bottomMargin: 7
                color: py && py.stateWord === "ERROR" ? "#F07887"
                     : py && py.muted ? "#788395" : root.accent
                border.width: 2; border.color: "#0B0E14"
            }
        }

        // Glance bar: now-playing replaces the waveform only when a real
        // VYNEX track is confirmed; no synthetic player state is shown.
        Row {
            id: glance
            anchors.fill: parent
            anchors.leftMargin: 14; anchors.rightMargin: 14
            spacing: 10
            visible: root.mode === 1 && !root.notificationOpen
            opacity: visible ? 1 : 0
            Behavior on opacity { enabled: root.motion; NumberAnimation { duration: 130 } }

            Rectangle {
                width: 38; height: 38; radius: 13
                anchors.verticalCenter: parent.verticalCenter
                gradient: Gradient {
                    GradientStop { position: 0; color: "#233653" }
                    GradientStop { position: 1; color: "#111825" }
                }
                border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, .42)
                Text { anchors.centerIn: parent; text: "N"; color: root.ink; font.pixelSize: 21; font.weight: Font.DemiBold }
            }
            Rectangle { width: 1; height: 34; anchors.verticalCenter: parent.verticalCenter; color: "#313847" }

            Rectangle {
                visible: root.musicReady
                width: 42; height: 42; radius: 12
                anchors.verticalCenter: parent.verticalCenter
                color: "#151B26"; clip: true
                Image {
                    anchors.fill: parent
                    source: py ? py.musicArtwork : ""
                    fillMode: Image.PreserveAspectCrop; asynchronous: true; cache: true
                }
                MouseArea { anchors.fill: parent; onClicked: py.openMusic() }
            }

            Column {
                width: root.musicReady ? 142 : (py && py.pending ? 112 : 132)
                anchors.verticalCenter: parent.verticalCenter; spacing: 3
                Text {
                    width: parent.width; elide: Text.ElideRight
                    text: root.musicReady ? (py.musicTitle || "Now playing") : "NEO"
                    color: root.ink; font.family: "Segoe UI"; font.pixelSize: 12; font.weight: Font.DemiBold
                }
                Text {
                    width: parent.width; elide: Text.ElideRight
                    text: root.musicReady ? (py.musicArtist || "VYNEX")
                         : (py ? py.statusText : "Ready")
                    color: root.musicReady ? root.accent : root.mutedInk
                    font.family: "Segoe UI"; font.pixelSize: 10
                }
            }

            MiniWave {
                visible: !root.musicReady
                height: 25; anchors.verticalCenter: parent.verticalCenter
                sourceLevel: py ? py.audioLevel : 0
                sourceMuted: py ? py.muted : false
                live: py ? py.stateWord === "LISTENING" || py.stateWord === "SPEAKING" : false
                accent: root.accent
                width: py && py.pending ? 28 : 42
            }

            Item { width: Math.max(0, parent.width - 38 - 1 - (root.musicReady ? 42 : 0) -
                                   (root.musicReady ? 142 : (py && py.pending ? 112 : 132)) -
                                   (root.musicReady ? 0 : (py && py.pending ? 28 : 42)) -
                                   34 - (py && py.pending ? 30 : 0) - 30 -
                                   (py && py.pending ? 70 : 60)); height: 1 }

            RoundButton {
                width: 34; height: 34; anchors.verticalCenter: parent.verticalCenter
                label: py && py.muted ? "OFF" : "MIC"
                tint: py && py.muted ? "#EB7485" : root.accent
                onActivated: py.toggleMic()
            }
            RoundButton {
                visible: py ? py.pending : false
                width: 30; height: 34; anchors.verticalCenter: parent.verticalCenter
                label: "!"; tint: "#F2B761"
                onActivated: py.menuAction("window")
            }
            RoundButton {
                width: 30; height: 34; anchors.verticalCenter: parent.verticalCenter
                label: "⌄"; tint: root.mutedInk
                onActivated: py.toggleExpanded()
            }

            MouseArea {
                anchors.fill: parent
                z: -1
                onClicked: root.musicReady ? py.openMusic() : py.toggleExpanded()
            }
        }

        // Notification capsule remains a real confirmation affordance.
        Row {
            anchors.fill: parent; anchors.leftMargin: 20; anchors.rightMargin: 20
            spacing: 12; visible: root.notificationOpen
            Text { text: "!"; color: "#F2B761"; font.pixelSize: 22; anchors.verticalCenter: parent.verticalCenter }
            Column {
                width: parent.width - 54; anchors.verticalCenter: parent.verticalCenter; spacing: 3
                Text { width: parent.width; text: py ? py.notifTitle : "Approval required"; color: "#FFD18C"; font.pixelSize: 12; font.weight: Font.DemiBold; elide: Text.ElideRight }
                Text { width: parent.width; text: py ? py.notifDetail : "Open NEO to review"; color: root.mutedInk; font.pixelSize: 10; elide: Text.ElideRight }
            }
            MouseArea { anchors.fill: parent; onClicked: py.menuAction("window") }
        }
    }

    // Assistant deck. The same native surface grows down from the top edge.
    Item {
        id: assistantDeck
        anchors.fill: parent
        visible: root.expanded && !root.musicOpen && !root.notificationOpen
        opacity: visible ? 1 : 0
        scale: visible ? 1 : .985
        Behavior on opacity { enabled: root.motion; NumberAnimation { duration: 170 } }
        Behavior on scale { enabled: root.motion; NumberAnimation { duration: 210; easing.type: Easing.OutCubic } }

        Column {
            anchors.fill: parent; anchors.margins: 16; spacing: 10

            Row {
                width: parent.width; height: 44; spacing: 10
                Rectangle {
                    width: 40; height: 40; radius: 14; anchors.verticalCenter: parent.verticalCenter
                    gradient: Gradient { GradientStop { position: 0; color: "#304264" } GradientStop { position: 1; color: "#121B2B" } }
                    border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, .48)
                    Text { anchors.centerIn: parent; text: "N"; color: root.ink; font.pixelSize: 22; font.weight: Font.DemiBold }
                }
                Column {
                    width: parent.width - 128; anchors.verticalCenter: parent.verticalCenter; spacing: 3
                    Text { width: parent.width; text: py ? py.greeting : "NEO"; color: root.ink; font.family: "Segoe UI"; font.pixelSize: 14; font.weight: Font.DemiBold; elide: Text.ElideRight }
                    Text { width: parent.width; text: py ? py.statusText : "READY"; color: root.accent; font.family: "Segoe UI"; font.pixelSize: 9; elide: Text.ElideRight }
                }
                RoundButton { width: 32; height: 32; anchors.verticalCenter: parent.verticalCenter; label: py && py.muted ? "OFF" : "MIC"; tint: py && py.muted ? "#EB7485" : root.accent; onActivated: py.toggleMic() }
                RoundButton { width: 32; height: 32; anchors.verticalCenter: parent.verticalCenter; label: "⌄"; tint: root.mutedInk; onActivated: py.collapse() }
            }

            Rectangle {
                width: parent.width; height: 34; radius: 12; color: "#0B0F17"
                border.color: "#242B38"
                Row {
                    anchors.fill: parent; anchors.leftMargin: 11; anchors.rightMargin: 10; spacing: 7
                    Text { text: "AI MODEL"; color: root.mutedInk; font.pixelSize: 9; font.letterSpacing: 1; anchors.verticalCenter: parent.verticalCenter }
                    Text { width: parent.width - 110; text: py ? py.modelText : "Choose a model"; color: "#D8E1EF"; font.pixelSize: 9; elide: Text.ElideMiddle; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: "CHANGE"; color: root.accent; font.pixelSize: 9; anchors.verticalCenter: parent.verticalCenter }
                }
                MouseArea { anchors.fill: parent; onClicked: py.cycleModel() }
            }

            ListView {
                id: chatList
                width: parent.width
                height: Math.max(90, parent.height - actions.height - 168)
                clip: true; spacing: 7
                model: py ? py.chatMessages : []
                onCountChanged: if (count > 0) positionViewAtEnd()
                delegate: Item {
                    width: chatList.width; height: Math.max(32, bubble.implicitHeight + 20)
                    Rectangle {
                        anchors.fill: parent; radius: 13
                        color: modelData.role === "you" ? "#172438"
                             : modelData.role === "error" ? "#2B1720" : "#151A23"
                        border.width: 1
                        border.color: modelData.role === "you" ? "#304766"
                                    : modelData.role === "error" ? "#58313B" : "#252D3A"
                    }
                    Text {
                        id: bubble; anchors.fill: parent; anchors.margins: 10
                        text: modelData.text; color: modelData.role === "error" ? "#FFB7C2" : root.ink
                        font.family: "Segoe UI"; font.pixelSize: 11; wrapMode: Text.Wrap
                    }
                }
                Text {
                    anchors.centerIn: parent; width: parent.width - 34
                    visible: chatList.count === 0
                    text: "Ask NEO anything, or use a quick action below."
                    color: root.mutedInk; font.family: "Segoe UI"; font.pixelSize: 12
                    horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                }
            }

            Row {
                width: parent.width; height: 42; spacing: 7
                Rectangle {
                    width: parent.width - 79; height: 42; radius: 14
                    color: "#0B0F17"; border.width: 1
                    border.color: field.activeFocus ? root.accent : "#28303D"
                    Text { visible: field.text === "" && !field.activeFocus; text: "Message NEO…"; color: root.mutedInk; font.pixelSize: 11; anchors.fill: parent; anchors.leftMargin: 12; verticalAlignment: Text.AlignVCenter }
                    TextInput {
                        id: field; anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 8
                        color: root.ink; font.family: "Segoe UI"; font.pixelSize: 11
                        selectByMouse: true; cursorVisible: activeFocus; clip: true
                        verticalAlignment: TextInput.AlignVCenter
                        Keys.onReturnPressed: root.submitChat()
                        Keys.onEnterPressed: root.submitChat()
                        Keys.onEscapePressed: py.collapse()
                    }
                }
                RoundButton { width: 36; height: 42; label: py && py.muted ? "×" : "⌕"; tint: py && py.muted ? "#EB7485" : root.accent; onActivated: py.toggleMic() }
                RoundButton { width: 36; height: 42; label: "↑"; tint: "#071018"; filled: true; onActivated: root.submitChat() }
            }

            Flow {
                id: actions; width: parent.width; spacing: 6
                ActionChip { label: "GESTURES"; icon: "✦"; command: "gestures"; onActivated: py.menuAction(command) }
                ActionChip { label: "AGENTS"; icon: "◈"; command: "agents"; onActivated: py.menuAction(command) }
                ActionChip { label: "SYSTEM"; icon: "◉"; command: "system"; onActivated: py.menuAction(command) }
                ActionChip { label: "FLIGHTS"; icon: "⌁"; command: "flights"; onActivated: py.menuAction(command) }
                ActionChip { label: "3D EXPLAIN"; icon: "◇"; command: "3d"; onActivated: py.menuAction(command) }
                ActionChip { label: "TOOLS"; icon: "▦"; command: "tools"; onActivated: py.menuAction(command) }
                ActionChip { label: "OPEN NEO"; icon: "↗"; command: "window"; onActivated: py.menuAction(command) }
                ActionChip { label: py && py.pinned ? "PINNED" : "PIN"; icon: "⌖"; command: "pin"; onActivated: py.togglePin() }
                ActionChip { label: "MORE"; icon: "•••"; command: "window"; onActivated: py.menuAction(command) }
            }
        }
    }

    // Real VYNEX track card, kept contextual and hidden without a confirmed track.
    Item {
        id: musicDeck
        anchors.fill: parent
        visible: root.musicOpen && root.musicReady
        opacity: visible ? 1 : 0
        scale: visible ? 1 : .985
        Behavior on opacity { enabled: root.motion; NumberAnimation { duration: 180 } }
        Behavior on scale { enabled: root.motion; NumberAnimation { duration: 210; easing.type: Easing.OutCubic } }

        Column {
            anchors.fill: parent; anchors.margins: 20; spacing: 12
            Row {
                width: parent.width; height: 34
                Text { text: "NOW PLAYING"; color: root.accent; font.pixelSize: 10; font.letterSpacing: 1.5; anchors.verticalCenter: parent.verticalCenter }
                Item { width: parent.width - 175; height: 1 }
                RoundButton { width: 32; height: 32; label: "↗"; tint: root.mutedInk; onActivated: py.openVynex() }
                RoundButton { width: 32; height: 32; label: "⌄"; tint: root.mutedInk; onActivated: py.collapse() }
            }

            Row {
                width: parent.width; height: 152; spacing: 16
                Rectangle {
                    width: 144; height: 144; radius: 20; color: "#151B26"
                    border.color: "#313B4D"
                    clip: true
                    Image { anchors.fill: parent; source: py ? py.musicArtwork : ""; fillMode: Image.PreserveAspectCrop; asynchronous: true; cache: true }
                    Text { anchors.centerIn: parent; visible: !py || !py.musicArtwork; text: "♫"; color: root.accent; font.pixelSize: 48 }
                }
                Column {
                    width: parent.width - 160; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                    Text { width: parent.width; text: py ? py.musicTitle : ""; color: root.ink; font.pixelSize: 17; font.weight: Font.DemiBold; elide: Text.ElideRight }
                    Text { width: parent.width; text: py ? py.musicArtist : ""; color: root.mutedInk; font.pixelSize: 12; elide: Text.ElideRight }
                    Text { width: parent.width; visible: !!(py && py.musicPlaylist); text: py && py.musicPlaylist ? "Playlist · " + py.musicPlaylist : ""; color: root.mutedInk; font.pixelSize: 10; elide: Text.ElideRight }
                    Text { text: py && py.musicPlaying ? "PLAYING" : "PAUSED"; color: root.accent; font.pixelSize: 9; font.letterSpacing: 1.4 }
                }
            }

            Item {
                width: parent.width; height: 34
                Rectangle { x: 0; y: 10; width: parent.width; height: 4; radius: 2; color: "#28313F" }
                Rectangle { x: 0; y: 10; width: parent.width * (py && py.musicDuration > 0 ? Math.min(1, py.musicPosition / py.musicDuration) : 0); height: 4; radius: 2; color: root.accent }
                MouseArea { anchors.fill: parent; function seekAt(mouse) { py.musicSeek(Math.max(0, mouse.x / width) * py.musicDuration) } onClicked: seekAt(mouse); onPositionChanged: if (pressed) seekAt(mouse) }
                Text { anchors.left: parent.left; anchors.bottom: parent.bottom; text: py ? root.fmtTime(py.musicPosition) : "0:00"; color: root.mutedInk; font.pixelSize: 9 }
                Text { anchors.right: parent.right; anchors.bottom: parent.bottom; text: py ? root.fmtTime(py.musicDuration) : "0:00"; color: root.mutedInk; font.pixelSize: 9 }
            }

            Row {
                anchors.horizontalCenter: parent.horizontalCenter; spacing: 20; height: 48
                RoundButton { width: 42; height: 42; anchors.verticalCenter: parent.verticalCenter; label: "|◀"; tint: root.ink; onActivated: py.musicControl("previous") }
                RoundButton { width: 52; height: 52; anchors.verticalCenter: parent.verticalCenter; label: py && py.musicPlaying ? "Ⅱ" : "▶"; tint: "#09121A"; filled: true; onActivated: py.musicControl("toggle") }
                RoundButton { width: 42; height: 42; anchors.verticalCenter: parent.verticalCenter; label: "▶|"; tint: root.ink; onActivated: py.musicControl("next") }
            }

            Row {
                width: parent.width; height: 28; spacing: 10
                Text { text: "VOL"; color: root.mutedInk; font.pixelSize: 9; anchors.verticalCenter: parent.verticalCenter }
                Item {
                    width: parent.width - 64; height: 24; anchors.verticalCenter: parent.verticalCenter
                    Rectangle { anchors.left: parent.left; anchors.right: parent.right; y: 10; height: 4; radius: 2; color: "#28313F" }
                    Rectangle { anchors.left: parent.left; y: 10; width: parent.width * (py ? py.musicVolume : 0); height: 4; radius: 2; color: root.accent }
                    MouseArea { anchors.fill: parent; function setFrom(mouse) { py.musicSetVolume(Math.max(0, Math.min(1, mouse.x / width))) } onClicked: setFrom(mouse); onPositionChanged: if (pressed) setFrom(mouse) }
                }
                Text { text: py ? Math.round(py.musicVolume * 100) + "%" : ""; color: root.mutedInk; font.pixelSize: 9; anchors.verticalCenter: parent.verticalCenter }
            }
            Item { width: parent.width; height: 1 }
        }
    }

    component RoundButton: Rectangle {
        id: button
        property string label: ""
        property color tint: "#DCE7F4"
        property bool filled: false
        signal activated()
        radius: Math.min(width, height) / 2
        color: filled ? root.accent : (mouse.pressed ? "#283244" : "#151B25")
        border.width: filled ? 0 : 1
        border.color: "#303A49"
        Text { anchors.centerIn: parent; text: button.label; color: button.filled ? "#071018" : button.tint; font.family: "Segoe UI"; font.pixelSize: button.label.length > 2 ? 8 : 14; font.weight: Font.DemiBold }
        MouseArea { id: mouse; anchors.fill: parent; onClicked: button.activated() }
        scale: mouse.pressed && root.motion ? .92 : 1
        Behavior on scale { enabled: root.motion; SpringAnimation { spring: 6; damping: .5 } }
    }

    component ActionChip: Rectangle {
        id: chip
        property string label: ""
        property string icon: ""
        property string command: ""
        signal activated()
        width: chipLabel.implicitWidth + 32; height: 28; radius: 12
        color: chipMouse.containsMouse ? "#202B3C" : "#121823"
        border.width: 1; border.color: chipMouse.containsMouse ? "#405674" : "#2A3342"
        Row {
            anchors.centerIn: parent; spacing: 6
            Text { text: chip.icon; color: root.accent; font.pixelSize: 10; anchors.verticalCenter: parent.verticalCenter }
            Text { id: chipLabel; text: chip.label; color: root.ink; font.pixelSize: 9; font.letterSpacing: .6; anchors.verticalCenter: parent.verticalCenter }
        }
        MouseArea { id: chipMouse; anchors.fill: parent; hoverEnabled: true; onClicked: chip.activated() }
        scale: chipMouse.pressed && root.motion ? .96 : 1
        Behavior on scale { enabled: root.motion; NumberAnimation { duration: 100 } }
    }

    component MiniWave: Canvas {
        id: wave
        property real sourceLevel: 0
        property bool sourceMuted: false
        property bool live: false
        property color accent: "#52D8F5"
        property var levels: [0.32, 0.52, 0.76, 0.43, 0.88, 0.56, 0.36, 0.64, 0.4]
        antialiasing: true
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            const gap = 3, bar = Math.max(2, (width - gap * (levels.length - 1)) / levels.length)
            for (let i = 0; i < levels.length; i++) {
                const h = Math.max(3, levels[i] * height * .9)
                ctx.fillStyle = accent
                ctx.globalAlpha = sourceMuted ? .22 : (live ? .48 + levels[i] * .48 : .58)
                const x = i * (bar + gap), y = (height - h) / 2
                ctx.fillRect(x, y, bar, h)
            }
            ctx.globalAlpha = 1
        }
        Timer {
            interval: 70; repeat: true
            running: wave.visible && root.motion && wave.live && !wave.sourceMuted
            onTriggered: {
                wave.levels.push(Math.max(.12, Math.min(1, wave.sourceLevel)))
                while (wave.levels.length > 9) wave.levels.shift()
                wave.requestPaint()
            }
        }
        onSourceLevelChanged: if (live) requestPaint()
        onSourceMutedChanged: requestPaint()
        onAccentChanged: requestPaint()
    }

    Connections {
        target: root.assistantBridge
        function onChatChanged() { Qt.callLater(function() { chatList.positionViewAtEnd() }) }
        function onExpandedChanged() {
            if (root.assistantBridge.expanded && !root.assistantBridge.notifActive)
                field.forceActiveFocus()
        }
    }
}
