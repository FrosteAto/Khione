# shellcheck shell=bash
# Sourced by the Security dashboard's action-bridge scripts (khione-action-*),
# not run directly.
set -uo pipefail

# Deletes $1 and returns success only if it existed and was touched within
# the last 2 minutes. A stale trigger (e.g. one written while the matching
# .path unit was disabled) must never fire the action once the unit is
# finally enabled.
consume_trigger() {
  local trigger="$1"
  if [[ ! -f "$trigger" ]] || [[ -z "$(find "$trigger" -mmin -2 2>/dev/null)" ]]; then
    rm -f "$trigger"
    return 1
  fi
  rm -f "$trigger"
}

# Puts Arch's own updates in and says how it went; fails if they didn't go in.
# It starts khione-auto-update.service rather than running `pacman -Syu`
# itself, so informant's news gate still applies, the same as for the daily
# timer. --wait blocks until it finishes.
official_updates() {
  # The week's wait after one was undone is for the timer, not for somebody who asks.
  rm -f /var/lib/khione/arch-waits
  systemctl start --wait khione-auto-update.service 2>&1
  systemctl status khione-auto-update.service --no-pager -l 2>&1 | tail -n 15
  # A oneshot service's ActiveState is always "inactive" right after it
  # runs, success or failure -- Result is the field that actually says
  # which one happened.
  [[ "$(systemctl show khione-auto-update.service -p Result --value 2>/dev/null)" == "success" ]]
}

# Reads an AUR package's .SRCINFO, and names what has to be there to build it,
# one a line. Only the part before the first pkgname: what follows is what each
# package it makes needs to run, which pacman sees to when it installs one.
build_needs() {
  sed -nE '/^pkgname = /q; s/^\s*(make|check)?depends(_x86_64)? = //p'
}

# Tells the page how it went: what was done, when it started, true or false,
# and what there is to say about it.
action_result() {
  python3 - "$@" <<'PYEOF' | khione-publish khione_actions
import json, sys, time
action, started, success, output = sys.argv[1:]
print(json.dumps({"action": action, "started_at": int(started), "finished_at": int(time.time()),
                  "success": success == "true", "output_tail": output[-2000:]}))
PYEOF
}
