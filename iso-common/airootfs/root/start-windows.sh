#!/bin/bash
# Starts the installer's windows on this screen, or the text installer if it can't show any.
set -euo pipefail

STARTED=/run/khione-install/windows

if [[ "${1:-}" != --session ]]; then
	rm -f "$STARTED"
	startx /root/start-windows.sh --session -- vt1 -keeptty -nolisten tcp -s 0 -dpms &>/run/khione-windows.log || true
	[[ ! -e "$STARTED" ]] || exit 0
	echo "This screen can't show the installer's windows, so here's the text installer."
	exec /root/start-install.sh
fi

mkdir -p "${STARTED%/*}"
touch "$STARTED"
xsetroot -solid '#11111b' -cursor_name left_ptr
openbox --config-file /etc/xdg/openbox/khione.xml &
# Everything twice as big on a 4K screen, and a bit bigger on the ones in between.
height="$(xrandr | sed -nE 's/.* current [0-9]+ x ([0-9]+),.*/\1/p')"
if ((height >= 2000)); then export QT_SCALE_FACTOR=2; elif ((height >= 1400)); then export QT_SCALE_FACTOR=1.25; fi
# It draws by itself, so it doesn't need a graphics driver that works.
export QT_QUICK_BACKEND=software QT_QUICK_CONTROLS_STYLE=Basic
# The language and keyboard it suggests first.
export LANG=en_GB.UTF-8
exec khione-start
