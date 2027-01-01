#!/bin/bash
# -E: on_error below also has to run for what goes wrong inside a function, which is nearly everything.
set -Eeuo pipefail

timestamp() { date "+%Y-%m-%d %H:%M:%S"; }
log() { echo "[$(timestamp)] $*"; }

section() {
  echo
  echo "=================================================="
  echo "== $*"
  echo "=================================================="
  echo
}

# KHIONE_UPDATE is set when payload/update.py runs this on a computer that's in use. See updating
# in common.sh. It keeps the log then, and the first text console is somebody's desktop.
LOG_PID=""
if [[ -z "${KHIONE_UPDATE:-}" ]]; then
  LOG_DIR="/var/log/khione"
  mkdir -p "$LOG_DIR"
  LOG_FILE="$LOG_DIR/install-$(date +%F_%H-%M-%S).log"

  if [[ -w /dev/tty1 ]]; then
    exec > >(tee -a "$LOG_FILE" /dev/tty1) 2>&1
  else
    exec > >(tee -a "$LOG_FILE") 2>&1
  fi
  LOG_PID=$!

  log "Running installer"
  log "Logging to $LOG_FILE"
fi

TEMP_SUDOERS=""
SUDO_KEEPALIVE_PID=""

on_error() {
  local rc=$?
  echo
  echo "[$(timestamp)] ❌ Installer failed (exit $rc)."
  [[ -z "$LOG_PID" ]] || echo "Check log: $LOG_FILE"
  exit "$rc"
}

cleanup() {
  if [[ -n "$SUDO_KEEPALIVE_PID" ]]; then
    kill "$SUDO_KEEPALIVE_PID" 2>/dev/null || true
    wait "$SUDO_KEEPALIVE_PID" 2>/dev/null || true
  fi

  if [[ -n "$TEMP_SUDOERS" ]]; then
    if [[ "$(id -u)" -eq 0 ]]; then
      rm -f "$TEMP_SUDOERS" 2>/dev/null || true
    else
      sudo rm -f "$TEMP_SUDOERS" 2>/dev/null || true
    fi
  fi

  # The last lines are still on their way through tee, and they're lost if everything ends
  # with this script, as it does in the ISO's chroot. Something left running may keep tee
  # going, so not for long.
  exec >/dev/null 2>&1
  [[ -z "$LOG_PID" ]] || timeout 3 tail --pid="$LOG_PID" -f /dev/null || true
}

trap on_error ERR
trap cleanup EXIT INT TERM

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=/dev/null
source "$REPO_ROOT/common/lib/common.sh"
# shellcheck source=/dev/null
source "$REPO_ROOT/common/lib/security.sh"

MODE="${MODE:-desktop}"
ARCH_USER="${ARCH_USER:-}"

detect_user() {
  awk -F: '$3 >= 1000 && $3 < 65534 {print $1; exit}' /etc/passwd
}

if [[ -z "$ARCH_USER" ]]; then
  ARCH_USER="$(detect_user || true)"
fi

if [[ -z "$ARCH_USER" ]]; then
  log "ERROR: Could not auto-detect a non-root user (UID >= 1000)."
  log "Create a user during archinstall, or run with ARCH_USER=username."
  exit 1
fi

require_user "$ARCH_USER"

# Editions are discovered from the directory layout (editions/<name>/mode.sh)
# rather than a hardcoded list, so adding an edition never means touching this
# file. MODE is validated before use since it feeds directly into a path.
if [[ ! "$MODE" =~ ^[a-zA-Z0-9_-]+$ ]]; then
  log "ERROR: Invalid MODE '$MODE' (must be alphanumeric, - or _)"
  exit 1
fi

MODE_FILE="$REPO_ROOT/editions/$MODE/mode.sh"

if [[ ! -f "$MODE_FILE" ]]; then
  log "ERROR: Unknown MODE '$MODE' (no editions/$MODE/mode.sh found)"
  exit 1
fi

log "Starting installer"
log "Mode: $MODE"
log "User: $ARCH_USER"

TEMP_SUDOERS="/etc/sudoers.d/99-installer-nopasswd-$ARCH_USER"

