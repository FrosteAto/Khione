#!/bin/bash
# Khione's themes put a YAMIS of their own in the home folder, where it comes before the one that's
# downloaded now and would never get any newer. One that somebody changed or put there stays.
# editions: desktop server node
# when: after
set -euo pipefail
icons="$USER_HOME/.local/share/icons/YAMIS"
if [[ -d "$icons" && -f /usr/share/icons/YAMIS/index.theme ]]; then
  # shellcheck disable=SC2016
  sums="$(sudo -u "$ARCH_USER" bash -c 'cd "$1" && find . ! -type d -print0 | LC_ALL=C sort -z | xargs -0 sha256sum' _ "$icons" | sha256sum)"
  if [[ "$sums" == c25f638c28bfc564* ]]; then
    sudo -u "$ARCH_USER" rm -rf "$icons"
  else
    echo "WARNING: you have YAMIS icons of your own in $icons, which are used instead of the newest that Khione downloads. To use Khione's, delete that folder."
  fi
fi
