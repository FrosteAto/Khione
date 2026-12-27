#!/bin/bash
# Khione 3.4.0 and 3.4.1 don't look for updates. This brings them up to the newest version, which
# does. It's only needed once:
#
#   sudo bash -c "$(curl -fsSL https://github.com/FrosteAto/Khione/releases/latest/download/get-khione-updates.sh)"
#
# It fetches the update, checks that it's signed by Khione, says which Khione it found here and asks
# before it changes anything.
set -euo pipefail

SITE="${KHIONE_SITE:-https://github.com/FrosteAto/Khione/releases}"
KEY='@KEY@'

stop() {
  echo "$*" >&2
  exit 1
}

fetch() {
  curl -fL --retry 3 --progress-bar -o "$2" "$1" || stop "Couldn't fetch $1. Is there internet? Nothing was changed."
}

signed() {
  openssl pkeyutl -verify -rawin -pubin -inkey <(echo "$KEY") -in "$1" -sigfile "$1.sig" &>/dev/null
}

value() {
  python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$folder/khione-update.json" "$1"
}

# Everything is in here and called on the last line, so half a download of this script does nothing.
main() {
  umask 022
  [[ $EUID == 0 ]] || stop "This changes the system. Paste all of the line, with sudo in front."
  [[ -d /usr/local/share/khione || -d /etc/khione ]] || stop "This doesn't look like Khione."
  # Only root can write here, so what was checked is what runs.
  install -d -m755 /var/lib/khione
  folder="$(mktemp -d /var/lib/khione/get.XXXXXX)"
  trap 'rm -rf -- "$folder"' EXIT
  chmod 755 "$folder"

  echo "Looking for the newest Khione..."
  fetch "$SITE/latest/download/khione-update.json" "$folder/khione-update.json"
  fetch "$SITE/latest/download/khione-update.json.sig" "$folder/khione-update.json.sig"
  signed "$folder/khione-update.json" || stop "This update isn't signed by Khione, so it wasn't used. Nothing was changed."
  local version file sum
  version="$(value version)" file="$(value file)" sum="$(value sha256)"
  echo "Fetching Khione $version..."
  fetch "$SITE/download/v$version/$file" "$folder/$file"
  sha256sum --quiet -c - <<<"$sum  $folder/$file" || stop "The download isn't the one Khione signed. Nothing was changed."
  mkdir "$folder/khione"
  tar -xJf "$folder/$file" -C "$folder/khione" --no-same-owner --no-same-permissions
  rm "$folder/$file"

  python3 -I "$folder/khione/payload/common/updates/khione-update" adopt "$@"
}

main "$@"