if [[ "$(id -u)" -ne 0 ]]; then
  sudo -v

  (
    while true; do
      sleep 60
      sudo -n true >/dev/null 2>&1 || exit 0
    done
  ) &
  SUDO_KEEPALIVE_PID="$!"
fi

write_sudoers_rule() {
  local content until=""
  # It's taken away again, but the computer may go off before that.
  ! updating || until="NOTAFTER=$(date -u -d "+3 hours" +%Y%m%d%H%M%SZ) "
  content="$ARCH_USER ALL=(ALL) ${until}NOPASSWD: /usr/bin/pacman"

  if [[ "$(id -u)" -eq 0 ]]; then
    printf '%s\n' "$content" >"$TEMP_SUDOERS"
    chmod 440 "$TEMP_SUDOERS"
    visudo -cf "$TEMP_SUDOERS"
  else
    printf '%s\n' "$content" | sudo tee "$TEMP_SUDOERS" >/dev/null
    sudo chmod 440 "$TEMP_SUDOERS"
    sudo visudo -cf "$TEMP_SUDOERS"
  fi
}

# Building from the AUR takes it. Nobody is signed in during an install. During an update somebody
# is, along with everything they run, so then it's only there while something is being built.
updating || write_sudoers_rule

with_sudoers_rule() {
  if ! updating; then
    "$@"
    return
  fi
  write_sudoers_rule
  "$@"
  sudo rm -f "$TEMP_SUDOERS"
}

# What an edition leaves out of its mode.sh. They are handed to functions by name.
# shellcheck disable=SC2034
{
  FLATPAK_PACKAGES=()
  FIREWALL_RULES_LAN=()
  FAIL2BAN_JAILS=( sshd )
  FIM_EXTRA_WATCH=()
  AUDITD_EXTRA_WATCH=()
  AUR_UPDATE_CHECKS=()
  DOCKER_LAN_PORTS=()
}

# shellcheck source=/dev/null
source "$MODE_FILE"

SETUP_SECURITY_HARDENING="${SETUP_SECURITY_HARDENING:-false}"
GPU_DRIVERS_32BIT="${GPU_DRIVERS_32BIT:-false}"

init_paths "$REPO_ROOT" "$ARCH_USER"

