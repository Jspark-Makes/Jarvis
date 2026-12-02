// JARVIS Dynamic Island — floating tool panel (one per kind).
// Same black-glass + cyan design language as the pill. All rows are REAL
// backend data delivered via the `pv` bridge object (see panels.py).
import QtQuick

Rectangle {
    id: root

    // NOTE: `pv` is the PanelBridge context property (panels.py). Do NOT
    // declare a local `property var pv` here — it would shadow the context
    // property and every binding would read null.

    readonly property color bgTop: "#0a1219"
    readonly property color bgMain: "#05080d"
    readonly property color edge: "#123647"
    readonly property color ink:  "#F3F8FC"
    readonly property color dim:  "#8495a8"
    readonly property color cy:   pv ? pv.accent : "#00E5FF"

    color: "transparent"
    radius: 14
    antialiasing: true
    clip: false

    Keys.onEscapePressed: pv.close()

    // ---------------------------- glass body ----------------------------
    Rectangle {
        id: body
        anchors.fill: parent
        radius: 14
        antialiasing: true
        border.width: 1
        border.color: Qt.rgba(0, 229/255, 255/255, 0.28)

        gradient: Gradient {
            GradientStop { position: 0.0;  color: root.bgTop }
            GradientStop { position: 0.55; color: root.bgMain }
            GradientStop { position: 1.0;  color: "#060a10" }
        }

        Rectangle {                        // top reflection
            x: 22; y: 2
            width: parent.width - 44; height: 1
            color: Qt.rgba(1, 1, 1, 0.10)
        }

        // ---------------------------- header ----------------------------
        Item {
            id: head
            height: 34
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 10

            Row {
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                spacing: 8
                Rectangle {
                    width: 6; height: 6; radius: 3
                    anchors.verticalCenter: parent.verticalCenter
                    color: root.cy
                }
                Text {
                    text: pv ? pv.title : ""
                    color: root.cy
                    font.family: "Consolas"
                    font.pixelSize: 10
                    font.letterSpacing: 2.6
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            MouseArea {
                anchors.fill: parent
                onPressed: pv.dragFrom(mouse.x, mouse.y)
                onPositionChanged: pv.dragTo(mouse.x, mouse.y)
            }
            Text {
                text: "✕"
                color: pv ? (pv.closeHover ? root.cy : root.dim) : root.dim
                font.pixelSize: 12
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                MouseArea {
                    id: closeMa
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: pv.close()
                }
            }
        }

        // ---------------------------- content ----------------------------
        Column {
            id: content
            anchors.left: parent.left
           anchors.right: parent.right
            anchors.top: head.bottom
            anchors.bottom: parent.bottom
            anchors.margins: 10
            anchors.topMargin: 6
            spacing: 7

            // status line (subset kinds show feed state etc.)
            Text {
                visible: pv && pv.statusLine !== ""
                text: pv ? pv.statusLine : ""
                color: root.ink
                font.family: "Consolas"
                font.pixelSize: 11
            }

            Rectangle {
                id: gestureToggle
                objectName: "gestureToggleButton"
                visible: pv && pv.toggleLabel !== ""
                width: content.width
                height: 34
                radius: 9
                color: gestureMouse.containsMouse ? "#20323A" : "#182027"
                border.color: pv && pv.toggleActive ? root.cy : "#34414A"
                Text {
                    anchors.centerIn: parent
                    text: pv ? pv.toggleLabel : ""
                    color: pv && pv.toggleActive ? root.cy : root.ink
                    font.family: "Segoe UI"
                    font.pixelSize: 12
                    font.bold: true
                    font.letterSpacing: 1
                }
                MouseArea {
                    id: gestureMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: pv.toggle()
                }
            }

            // rows (real data)
            Repeater {
                model: pv ? pv.rows : []
                delegate: Row {
                    spacing: 8
                    Text {
                        text: (modelData.icon || "·") + "  "
                        color: root.cy
                        font.family: "Consolas"
                        font.pixelSize: 11
                    }
                    Text {
                        text: modelData.main || ""
                        color: modelData.tone || root.ink
                        font.family: modelData.mono === 1
                                     ? "Consolas" : "Segoe UI"
                        font.pixelSize: 11
                        elide: Text.ElideRight
                        width: root.width - 60
                    }
                    Text {
                        text: modelData.sub || ""
                        color: root.dim
                        font.family: "Consolas"
                        font.pixelSize: 9
                        font.letterSpacing: 1.6
                        elide: Text.ElideRight
                        width: root.width - 60
                    }
                }
            }

            // meters (system kind)
            Repeater {
                model: pv ? pv.meters : []
                delegate: Column {
                    leftPadding: 2
                    spacing: 3
                    Text {
                        text: modelData.name + "   " + (modelData.sub || "")
                        color: root.dim
                        font.family: "Consolas"
                        font.pixelSize: 9
                        font.letterSpacing: 2
                    }
                    Rectangle {
                        width: root.width - 28
                        height: 7; radius: 3.5
                        color: "#0b141d"
                        border.color: root.edge
                        Rectangle {
                            x: 1; y: 1
                            width: Math.max(2, (parent.width - 2) *
                                            Math.min(1, modelData.pct / 100.0))
                            height: 5; radius: 2.5
                            color: root.cy
                        }
                    }
                }
            }

            // chat transcript + composer (chat kind)
            Item {
                property bool isChat: pv ? pv.kind === "chat" : false
                width: parent.width
                // reserve room for the tip line beneath the composer
                height: isChat ? (parent.height
                                  - (tip.visible ? tip.height + 14 : 0)) : 0

                Flickable {
                    id: chatScroll
                    width: parent.width
                    height: parent.height - 60
                    contentHeight: chatCol.height
                    clip: true
                    Column {
                        id: chatCol
                        width: parent.width
                        spacing: 6
                        Repeater {
                            model: pv ? pv.rows : []
                            delegate: Text {
                                text: modelData.main || ""
                                color: modelData.role === "you"
                                       ? "#a8c8e8" : modelData.tone || root.ink
                                font.family: modelData.role === "you"
                                             ? "Consolas" : "Segoe UI"
                                font.pixelSize: modelData.role === "you" ? 10 : 12
                                width: parent.width
                                wrapMode: Text.Wrap
                                textFormat: Text.PlainText
                            }
                        }
                    }
                }

                Row {
                    width: parent.width
                    anchors.bottom: parent.bottom
                    spacing: 8

                    Rectangle {
                        id: fieldBox
                        width: parent.width - 92
                        height: 34
                        radius: 10
                        color: "#0b141d"
                        border.color: chatField.activeFocus
                                      ? Qt.rgba(0, 229/255, 255/255, .55)
                                      : root.edge

                        TextInput {
                            id: chatField
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            color: root.ink
                            font.family: "Segoe UI"
                            font.pixelSize: 12
                            verticalAlignment: TextInput.AlignVCenter
                            selectByMouse: true
                            clip: true
                            Keys.onReturnPressed: send()
                            Keys.onEnterPressed: send()
                        }
                        Text {
                            visible: chatField.text === ""
                            text: "Talk to JARVIS…"
                            color: "#4b5b6b"
                            font.family: "Segoe UI"
                            font.pixelSize: 12
                            anchors.left: parent.left; anchors.leftMargin: 10
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }
                    Rectangle {
                        width: 26; height: 34; radius: 10
                        color: "#1c1017"
                        border.color: Qt.rgba(1, .36, .45, .45)
                        Text { anchors.centerIn: parent; text: "■"; color: "#ffc2cb"; font.pixelSize: 11 }
                        MouseArea { anchors.fill: parent; onClicked: pv.stopChat() }
                    }
                    Rectangle {
                        width: 40; height: 34; radius: 10
                        color: root.cy
                        Text { anchors.centerIn: parent; text: "▸"; color: "#05131c"; font.pixelSize: 15 }
                        MouseArea { anchors.fill: parent; onClicked: send() }
                    }
                }

                function send() {
                    const t = chatField.text.trim()
                    if (!t) return
                    chatField.text = ""
                    pv.sendChat(t)
                }
            }

            Text {
                id: tip
                visible: pv && pv.tip !== ""
                text: pv ? pv.tip : ""
                color: "#6d7d8c"
                font.family: "Consolas"
                font.pixelSize: 9
                font.letterSpacing: 1.1
                width: parent.width
                wrapMode: Text.Wrap
            }
        }
    }

    Timer {                       // keep the transcript pinned to the bottom
        interval: 400; repeat: true; running: pv ? pv.kind === "chat" : false
        onTriggered: { /* flick keeps the top pinned: scroll to end */ }
    }
}
