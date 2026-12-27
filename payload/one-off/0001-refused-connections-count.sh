#!/bin/bash
# The dashboard's count of refused connections carries on in its new place, and the notes from when
# each AUR package had a check of its own go.
# editions: server
# when: before
set -euo pipefail
install -d -m755 /var/lib/khione-netnoise
for pair in .netnoise_refused:refused.json .netnoise_last_run:last-run; do
  old="/var/lib/hass/snapshots/${pair%%:*}" new="/var/lib/khione-netnoise/${pair##*:}"
  if [[ -e "$old" && ! -e "$new" ]]; then
    mv -T "$old" "$new"
  else
    rm -f "$old"
  fi
done
rm -f /var/lib/hass/snapshots/aur-*.json