THEME_PROFILES_DIR="${THEME_PROFILES_DIR:-$REPO_ROOT/editions}"
THEME_METADATA_FILE="${THEME_METADATA_FILE:-$REPO_ROOT/common/theme-switcher/theme-profiles.json}"
THEME_SWITCHER_FILE="${THEME_SWITCHER_FILE:-$REPO_ROOT/common/theme-switcher/khione-theme-switcher.sh}"
THEME_METADATA_HELPER_FILE="${THEME_METADATA_HELPER_FILE:-$REPO_ROOT/common/theme-switcher/theme-metadata-tool.py}"
THEME_WALLPAPERS_DIR="${THEME_WALLPAPERS_DIR:-$REPO_ROOT/editions}"
THEME_DEFAULT_ID="${THEME_DEFAULT_ID:-$MODE_NAME}"
DASHBOARD_LAUNCHER_DIR_REL="${DASHBOARD_LAUNCHER_DIR_REL:-}"
HOME_ASSISTANT_UNIT_REL="${HOME_ASSISTANT_UNIT_REL:-}"
HA_DASHBOARD_DIR_REL="${HA_DASHBOARD_DIR_REL:-}"
HA_COLLECTORS_DIR_REL="${HA_COLLECTORS_DIR_REL:-}"
JELLYFIN_THEME_DIR_REL="${JELLYFIN_THEME_DIR_REL:-}"
COCKPIT_THEME_DIR_REL="${COCKPIT_THEME_DIR_REL:-}"
JELLYFIN_PLUGINS_TOOL_REL="${JELLYFIN_PLUGINS_TOOL_REL:-}"
LANDING_PAGE_DIR_REL="${LANDING_PAGE_DIR_REL:-}"
ARR_DIR_REL="${ARR_DIR_REL:-}"
SETUP_TOOLS_DIR_REL="${SETUP_TOOLS_DIR_REL:-}"
MOCHA_ENGINE_FILE="${MOCHA_ENGINE_FILE:-$REPO_ROOT/editions/desktop/dotfiles/local/share/Steam/millennium/themes/khione-mocha/generate.py}"
SETUP_OFFSITE_BACKUP="${SETUP_OFFSITE_BACKUP:-false}"
BACKUP_DIR_REL="${BACKUP_DIR_REL:-}"
PC_BACKUP_DIR_REL="${PC_BACKUP_DIR_REL:-}"
VPN_DIR_REL="${VPN_DIR_REL:-}"
VPN_SUBNET="${VPN_SUBNET:-}"
ROOTFS_OVERLAY_REL="${ROOTFS_OVERLAY_REL:-}"
YAMIS_URL="${YAMIS_URL:-https://bitbucket.org/dirn-typo/yet-another-monochrome-icon-set/get/HEAD.tar.gz}"
CURSOR_THEME_REL="${CURSOR_THEME_REL:-}"
CURSOR_THEME_NAME="${CURSOR_THEME_NAME:-}"
CURSOR_THEME_SIZE="${CURSOR_THEME_SIZE:-24}"
KITTY_TRANSLUCENCY_FIX_REL="${KITTY_TRANSLUCENCY_FIX_REL:-}"
KARA_GIT_URL="${KARA_GIT_URL:-https://github.com/dhruv8sh/kara.git}"
# Kara's newest release, v1.0.0, doesn't build against today's Plasma. Its main
# branch does since PR #72, so this is a commit from there.
KARA_GIT_REF="${KARA_GIT_REF:-64a843c82cfca7e278727aede3801a04dd95556c}"
SETUP_AUDIO_PRODUCTION="${SETUP_AUDIO_PRODUCTION:-false}"
SETUP_THEMING_GUARDS="${SETUP_THEMING_GUARDS:-false}"
THEMING_GUARDS_DIR="${THEMING_GUARDS_DIR:-$REPO_ROOT/common/theming-guards}"
# "plasma" (default) runs the full KWallet/Kara-pager/konsave-theme-switcher
# pipeline every existing edition relies on. Non-KDE editions (e.g. Xfce-based
# ulw) set this to "xfce" in their mode.sh to skip all of that, since none of
# it has a non-Plasma equivalent.
DESKTOP_ENVIRONMENT="${DESKTOP_ENVIRONMENT:-plasma}"
GREETD_SESSION_CMD="${GREETD_SESSION_CMD:-/usr/bin/startplasma-wayland}"

log "Theme profiles source: $THEME_PROFILES_DIR"
log "Theme wallpapers source: $THEME_WALLPAPERS_DIR"

mapfile -t GPU_PACKAGES < <(gpu_driver_packages "$GPU_DRIVERS_32BIT")
OFFICIAL_PACKAGES+=("${GPU_PACKAGES[@]}")
if updating; then
  # What the version before had is there already, or somebody took it off.
  only_new packages OFFICIAL_PACKAGES
  only_new packages AUR_PACKAGES
  only_new packages FLATPAK_PACKAGES
  only_new services SERVICES_ENABLE
  only_new services SERVICES_MASK "mask "
  only_new firewall FIREWALL_RULES
  only_new firewall FIREWALL_RULES_LAN "lan "
else
  section "System setup"
  enable_multilib
  configure_download_servers
  system_update
  ensure_git
fi

