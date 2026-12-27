#!/bin/bash
set -euo pipefail
log() { echo "[betterdiscord-guard] $*"; }

if ! command -v betterdiscordctl >/dev/null 2>&1; then
    log "betterdiscordctl not installed -- nothing to do"
    exit 0
fi

# -e: only if it is really there. With -f, a setup that never finished would count.
ACTIVE_APP="$(readlink -e "$HOME/.config/discord/Discord" 2>/dev/null || true)"

if [ -z "$ACTIVE_APP" ]; then
    log "Discord doesn't appear to be installed yet (no ~/.config/discord/Discord symlink) -- nothing to do"
    exit 0
fi

APP_DIR="$(dirname "$ACTIVE_APP")"

# Check betterdiscordctl's own injection marker in Discord's index.js, not
# just the sibling betterdiscord.app.asar file's existence: a self-update can
# revert the index.js injection while leaving a stale shim file behind (seen
# live -- shim present, "index.js" injected: no), which a file-existence
# check alone would read as "still installed" and skip reinstalling.
BD_DIR="$HOME/.config/BetterDiscord"
OFF="$BD_DIR/off-after-a-freeze"  # left by Discord's launcher, see discord-launcher-guard.sh
# It used to turn BetterDiscord off by renaming this, which Discord doesn't start without.
if [ -f "$BD_DIR/data/betterdiscord.asar.disabled-by-guard" ] && [ ! -f "$BD_DIR/data/betterdiscord.asar" ]; then
    mv "$BD_DIR/data/betterdiscord.asar.disabled-by-guard" "$BD_DIR/data/betterdiscord.asar"
fi

if grep -q '^Discord "index.js" injected: yes$' < <(betterdiscordctl status 2>/dev/null); then
    log "BetterDiscord still injected into $APP_DIR, nothing to do"
    rm -f "$OFF"
elif [ -f "$OFF" ]; then
    log "BetterDiscord is off because Discord froze with it. To turn it back on: betterdiscordctl install"
else
    log "BetterDiscord not injected into $APP_DIR (likely a Discord self-update) -- reinstalling"
    # betterdiscordctl tracks "installed" via a patch marker inside Discord's
    # own app.asar, not by the shim file's existence. If Discord's update
    # stripped the marker but left the shim file, "install" refuses with
    # "Already installed" while the injection stays missing -- "reinstall"
    # forces both the uninstall and reinstall, clearing that mismatch.
    if ! betterdiscordctl install; then
        log "betterdiscordctl install refused -- forcing reinstall"
        betterdiscordctl reinstall
    fi
    log "BetterDiscord reinstalled"

    # Discord loads BD's injected app.asar once at process start, so an
    # already-running Discord won't show the change until relaunched. Only
    # do that once per boot: /run is tmpfs and clears on every real reboot,
    # so this marker makes the FIRST reapply this boot (always safe -- a
    # fresh session, nothing mid-call yet) restart Discord, while any LATER
    # reapply the same boot (e.g. a second self-update while actually in
    # use) stays a silent patch only, same as before this change.
    RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    RESTART_MARKER="$RUNTIME_DIR/khione-discord-restarted"
    if [ ! -f "$RESTART_MARKER" ] && pgrep -u "$(id -u)" -f -- "$ACTIVE_APP" >/dev/null 2>&1; then
        log "Restarting Discord to load BetterDiscord (first reapply this boot)"
        mkdir -p "$RUNTIME_DIR"
        touch "$RESTART_MARKER"
        # Just the first, which is Discord itself: without its helpers it would crash instead of closing.
        pkill -o -u "$(id -u)" -f -- "$ACTIVE_APP" || true
        for _ in $(seq 1 20); do
            pgrep -u "$(id -u)" -f -- "$ACTIVE_APP" >/dev/null 2>&1 || break
            sleep 0.5
        done
        pkill -9 -u "$(id -u)" -f -- "$ACTIVE_APP" 2>/dev/null || true
        # A unit of its own, or Discord would be killed along with this
        # service's cgroup moments later. ExitType=cgroup because Discord's
        # launcher (which adds the x11 flag, and isn't in a service's PATH)
        # ends before Discord does.
        launcher="$HOME/.local/bin/discord"
        [ -x "$launcher" ] || launcher=/usr/bin/discord
        systemd-run --user --quiet --collect --property=ExitType=cgroup -- "$launcher"
        log "Discord relaunched"
    fi
fi
