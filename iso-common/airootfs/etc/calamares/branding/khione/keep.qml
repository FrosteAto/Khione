// The last page before a reinstall that keeps everybody's files. khione-start has asked which one.
import QtQuick
import QtQuick.Controls

Rectangle {
    width: parent ? parent.width : 860
    height: parent ? parent.height : 640
    color: "#1e1e2e"

    Column {
        anchors { fill: parent; margins: 24 }
        spacing: 18

        Label {
            text: "A new Khione, with your files"
            color: "#cdd6f4"
            font { family: "JetBrains Mono"; pixelSize: 21; bold: true }
        }
        Repeater {
            model: [
                ["Stays", "Everything in the home folders, who can sign in and with which password, Wi-Fi, language and keyboard. On a Server also its photos, Home Assistant, Jellyfin and downloads."],
                ["New", "Khione itself and every app that comes with it. Its look and settings go back to how they come."],
                ["Gone", "Apps you installed yourself. What they kept in your home folder is still there when you install them again."],
                ["Just in case", "Your old settings and a list of those apps go in ~/.local/share/khione, and what else the old system had in /var/lib/khione. Delete them once you're sure you miss nothing."]
            ]
            Column {
                required property var modelData
                width: parent.width
                spacing: 4
                Label { text: modelData[0]; color: "#cba6f7"; font { family: "JetBrains Mono"; pixelSize: 16; bold: true } }
                Label { text: modelData[1]; color: "#cdd6f4"; width: parent.width; wrapMode: Text.WordWrap; font { family: "JetBrains Mono"; pixelSize: 14 } }
            }
        }
        Label {
            text: "Until the very end the old Khione stays as it is. If something goes wrong before that, it still starts."
            color: "#a6adc8"
            width: parent.width
            wrapMode: Text.WordWrap
            font { family: "JetBrains Mono"; pixelSize: 14 }
        }
    }
}
