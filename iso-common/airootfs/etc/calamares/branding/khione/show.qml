// What there is to look at while it installs.
import QtQuick
import calamares.slideshow 1.0

Presentation {
    id: show

    Timer {
        interval: 15000
        running: show.activatedInCalamares
        repeat: true
        onTriggered: show.goToNextSlide()
    }

    Repeater {
        model: [
            ["desktop/desktop-wallpaper.png", "Khione Hub is where everything of Khione's is", "Backups, updates, sound, and what to do first."],
            ["node/node-wallpaper.png", "New versions come through Khione Updates", "It says what's new, and nothing changes until you say so."],
            ["server/server-wallpaper.png", "The Server keeps your photos, films and files at home", "Your phone, your TV and your other computers can all get at them."],
            ["ulw/rootfs/usr/share/backgrounds/rei/rei-wallpaper.jpg", "Something wrong?", "Report a Problem in the Hub collects what's needed to find out what."]
        ]
        Slide {
            required property var modelData
            anchors.fill: parent
            Image {
                anchors.fill: parent
                source: "file:///root/installer-src/payload/editions/" + modelData[0]
                sourceSize.width: 1200
                fillMode: Image.PreserveAspectCrop
                asynchronous: true
            }
            Rectangle {
                anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                height: words.height + 32
                color: "#e611111b"
                Column {
                    id: words
                    anchors { left: parent.left; right: parent.right; margins: 20; verticalCenter: parent.verticalCenter }
                    spacing: 6
                    Text { text: modelData[1]; color: "#cdd6f4"; width: parent.width; wrapMode: Text.WordWrap; font { family: "JetBrains Mono"; pixelSize: 20; bold: true } }
                    Text { text: modelData[2]; color: "#a6adc8"; width: parent.width; wrapMode: Text.WordWrap; font { family: "JetBrains Mono"; pixelSize: 14 } }
                }
            }
        }
    }
}
