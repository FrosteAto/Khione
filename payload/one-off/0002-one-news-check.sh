#!/bin/bash
# informant brings its own check for Arch's news, which stops an update. Khione's only asked the same
# again, and stopped nothing. One that somebody changed stays.
# editions: desktop server node ulw
# when: before
set -euo pipefail
hook=/etc/pacman.d/hooks/informant.hook
if [[ -f "$hook" && "$(sha256sum <"$hook")" == 6c7a6515ae599311* ]]; then
  rm "$hook"
fi
