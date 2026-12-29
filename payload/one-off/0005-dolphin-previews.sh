#!/bin/bash
# Khione's themes gave Dolphin a list of what to show a picture of, from before it could for videos and
# PDFs. Without the list it's everything there is a program for. A list that somebody changed stays.
# editions: desktop
# when: before
set -euo pipefail
settings="$USER_HOME/.config/dolphinrc"
if [[ -f "$settings" ]]; then
  sudo -u "$ARCH_USER" sed -i '/^Plugins=appimagethumbnail,audiothumbnail,avif,comicbookthumbnail,cursorthumbnail,djvuthumbnail,ebookthumbnail,exrthumbnail,directorythumbnail,fontthumbnail,heif,imagethumbnail,jpegthumbnail,jxl,kraorathumbnail,windowsexethumbnail,windowsimagethumbnail,opendocumentthumbnail,librsvg,svgthumbnail,gdk-pixbuf-thumbnailer$/d' "$settings"
fi
