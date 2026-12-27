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

TEMP_SUDOERS=""
SUDO_KEEPALIVE_PID=""

on_error() {
  local rc=$?
  echo
  echo "[$(timestamp)] ❌ Installer failed (exit $rc)."
  echo "Check log: $LOG_FILE"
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
  timeout 3 tail --pid="$LOG_PID" -f /dev/null || true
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
  local content
  content="$ARCH_USER ALL=(ALL) NOPASSWD: /usr/bin/pacman"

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

write_sudoers_rule

# shellcheck source=/dev/null
source "$MODE_FILE"

if ! declare -p FLATPAK_PACKAGES >/dev/null 2>&1; then
  FLATPAK_PACKAGES=()
fi
if ! declare -p FIREWALL_RULES_LAN >/dev/null 2>&1; then
  FIREWALL_RULES_LAN=()
fi
if ! declare -p FAIL2BAN_JAILS >/dev/null 2>&1; then
  FAIL2BAN_JAILS=(sshd)
fi
if ! declare -p FIM_EXTRA_WATCH >/dev/null 2>&1; then
  FIM_EXTRA_WATCH=()
fi
if ! declare -p AUDITD_EXTRA_WATCH >/dev/null 2>&1; then
  AUDITD_EXTRA_WATCH=()
fi
if ! declare -p AUR_UPDATE_CHECKS >/dev/null 2>&1; then
  AUR_UPDATE_CHECKS=()
fi
if ! declare -p DOCKER_LAN_PORTS >/dev/null 2>&1; then
  DOCKER_LAN_PORTS=()
fi
SETUP_SECURITY_HARDENING="${SETUP_SECURITY_HARDENING:-false}"
FIM_SCOPE="${FIM_SCOPE:-full}"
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
HA_PANELS_DIR_REL="${HA_PANELS_DIR_REL:-}"
JELLYFIN_THEME_DIR_REL="${JELLYFIN_THEME_DIR_REL:-}"
COCKPIT_THEME_DIR_REL="${COCKPIT_THEME_DIR_REL:-}"
JELLYFIN_PLUGINS_TOOL_REL="${JELLYFIN_PLUGINS_TOOL_REL:-}"
LANDING_PAGE_DIR_REL="${LANDING_PAGE_DIR_REL:-}"
ARR_DIR_REL="${ARR_DIR_REL:-}"
SETUP_TOOLS_DIR_REL="${SETUP_TOOLS_DIR_REL:-}"
MOCHA_ENGINE_FILE="${MOCHA_ENGINE_FILE:-$REPO_ROOT/editions/desktop/dotfiles/local/share/Steam/millennium/themes/khione-mocha/generate.py}"
SETUP_OFFSITE_BACKUP="${SETUP_OFFSITE_BACKUP:-false}"
BACKUP_DIR_REL="${BACKUP_DIR_REL:-}"
VPN_DIR_REL="${VPN_DIR_REL:-}"
VPN_SUBNET="${VPN_SUBNET:-}"
ROOTFS_OVERLAY_REL="${ROOTFS_OVERLAY_REL:-}"
ICON_THEME_REL="${ICON_THEME_REL:-}"
CURSOR_THEME_REL="${CURSOR_THEME_REL:-}"
CURSOR_THEME_NAME="${CURSOR_THEME_NAME:-}"
CURSOR_THEME_SIZE="${CURSOR_THEME_SIZE:-24}"
KITTY_TRANSLUCENCY_FIX_REL="${KITTY_TRANSLUCENCY_FIX_REL:-}"
KARA_GIT_URL="${KARA_GIT_URL:-https://github.com/dhruv8sh/kara.git}"
# v1.0.0 still includes an #include <taskmanager/xwindowtasksmodel.h> that
# upstream Plasma has since removed, breaking the build against current
# plasma-workspace. Kara's own main branch dropped it in PR #72 ("Remove
# X11-only task handling") but hasn't been tagged as a new release yet, so
# pin the exact commit instead of a tag -- same commit this repo's live dev
# machine's own ~/kara checkout is already built and running from.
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

section "System setup"
system_update
enable_multilib
ensure_git

section "Installing official packages"
mapfile -t GPU_PACKAGES < <(gpu_driver_packages "$GPU_DRIVERS_32BIT")
OFFICIAL_PACKAGES+=("${GPU_PACKAGES[@]}")
install_official_packages OFFICIAL_PACKAGES
flatpak remote-add --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo ||
  echo "WARNING: couldn't add Flathub, where Flatpak apps come from. Add it with: flatpak remote-add flathub https://flathub.org/repo/flathub.flatpakrepo"

section "Installing yay"
configure_package_builds
install_yay "$ARCH_USER"

section "Installing AUR packages"
install_aur_packages "$ARCH_USER" AUR_PACKAGES

section "Installing Flatpak packages"
install_flatpak_packages FLATPAK_PACKAGES

install_window_library "$REPO_ROOT/common/ui"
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
configure_vpn "${VPN_DIR_REL:+$REPO_ROOT/$VPN_DIR_REL}" "$VPN_SUBNET"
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
  configure_file_integrity_monitoring "$FIM_SCOPE" FIM_EXTRA_WATCH
  configure_auditd AUDITD_EXTRA_WATCH
  configure_auto_updates
  configure_apparmor
  configure_post_boot_tasks
fi
for pkg in "${AUR_UPDATE_CHECKS[@]}"; do
  configure_aur_update_check "$ARCH_USER" "$pkg"
done
if [[ "${#AUR_UPDATE_CHECKS[@]}" -gt 0 ]]; then
  configure_aur_update_action "$ARCH_USER"
fi

section "Configuring greetd and PAM"
configure_greetd "$GREETD_SESSION_CMD"
if [[ "$DESKTOP_ENVIRONMENT" == "plasma" ]]; then
  configure_pam pam_kwallet5.so "auto_start force_run"
else
  configure_pam pam_gnome_keyring.so auto_start
fi

section "Installing rootfs overlay and icon theme"
install_rootfs_files "${ROOTFS_OVERLAY_REL:+$REPO_ROOT/$ROOTFS_OVERLAY_REL}"
install_icon_theme "${ICON_THEME_REL:+$REPO_ROOT/$ICON_THEME_REL}"
install_icon_theme "${CURSOR_THEME_REL:+$REPO_ROOT/$CURSOR_THEME_REL}"
configure_cursor_theme "$CURSOR_THEME_NAME" "$CURSOR_THEME_SIZE"

section "Applying dotfiles"
apply_dotfiles "$ARCH_USER" "$DOTFILES_DIR"
fit_dotfiles "$ARCH_USER" "$USER_CONFIG" "$USER_HOME"

section "Installing kitty translucency fix"
install_kitty_translucency_fix "$ARCH_USER" "${KITTY_TRANSLUCENCY_FIX_REL:+$REPO_ROOT/$KITTY_TRANSLUCENCY_FIX_REL}"

if [[ "${SETUP_AUDIO_PRODUCTION:-false}" == "true" ]]; then
  section "Setting up audio production environment"
  install_audio_base "$ARCH_USER" "$REPO_ROOT"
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

  section "Applying default theme"
  apply_theme_via_switcher_required "$ARCH_USER" "$THEME_DEFAULT_ID"

  # KWallet must be enabled after konsave has restored kdeglobals so it is
  # not clobbered when the profile overwrites that file.
  set_wallet_enabled "$ARCH_USER"
fi

section "Configuring first-login experience"
if [[ "$DESKTOP_ENVIRONMENT" == "plasma" ]]; then
  disable_kde_welcome_popup "$ARCH_USER"
fi
# Every edition has its own steps and tools in editions/<mode>/welcome.
install_welcome_and_hub "$ARCH_USER" "$REPO_ROOT/common" "$REPO_ROOT/editions/$MODE_NAME/welcome"
configure_dashboard_launcher "$ARCH_USER" "${DASHBOARD_LAUNCHER_DIR_REL:+$REPO_ROOT/$DASHBOARD_LAUNCHER_DIR_REL}"

section "Cleaning up"
clean_up_after_install

if [[ "$SETUP_SECURITY_HARDENING" == "true" ]]; then
  section "Taking the first picture of the system's files"
  take_file_integrity_baseline
fi

log "Installation complete."
log "Rebooting in 3 seconds..."
sleep 3
reboot || true