#!/bin/bash
# Khione Mocha for Sonarr, Radarr, Lidarr, Prowlarr, Bazarr and qBittorrent. Runs inside each app's
# container: linuxserver.io images run what's in /custom-cont-init.d at every start, just
# before the app. It copies the stylesheet next to the app's own and links it from the app's
# pages, so an update or a new container gets the theme without anything else to do.
#
# Colours are only colours: whatever goes wrong here, the app still starts. $1 is the folder
# the apps live in, for the tests.

app_root="${1:-/app}"
theme="$(dirname "$(dirname "$(readlink -f "$0")")")"
[ -d /khione-theme ] && theme=/khione-theme

# link PAGE HREF: put the stylesheet last in the page's head, once.
link() {
  [ -f "$1" ] || return 0
  sed -i -e 's|<link id="khione-theme"[^>]*>||g' \
    -e "s|</head>|<link id=\"khione-theme\" rel=\"stylesheet\" type=\"text/css\" href=\"$2\"></head>|" "$1" &&
    echo "Khione Mocha: linked from $1"
}

for app in sonarr radarr lidarr prowlarr; do
  ui="$app_root/$app/bin/UI"
  [ -d "$ui/Content" ] || continue
  cp "$theme/servarr.css" "$ui/Content/khione.css" || continue
  chmod 644 "$ui/Content/khione.css"
  # The app adds its own version mark to the address, so browsers fetch a changed file.
  link "$ui/index.html" /Content/khione.css
  link "$ui/login.html" /Content/khione.css
done

ui="$app_root/bazarr/bin/frontend/build"
if [ -d "$ui/assets" ] && cp "$theme/bazarr.css" "$ui/assets/khione.css"; then
  chmod 644 "$ui/assets/khione.css"
  link "$ui/index.html" "./assets/khione.css?v=$(md5sum <"$theme/bazarr.css" | cut -c1-8)"
fi

# qBittorrent's pages are inside its program, so it gets a themed copy of them.
if [ -x "$app_root/qbittorrent-nox" ]; then
  python3 "$theme/qbittorrent.py" "$app_root/qbittorrent-nox"
fi

exit 0
