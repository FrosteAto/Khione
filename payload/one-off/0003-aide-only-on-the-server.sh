#!/bin/bash
# AIDE goes from the editions that have no dashboard to show what it finds. Every update looked like
# somebody had changed the system, so its check failed each day, and nobody was told.
# editions: desktop node ulw
# when: before
set -euo pipefail
if pacman -Qq aide &>/dev/null; then
  systemctl stop aidecheck.timer || true
  systemctl disable aidecheck.timer || true
  if ! pacman -Rs --noconfirm aide; then
    echo "WARNING: AIDE couldn't be removed. It does nothing any more, so that can wait: sudo pacman -Rs aide"
    exit 0
  fi
fi
rm -rf /var/lib/aide /etc/aide.conf /etc/aide.conf.pacsave
