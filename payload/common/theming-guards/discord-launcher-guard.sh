#!/bin/bash
# discord-launcher-guard: keeps Discord starting through Khione's own launcher.
#
# On Wayland Discord draws its window far too small, so it has to be told to use
# X11. Two files see to that: discord.desktop, for the menu and the panel, and
# ~/.local/bin/discord, for a terminal, which the first one runs. Discord writes
# its own discord.desktop back when it updates itself, so this runs at login and
# whenever either file changes, and puts back what isn't as it should be.

set -euo pipefail

log() { echo "[discord-launcher-guard] $*"; }

DESKTOP_FILE="$HOME/.local/share/applications/discord.desktop"
WRAPPER="$HOME/.local/bin/discord"
EXEC_LINE="Exec=$WRAPPER --url -- %u"
changed=0

# --- .desktop launcher (what app menu / taskbar / pinned icons use) ---
write_desktop() {
    cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Name=Discord
StartupWMClass=discord
Comment=All-in-one voice and text chat for gamers that's free, secure, and works on both your desktop and phone.
GenericName=Internet Messenger
$EXEC_LINE
Icon=discord
Type=Application
Categories=Network;InstantMessaging;
MimeType=x-scheme-handler/discord;
Path=/usr/bin
EOF
}

if [ ! -f "$DESKTOP_FILE" ]; then
    log "$DESKTOP_FILE missing entirely -- recreating to route through the supervising wrapper"
    write_desktop
    changed=1
elif ! grep -qF -- "$EXEC_LINE" "$DESKTOP_FILE"; then
    log "$DESKTOP_FILE isn't routed through the supervising wrapper (likely a Discord self-update rewrote it) -- restoring"
    write_desktop
    changed=1
fi

# --- ~/.local/bin/discord (terminal-launch override, shadows /usr/bin) ---
wrapper_text() {
    cat <<'EOF'
#!/bin/bash
# Starts Discord on X11, and starts it again without BetterDiscord if it freezes.
#
# When an update to Discord breaks BetterDiscord, the splash screen can stay up
# for good. Discord says something in its log every few seconds while it's all
# right, whatever errors are in between, so a freeze is SILENCE_LIMIT seconds of
# nothing with the splash screen still up. (Signed out, it's quiet too, but then
# its page is up.)
#
# BetterDiscord is taken out of Discord for the second start: without its asar
# alone, Discord stops with an error. The note this leaves (BD_OFF) keeps
# betterdiscord-guard.sh from putting it straight back. If Discord freezes again,
# it wasn't BetterDiscord, and this says so and stops trying.

REAL=/usr/bin/discord
BD_OFF="$HOME/.config/BetterDiscord/off-after-a-freeze"  # betterdiscord-guard.sh looks for this too
PAGE_UP="splashScreen.pageReady"
STARTUP_WINDOW=30
SILENCE_LIMIT=18
TAG=discord-launch-guard

log() { echo "[$TAG] $*" >&2; }

# The very first time, Discord downloads itself. However long that takes, it isn't a hang.
[ -e "$HOME/.config/discord/Discord" ] || exec "$REAL" --ozone-platform=x11 "$@"

launch_and_watch() {
    "$REAL" --ozone-platform=x11 "$@" 2>&1 | systemd-cat --identifier="$TAG" &
    local watch_pid=$!
    local since
    since="$(date '+%Y-%m-%d %H:%M:%S')"

    sleep "$STARTUP_WINDOW"

    if ! kill -0 "$watch_pid" 2>/dev/null; then
        # The pipeline already closed (Discord exited on its own) within the
        # window -- not our failure mode, which hangs rather than exits.
        return 0
    fi

    local out last_ts now_ts
    out="$(journalctl -t "$TAG" --no-pager -o short-unix --since "$since" 2>/dev/null)"

    if [ -z "$out" ]; then
        log "nothing logged at all in ${STARTUP_WINDOW}s -- treating as hung"
        return 1
    fi

    if grep -qF -- "$PAGE_UP" <<<"$out"; then
        return 0
    fi

    last_ts="$(printf '%s\n' "$out" | tail -1 | awk '{print $1}')"
    last_ts="${last_ts%.*}"
    now_ts="$(date +%s)"

    if [ -n "$last_ts" ] && [ $((now_ts - last_ts)) -ge "$SILENCE_LIMIT" ]; then
        log "logging went silent for $((now_ts - last_ts))s (limit ${SILENCE_LIMIT}s) -- treating as hung"
        return 1
    fi
    return 0
}

kill_discord() {
    pkill -f "$HOME/.config/discord/.*/Discord " 2>/dev/null
    sleep 1
}

if launch_and_watch "$@"; then
    exit 0
fi

log "Discord hung during startup (no activity for ${SILENCE_LIMIT}s+) -- client was frozen on the splash screen"

if betterdiscordctl status 2>/dev/null | grep -q 'injected: yes$'; then
    log "first guess is BetterDiscord -- taking it out and relaunching once"
    kill_discord
    touch "$BD_OFF"
    betterdiscordctl uninstall >&2

    if launch_and_watch "$@"; then
        log "clean relaunch succeeded without BetterDiscord"
        notify-send -u critical "Discord" "Discord froze while starting, so BetterDiscord was turned off. Discord works without it. To turn it back on, run: betterdiscordctl install" 2>/dev/null
        exit 0
    fi

    log "relaunch without BetterDiscord ALSO hung -- not a BetterDiscord problem, giving up auto-recovery"
else
    log "BetterDiscord isn't in Discord and it still hung on startup -- giving up auto-recovery"
fi
notify-send -u critical "Discord" "Discord freezes while starting, and not because of BetterDiscord. What it says is in: journalctl -t $TAG" 2>/dev/null
exit 1
EOF
}

if ! wrapper_text | cmp -s - "$WRAPPER"; then
    log "$WRAPPER is missing, or isn't this version of the supervising wrapper -- restoring"
    wrapper_text > "$WRAPPER"
    chmod +x "$WRAPPER"
    changed=1
fi

if [ "$changed" = "1" ]; then
    command -v update-desktop-database >/dev/null && update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
    log "restored Discord's supervising launcher"
else
    log "Discord launcher still routed through the supervising wrapper, nothing to do"
fi
