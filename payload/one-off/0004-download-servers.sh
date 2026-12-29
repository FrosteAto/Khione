#!/bin/bash
# Arch's own download servers come first, before the ones chosen at install: see
# configure_download_servers in common/lib/common.sh. Once, so taking them out again lasts.
# editions: desktop server node ulw
# when: before
set -euo pipefail
source "$(dirname "$(readlink -f "$0")")/../common/lib/common.sh"
configure_download_servers