section "Installing official packages"
only_with_room_in_boot OFFICIAL_PACKAGES
install_official_packages OFFICIAL_PACKAGES
configure_spare_kernel OFFICIAL_PACKAGES
if ! updating || ((${#FLATPAK_PACKAGES[@]})); then
  flatpak remote-add --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo ||
    echo "WARNING: couldn't add Flathub, where Flatpak apps come from. Add it with: flatpak remote-add flathub https://flathub.org/repo/flathub.flatpakrepo"
fi

# Before anything that takes long: if an update stops, this is what somebody finishes it with.
install_window_library "$REPO_ROOT/common/ui"
configure_updates "$REPO_ROOT/common/updates"

section "Installing AUR packages"
configure_package_builds
if ! updating || ((${#AUR_PACKAGES[@]})); then
  install_yay "$ARCH_USER"
  with_sudoers_rule install_aur_packages "$ARCH_USER" AUR_PACKAGES
fi

section "Installing Flatpak packages"
install_flatpak_packages FLATPAK_PACKAGES

configure_package_tidying "$REPO_ROOT/common/packages"

section "Configuring services and firewall"
configure_home_assistant "${HOME_ASSISTANT_UNIT_REL:+$REPO_ROOT/$HOME_ASSISTANT_UNIT_REL}"
configure_home_assistant_dashboard "${HA_DASHBOARD_DIR_REL:+$REPO_ROOT/$HA_DASHBOARD_DIR_REL}"
configure_ha_setup_tool "${HA_DASHBOARD_DIR_REL:+$REPO_ROOT/$HA_DASHBOARD_DIR_REL}"
configure_host_collectors "${HA_COLLECTORS_DIR_REL:+$REPO_ROOT/$HA_COLLECTORS_DIR_REL}"
configure_immich "${IMMICH_DIR_REL:+$REPO_ROOT/$IMMICH_DIR_REL}"
configure_cockpit_theme "${COCKPIT_THEME_DIR_REL:+$REPO_ROOT/$COCKPIT_THEME_DIR_REL}"
configure_arr "${ARR_DIR_REL:+$REPO_ROOT/$ARR_DIR_REL}" "$ARCH_USER"
configure_docker_port_lockdown DOCKER_LAN_PORTS
configure_jellyfin "$ARCH_USER"
configure_jellyfin_theme "${JELLYFIN_THEME_DIR_REL:+$REPO_ROOT/$JELLYFIN_THEME_DIR_REL}" "$MOCHA_ENGINE_FILE"
configure_setup_tools "${SETUP_TOOLS_DIR_REL:+$REPO_ROOT/$SETUP_TOOLS_DIR_REL}"
configure_jellyfin_plugins_tool "${JELLYFIN_PLUGINS_TOOL_REL:+$REPO_ROOT/$JELLYFIN_PLUGINS_TOOL_REL}"
configure_landing_page "${LANDING_PAGE_DIR_REL:+$REPO_ROOT/$LANDING_PAGE_DIR_REL}" \
  "${JELLYFIN_THEME_DIR_REL:+$REPO_ROOT/$JELLYFIN_THEME_DIR_REL/fonts}" "$ARCH_USER"
if [[ "$SETUP_OFFSITE_BACKUP" == "true" ]]; then
  configure_backup_restic "${BACKUP_DIR_REL:+$REPO_ROOT/$BACKUP_DIR_REL}"
fi
configure_pc_backup "${PC_BACKUP_DIR_REL:+$REPO_ROOT/$PC_BACKUP_DIR_REL}"
configure_vpn "${VPN_DIR_REL:+$REPO_ROOT/$VPN_DIR_REL}" "$VPN_SUBNET"
configure_local_names
enable_services SERVICES_ENABLE
mask_services SERVICES_MASK
configure_firewall FIREWALL_RULES FIREWALL_RULES_LAN "$VPN_SUBNET"
configure_samba

section "Security hardening"
harden_jellyfin_service
configure_docker_daemon_hardening
if [[ "$SETUP_SECURITY_HARDENING" == "true" ]]; then
  configure_ssh_hardening "$ARCH_USER"
  configure_pam_faillock
  configure_sysctl_hardening
  configure_fail2ban FAIL2BAN_JAILS
  configure_crowdsec
  configure_file_integrity_monitoring FIM_EXTRA_WATCH
  configure_auditd AUDITD_EXTRA_WATCH
  configure_auto_updates
  configure_post_boot_tasks
fi
configure_aur_updates "$ARCH_USER" "${AUR_UPDATE_CHECKS[@]}"

section "Configuring greetd and PAM"
configure_greetd "$GREETD_SESSION_CMD"
if [[ "$DESKTOP_ENVIRONMENT" == "plasma" ]]; then
  configure_pam pam_kwallet5.so "auto_start force_run"
else
  configure_pam pam_gnome_keyring.so auto_start
fi

section "Installing rootfs overlay and icon theme"
install_rootfs_files "${ROOTFS_OVERLAY_REL:+$REPO_ROOT/$ROOTFS_OVERLAY_REL}"
install_yamis "$YAMIS_URL"
install_icon_theme "${CURSOR_THEME_REL:+$REPO_ROOT/$CURSOR_THEME_REL}"
configure_cursor_theme "$CURSOR_THEME_NAME" "$CURSOR_THEME_SIZE"

section "Applying dotfiles"
apply_dotfiles "$ARCH_USER" "$DOTFILES_DIR"

section "Installing kitty translucency fix"
install_kitty_translucency_fix "$ARCH_USER" "${KITTY_TRANSLUCENCY_FIX_REL:+$REPO_ROOT/$KITTY_TRANSLUCENCY_FIX_REL}"

if [[ "${SETUP_AUDIO_PRODUCTION:-false}" == "true" ]]; then
  section "Setting up audio production environment"
  install_audio_base "$ARCH_USER" "$REPO_ROOT"
  if ! updating || older_yabridge "$REPO_ROOT/editions/desktop/audio/yabridge/PKGBUILD"; then
    with_sudoers_rule install_yabridge "$ARCH_USER" "$REPO_ROOT/editions/desktop/audio/yabridge"
  fi
fi

if [[ "${SETUP_THEMING_GUARDS:-false}" == "true" ]]; then
  section "Configuring self-healing theming guards"
  configure_betterdiscord "$ARCH_USER" "$THEMING_GUARDS_DIR"
  configure_betterdiscord_guard "$ARCH_USER" "$THEMING_GUARDS_DIR"
  configure_discord_launcher_guard "$ARCH_USER" "$THEMING_GUARDS_DIR"
  configure_feishin_theme "$ARCH_USER" "$THEMING_GUARDS_DIR"
  configure_millennium "$ARCH_USER"
fi

if [[ "$DESKTOP_ENVIRONMENT" == "plasma" ]]; then
  section "Installing Kara pager"
  install_kara_pager_from_source "$ARCH_USER" "$KARA_GIT_URL" "$KARA_GIT_REF"

  section "Installing theme switcher"
  install_theme_switcher_required "$ARCH_USER" "$THEME_PROFILES_DIR" "$THEME_METADATA_FILE" "$THEME_SWITCHER_FILE" "$THEME_WALLPAPERS_DIR" "$THEME_METADATA_HELPER_FILE"

  if ! updating; then
    section "Applying default theme"
    apply_theme_via_switcher_required "$ARCH_USER" "$THEME_DEFAULT_ID"

    # KWallet must be enabled after konsave has restored kdeglobals so it is
    # not clobbered when the profile overwrites that file.
    set_wallet_enabled "$ARCH_USER"
  fi
fi

section "Configuring first-login experience"
if [[ "$DESKTOP_ENVIRONMENT" == "plasma" ]] && ! updating; then
  disable_kde_welcome_popup "$ARCH_USER"
fi
# Every edition has its own steps and tools in editions/<mode>/welcome.
install_welcome_and_hub "$ARCH_USER" "$REPO_ROOT/common" "$REPO_ROOT/editions/$MODE_NAME/welcome"
configure_dashboard_launcher "$ARCH_USER" "${DASHBOARD_LAUNCHER_DIR_REL:+$REPO_ROOT/$DASHBOARD_LAUNCHER_DIR_REL}"

if updating; then
  log "Installed."
  exit 0
fi
note_version "$REPO_ROOT" "$MODE_NAME" "$ARCH_USER"

section "Cleaning up"
clean_up_after_install

if [[ "$SETUP_SECURITY_HARDENING" == "true" ]]; then
  section "Taking the first picture of the system's files"
  take_file_integrity_baseline
fi

log "Installation complete."
if in_chroot; then
  log "Restart the computer to start Khione."
else
  log "Restarting in 3 seconds..."
  sleep 3
  reboot
fi
