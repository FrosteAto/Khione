#!/bin/bash
# The text installer: archinstall, with what Khione needs filled in. An edition after it skips the question.
set -euo pipefail

SNAPSHOT_SRC="/root/installer-src"
SNAPSHOT_RUN="/run/khione-installer"
EDITIONS=(desktop server node ulw)

edition="${1:-}"
if [[ -z "$edition" ]]; then
	echo
	echo "Which Khione Flavour do you want?"
	echo
	echo "  1  Desktop   gaming, development, art and music"
	echo "  2  Server    photos, films and files for your home"
	echo "  3  Node      a screen for the Server's dashboard"
	echo "  4  ULW       for old and slow computers"
	echo
	until [[ "$edition" =~ ^[1-4]$ ]]; do
		read -rp "Type a number, then Enter: " edition
	done
	edition="${EDITIONS[edition - 1]}"
fi

if [[ "$(nmcli networking connectivity check)" != full ]]; then
	echo "Khione is downloaded while it installs, so this computer needs internet first."
	nmtui-connect || true
fi

echo
echo "Starting Khione installer with recommended defaults."
echo "You can change disk layout, users, locale, etc. in the UI."
echo

echo "Staging local installer snapshot..."
rm -rf "$SNAPSHOT_RUN"
cp -a "$SNAPSHOT_SRC" "$SNAPSHOT_RUN"

khione-install answers "$edition" >/run/khione-answers.json
archinstall --config /run/khione-answers.json
