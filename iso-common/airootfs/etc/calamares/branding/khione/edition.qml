// Which Khione, and what this computer is called. The answer is one sentence, because it's also
// what the Summary page says; Khione's own steps read the edition and the name back from it.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: page
    width: parent ? parent.width : 860
    height: parent ? parent.height : 640
    color: "#1e1e2e"

    readonly property string pictures: "file:///root/installer-src/payload/editions/"
    readonly property var editions: [
        { id: "Desktop", name: "Khione-PC", about: "Gaming, development, art and music", picture: "desktop/desktop-wallpaper.png" },
        { id: "Server", name: "Khione-SVR", about: "Photos, films and files for your home", picture: "server/server-wallpaper.png" },
        { id: "Node", name: "Khione-NODE", about: "A screen for the Server's dashboard", picture: "node/node-wallpaper.png" },
        { id: "ULW", name: "Khione-ULW", about: "For old and slow computers", picture: "ulw/rootfs/usr/share/backgrounds/rei/rei-wallpaper.jpg" }
    ]
    property int picked: 0

    function pick(number) {
        const mine = computer.text !== editions[picked].name
        picked = number
        if (!mine || !computer.acceptableInput)
            computer.text = editions[number].name
        tell()
    }

    // A name that can't be one isn't passed on: the edition's own is used until it can.
    function tell() {
        const edition = editions[picked]
        config.packageChoice = "Khione " + edition.id + ", named " + (computer.acceptableInput ? computer.text : edition.name)
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 14

        Label {
            text: "Which Khione edition do you want?"
            color: "#cdd6f4"
            font { family: "JetBrains Mono"; pixelSize: 21; bold: true }
        }

        GridLayout {
            columns: 2
            rowSpacing: 14
            columnSpacing: 14
            Layout.fillWidth: true
            Layout.fillHeight: true

            Repeater {
                model: page.editions

                AbstractButton {
                    id: card
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.preferredWidth: 1
                    checkable: true
                    checked: page.picked === index
                    text: modelData.id
                    Accessible.role: Accessible.RadioButton
                    Accessible.name: modelData.id
                    Accessible.description: modelData.about
                    onClicked: page.pick(index)
                    Keys.onReturnPressed: page.pick(index)

                    background: Item {
                        clip: true
                        Image {
                            anchors.fill: parent
                            source: page.pictures + card.modelData.picture
                            sourceSize.width: 900
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true
                            opacity: card.checked || card.hovered ? 1 : 0.75
                        }
                    }
                    contentItem: Item {
                        Rectangle {
                            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                            height: words.height + 18
                            color: "#e611111b"
                            Column {
                                id: words
                                anchors { left: parent.left; right: parent.right; margins: 14; verticalCenter: parent.verticalCenter }
                                spacing: 3
                                Label { text: card.modelData.id; color: "#cdd6f4"; font { family: "JetBrains Mono"; pixelSize: 17; bold: true } }
                                Label {
                                    text: card.modelData.about; color: "#a6adc8"; width: parent.width; elide: Text.ElideRight
                                    font { family: "JetBrains Mono"; pixelSize: 13 }
                                }
                            }
                        }
                        Rectangle {
                            anchors.fill: parent
                            color: "transparent"
                            border.color: card.checked ? "#cba6f7" : card.activeFocus ? "#b4befe" : "#45475a"
                            border.width: card.checked ? 4 : card.activeFocus ? 3 : 1
                        }
                    }
                }
            }
        }

        RowLayout {
            spacing: 12
            Label {
                text: "Name of this computer"
                color: "#cdd6f4"
                font { family: "JetBrains Mono"; pixelSize: 14 }
            }
            TextField {
                id: computer
                Accessible.name: "Name of this computer"
                text: page.editions[0].name
                color: "#cdd6f4"
                font { family: "JetBrains Mono"; pixelSize: 14 }
                Layout.preferredWidth: 260
                leftPadding: 10
                validator: RegularExpressionValidator { regularExpression: /^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$/ }
                onTextChanged: page.tell()
                background: Rectangle {
                    implicitHeight: 36
                    color: "#11111b"
                    radius: 8
                    border.color: !computer.acceptableInput ? "#f38ba8" : computer.activeFocus ? "#cba6f7" : "#45475a"
                }
            }
            Label {
                Layout.fillWidth: true
                text: computer.acceptableInput ? "How others on your network see it" : "Letters, numbers and dashes between them"
                color: computer.acceptableInput ? "#a6adc8" : "#f38ba8"
                elide: Text.ElideRight
                font { family: "JetBrains Mono"; pixelSize: 13 }
            }
        }
    }

    Component.onCompleted: tell()
}
