#!/bin/bash
set -euo pipefail

require_user() {
  local u="$1"
  if ! id "$u" &>/dev/null; then
    echo "User '$u' does not exist. Exiting."
    exit 1
  fi
}

init_paths() {
  local repo_root="$1"
  local arch_user="$2"

  # Every edition carries its dotfiles at editions/<mode>/dotfiles by
  # convention; MODE_NAME is set by the mode.sh sourced before this runs.
  DOTFILES_DIR="$repo_root/editions/$MODE_NAME/dotfiles"

  USER_HOME="/home/$arch_user"
  USER_CONFIG="$USER_HOME/.config"
  USER_LOCAL="$USER_HOME/.local"
  USER_ICONS="$USER_HOME/.icons"
}

system_update() {
  echo "Updating system..."
  sudo pacman -Syu --noconfirm
}

ensure_git() {
  echo "Installing git..."
  sudo pacman -S --needed --noconfirm git
}

enable_multilib() {
  if ! grep -q "^\[multilib\]" /etc/pacman.conf; then
    echo "Enabling [multilib]..."
    sudo sed -i '/#\[multilib\]/,/#Include = \/etc\/pacman.d\/mirrorlist/ s/^#//' /etc/pacman.conf
    sudo pacman -Syu --noconfirm
  fi
}

# The time zone chosen when this machine was installed, for the containers.
system_timezone() {
  local zone
  zone="$(readlink "${KHIONE_LOCALTIME:-/etc/localtime}" || true)"
  if [[ "$zone" == *zoneinfo/* ]]; then echo "${zone#*zoneinfo/}"; else echo UTC; fi
}

# Graphics drivers for the GPUs in this machine, one package name per line. Mesa already
# covers OpenGL; these add Vulkan, hardware video decoding (VA-API: AMD's ships in Mesa,
# Intel's is intel-media-driver, which Jellyfin's transcoding also uses) and AMD's X11
# driver. Two GPUs get both sets. Reads sysfs, so it works in the installer's chroot.
gpu_driver_packages() {
  local with_32bit="${1:-false}" pci_dir="${KHIONE_PCI_DIR:-/sys/bus/pci/devices}"
  local dev amd=false intel=false nvidia=false
  for dev in "$pci_dir"/*; do
    [[ -r "$dev/class" && -r "$dev/vendor" ]] || continue
    [[ "$(<"$dev/class")" == 0x03* ]] || continue  # display controllers only
    case "$(<"$dev/vendor")" in
      0x1002) amd=true ;;
      0x8086) intel=true ;;
      0x10de) nvidia=true ;;
    esac
  done

  local pkgs=() found=()
  if $amd; then
    found+=(AMD)
    pkgs+=(vulkan-radeon xf86-video-amdgpu)
    if $with_32bit; then pkgs+=(lib32-vulkan-radeon); fi
  fi
  if $intel; then
    found+=(Intel)
    pkgs+=(vulkan-intel intel-media-driver)
    if $with_32bit; then pkgs+=(lib32-vulkan-intel); fi
  fi
  if $nvidia; then
    found+=(NVIDIA)
    pkgs+=(vulkan-nouveau)
    if $with_32bit; then pkgs+=(lib32-vulkan-nouveau); fi
  fi

  if ((${#found[@]} == 0)); then
    echo "Graphics: no AMD, Intel or NVIDIA GPU found, so Mesa's defaults only." >&2
    return 0
  fi
  echo "Graphics: ${found[*]}, so installing ${pkgs[*]}." >&2
  if $nvidia; then
    echo "Graphics: NVIDIA gets the open nouveau driver; Khione doesn't set up NVIDIA's own yet." >&2
  fi
  printf '%s\n' "${pkgs[@]}"
}

install_official_packages() {
  local -n pkgs="$1"
  echo "Installing official packages..."
  # The two JACKs can't be installed together, and --noconfirm answers "no" to
  # swapping them, which would stop everything.
  if [[ " ${pkgs[*]} " == *" pipewire-jack "* ]] && pacman -Qq jack2 &>/dev/null; then
    sudo pacman -Rdd --noconfirm jack2
  fi
  sudo pacman -S --needed --noconfirm "${pkgs[@]}"
}

# Go's default GOPATH is a visible ~/go, and AUR builds of Go programs (yay
# itself, crowdsec) fill it with over a gigabyte of modules. makepkg reads
# this drop-in for every build, yay's included, so they cache in ~/.cache/go.
configure_go_build_cache() {
  echo "Pointing Go builds at ~/.cache/go..."
  sudo install -Dm644 /dev/stdin /etc/makepkg.conf.d/khione-go.conf <<'EOF'
# Khione: Go builds keep their module cache in ~/.cache/go, not a visible ~/go.
export GOPATH="${XDG_CACHE_HOME:-$HOME/.cache}/go"
EOF
}

install_yay() {
  local arch_user="$1"

  log "Installing yay..."

  if command -v yay &>/dev/null; then
    log "yay already installed. Skipping."
    return 0
  fi

  local -a pacman_cmd=(pacman)
  if [[ "$(id -u)" -ne 0 ]]; then
    pacman_cmd=(sudo pacman)
  fi

  "${pacman_cmd[@]}" -S --needed --noconfirm git base-devel fakeroot
  if "${pacman_cmd[@]}" -Si debugedit &>/dev/null; then
    "${pacman_cmd[@]}" -S --needed --noconfirm debugedit
  fi

  if ! command -v fakeroot &>/dev/null; then
    echo "ERROR: fakeroot is missing after dependency install."
    exit 1
  fi

  rm -rf /tmp/yay
  sudo -u "$arch_user" git clone https://aur.archlinux.org/yay.git /tmp/yay
  pushd /tmp/yay >/dev/null

  sudo -u "$arch_user" env HOME="/home/$arch_user" PATH="/usr/local/sbin:/usr/local/bin:/usr/bin:/usr/sbin:/sbin" makepkg -s --noconfirm

  local pkg_file
  pkg_file="$(find /tmp/yay -maxdepth 1 -type f -name 'yay-[0-9]*-*.pkg.tar.*' ! -name '*.sig' | sort | head -n 1)"
  if [[ -z "$pkg_file" ]]; then
    echo "ERROR: Built yay package not found in /tmp/yay"
    exit 1
  fi

  "${pacman_cmd[@]}" -U --noconfirm "$pkg_file"

  popd >/dev/null
  rm -rf /tmp/yay
}

install_aur_packages() {
  local arch_user="$1"
  local -n pkgs="$2"

  echo "Installing AUR packages..."
  local failed=()
  for pkg in "${pkgs[@]}"; do
    echo "→ $pkg"
    if sudo -u "$arch_user" yay -S --needed --noconfirm "$pkg"; then
      :
    else
      failed+=("$pkg")
    fi
  done

  if [ ${#failed[@]} -ne 0 ]; then
    echo "AUR failures:"
    printf ' - %s\n' "${failed[@]}"
  fi
}

install_flatpak_packages() {
  local -n pkgs="$1"

  [ ${#pkgs[@]} -eq 0 ] && return 0
  command -v flatpak >/dev/null 2>&1 || return 0

  echo "Installing Flatpak packages..."
  local app
  for app in "${pkgs[@]}"; do
    echo "-> $app"
    flatpak install --system --noninteractive -y flathub "$app" || true
  done
}

# archinstall's custom_commands run install.sh via `arch-chroot -S`, which
# uses systemd-run with MountAPIVFS=yes -- that gives /run a fresh, empty
# mount with no systemd manager reachable from inside. `enable`/`disable`/
# `mask` are pure filesystem operations and work fine there, but anything
# needing a live manager (start/restart/reload/daemon-reload) cannot
# connect. Units enabled during install still start normally on the real
# first boot that follows this script's own final reboot.
in_chroot() {
  command -v systemd-detect-virt &>/dev/null && systemd-detect-virt --chroot --quiet
}

# Runs `systemctl "$@"` for real when a manager is reachable; inside the
# install chroot, logs that it's deferred to first boot instead of failing.
systemctl_live() {
  if in_chroot; then
    echo "Skipping 'systemctl $*' inside the install chroot -- it will apply on first boot."
    return 0
  fi
  sudo systemctl "$@"
}

enable_services() {
  local -n svcs="$1"
  [ ${#svcs[@]} -eq 0 ] && return 0
  echo "Enabling services..."
  for s in "${svcs[@]}"; do
    sudo systemctl enable "$s"
  done
}

mask_services() {
  local -n svcs="$1"
  [ ${#svcs[@]} -eq 0 ] && return 0
  echo "Masking services..."
  sudo systemctl mask "${svcs[@]}"
}

configure_firewall() {
  local -n rules="$1"
  local -n lan_rules="$2"
  local vpn_subnet="${3:-}"
  local kernel_release

  echo "Configuring firewall..."
  sudo pacman -S --needed --noconfirm ufw
  sudo ufw default deny incoming
  sudo ufw default allow outgoing
  for r in "${rules[@]}"; do
    # SSH gets ufw's own connection-rate limiting (6+ attempts from one IP
    # in 30s is dropped) on top of fail2ban/CrowdSec -- defense in depth,
    # not redundant: this one still works even if those haven't started yet.
    if [[ "$r" == "22/tcp" ]]; then
      sudo ufw limit "$r"
    else
      sudo ufw allow "$r"
    fi
  done

  if ((${#lan_rules[@]})); then
    # Scoped to the directly-connected subnet rather than left open to
    # whatever reaches the port -- Plex was reachable from the whole
    # internet when this project's Nov 2026 incident happened; Cockpit,
    # Home Assistant, and Samba have no business being reachable beyond
    # the LAN either, and none of them need to be.
    # shortcut: confirmed live that picking the first scope-link route
    # unconditionally grabs Docker's own bridge subnet (172.17.0.0/16 on
    # docker0) instead of the real LAN whenever Docker's already running
    # -- docker0's route sorted first. Anchoring on the default route's
    # OWN interface instead reliably finds the real LAN, since a bridge
    # like docker0 never carries the default route.
    local iface subnet
    iface="$(ip -4 route show default 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="dev") print $(i+1)}' | head -1)"
    subnet="$(ip -4 route list scope link dev "$iface" 2>/dev/null | awk '{print $1; exit}')"
    if [[ -n "$subnet" ]]; then
      echo "Scoping ${#lan_rules[@]} rule(s) to LAN subnet $subnet${vpn_subnet:+ and VPN subnet $vpn_subnet}..."
      local src
      for src in "$subnet" ${vpn_subnet:+"$vpn_subnet"}; do
        for r in "${lan_rules[@]}"; do
          sudo ufw allow from "$src" to any port "${r%/*}" proto "${r#*/}"
        done
      done
    else
      echo "WARNING: couldn't detect a LAN subnet -- allowing ${lan_rules[*]} from anywhere instead."
      for r in "${lan_rules[@]}"; do
        sudo ufw allow "$r"
      done
    fi
  fi

  if in_chroot; then
    echo "Skipping immediate UFW activation inside chroot."
    echo "UFW rules are configured and ufw.service will activate firewall on first boot."
    return 0
  fi

  kernel_release="$(uname -r)"
  if [[ ! -d "/lib/modules/$kernel_release" ]]; then
    echo "Skipping immediate UFW activation (running kernel modules '$kernel_release' not present in target root)."
    echo "UFW rules are configured and ufw.service will activate firewall on first boot."
    return 0
  fi

  if ! sudo ufw --force enable; then
    echo "Warning: UFW could not be enabled during install."
    echo "ufw.service is enabled and will retry activation on first boot."
  fi
}

configure_samba() {
  local conf="/etc/samba/smb.conf"
  if [[ -f "$conf" ]]; then
    echo "smb.conf already exists, skipping."
    return 0
  fi
  echo "Writing minimal smb.conf..."
  sudo mkdir -p /etc/samba
  sudo tee "$conf" >/dev/null <<'EOF'
[global]
    workgroup = WORKGROUP
    server string = Samba Server
    server role = standalone server
    security = user
    passdb backend = tdbsam
    log file = /var/log/samba/%m.log
    max log size = 50
    include = registry
EOF
}

configure_host_collectors() {
  local src_dir="$1"
  if [[ -z "$src_dir" ]]; then
    echo "No host collector scripts for this mode, skipping."
    return 0
  fi
  if [[ ! -d "$src_dir" ]]; then
    echo "ERROR: Host collectors dir not found: $src_dir"
    return 1
  fi
  echo "Installing host collector scripts and systemd units..."
  # SATA drive temperatures (khione-temps) come from the drivetemp module.
  echo drivetemp | sudo tee /etc/modules-load.d/drivetemp.conf >/dev/null
  local f name
  for f in "$src_dir"/*; do
    [[ -f "$f" ]] || continue
    name="$(basename "$f")"
    case "$name" in
      *.service|*.timer|*.path)
        sudo install -Dm644 "$f" "/etc/systemd/system/$name"
        ;;
      *.hook)
        sudo install -Dm644 "$f" "/etc/pacman.d/hooks/$name"
        ;;
      *)
        sudo install -Dm755 "$f" "/usr/local/bin/$name"
        ;;
    esac
  done
  systemctl_live daemon-reload
}

configure_home_assistant() {
  local unit_source="$1"
  if [[ -z "$unit_source" ]]; then
    echo "No Home Assistant unit for this mode, skipping."
    return 0
  fi
  if [[ ! -f "$unit_source" ]]; then
    echo "ERROR: Home Assistant unit not found: $unit_source"
    return 1
  fi
  echo "Installing Home Assistant container unit..."
  # All HA state (account, devices, automations, history DB) lives here;
  # the container itself is disposable. 700, not 755: the HA container
  # runs as root internally (confirmed live, no -u on docker run), so
  # root-only access doesn't affect it at all, but 755 let ANY local
  # account read secrets.yaml, configuration.yaml, and the full state DB
  # -- confirmed live, back when the server ran Plex, that its `plex`
  # user (then the one account exposed to the internet) could read all
  # of it. A directory's
  # own mode gates traversal into everything beneath it, so this one line
  # covers every subdirectory created below regardless of their own mode.
  sudo install -d -m700 /var/lib/hass
  sudo install -Dm644 "$unit_source" /etc/systemd/system/home-assistant.service
  # Stable /dev/zigbee symlink for the ZHA dongle passthrough (see the
  # unit's ExecStart); trigger so an already-plugged dongle gets the link.
  sudo install -Dm644 "$(dirname "$unit_source")/hass-zigbee.rules" \
    /etc/udev/rules.d/99-hass-zigbee.rules
  sudo udevadm control --reload-rules
  sudo udevadm trigger --subsystem-match=tty
  systemctl_live daemon-reload
}

merge_ha_configuration_snippet() {
  local snippet_file="$1"
  local target_file="$2"
  local marker_begin="# --- khione-ha-dashboard:begin (managed by the Khione installer, do not edit between markers) ---"
  local marker_end="# --- khione-ha-dashboard:end ---"

  if [[ ! -f "$target_file" ]]; then
    echo "No existing HA configuration.yaml — seeding a fresh one."
    printf 'default_config:\n' | sudo tee "$target_file" >/dev/null
  fi

  # Always strip-then-reapply rather than skip-if-present: this function
  # gets called again whenever configuration-snippet.yaml's content
  # changes (not just on first install), so it must be safe to re-run
  # with different content, not just idempotent against identical
  # content. Handles stripping MULTIPLE existing blocks defensively, in
  # case an earlier version of this function (or a manual patch) ever
  # left more than one behind.
  local stripped
  stripped="$(sudo awk -v b="$marker_begin" -v e="$marker_end" '
    $0 == b { skip=1; next }
    $0 == e { skip=0; next }
    !skip { print }
  ' "$target_file")"

  {
    printf '%s\n' "$stripped"
    echo ""
    echo "$marker_begin"
    cat "$snippet_file"
    echo "$marker_end"
  } | sudo tee "$target_file" >/dev/null
}

configure_home_assistant_dashboard() {
  local dashboard_dir="$1"
  if [[ -z "$dashboard_dir" ]]; then
    echo "No HA dashboard assets for this mode, skipping."
    return 0
  fi
  if [[ ! -d "$dashboard_dir" ]]; then
    echo "ERROR: HA dashboard assets dir not found: $dashboard_dir"
    return 1
  fi
  if [[ ! -f "$dashboard_dir/configuration-snippet.yaml" ]]; then
    echo "ERROR: HA dashboard configuration snippet not found: $dashboard_dir/configuration-snippet.yaml"
    return 1
  fi
  echo "Installing Home Assistant dashboard assets..."

  # The khione-system/-disks/-temps/ha-rss collector scripts (installed by
  # configure_host_collectors, run as root) write here; the HA container
  # only ever reads this directory.
  sudo install -d -m755 /var/lib/hass/snapshots
  sudo install -d -m755 /var/lib/hass/themes
  sudo install -d -m755 /var/lib/hass/triggers
  [[ -f /var/lib/hass/snapshots/khione_actions.json ]] || echo '{"action": null}' | sudo tee /var/lib/hass/snapshots/khione_actions.json >/dev/null

  sudo install -Dm644 "$dashboard_dir/khione-theme.yaml" /var/lib/hass/themes/khione.yaml

  # Each version of the panels gets its own folder, named after a hash of
  # the panel files, and configuration.yaml points at that folder. HA serves
  # /local/ with a 31-day Cache-Control, and its service worker re-serves
  # its own cached copy on top, so reusing one URL kept browsers on the old
  # panels for weeks after an update (confirmed live: the dashboard still
  # showed Plex after a hard refresh). A new URL per version gets past both
  # caches, and the panels' relative imports (./_tokens.js) stay inside it.
  local panels_root=/var/lib/hass/www/panels
  local panels_version panel_file panel_name
  panels_version="$(cd "$dashboard_dir/panels" && sha256sum -- *.js | sha256sum | cut -c1-12)"
  sudo install -d -m755 "$panels_root/$panels_version"
  for panel_file in "$dashboard_dir"/panels/*.js; do
    [[ -f "$panel_file" ]] || continue
    panel_name="$(basename "$panel_file")"
    sudo install -Dm644 "$panel_file" "$panels_root/$panels_version/$panel_name"
  done
  # Older versions, and the flat files from before versioning, go.
  sudo find "$panels_root" -mindepth 1 -maxdepth 1 ! -name "$panels_version" -exec rm -rf -- {} +

  sudo install -d -m755 /var/lib/hass/pyscript
  if [[ -f "$dashboard_dir/khione_meals.py" ]]; then
    sudo install -Dm644 "$dashboard_dir/khione_meals.py" /var/lib/hass/pyscript/khione_meals.py
  fi
  if [[ -f "$dashboard_dir/khione_todo.py" ]]; then
    sudo install -Dm644 "$dashboard_dir/khione_todo.py" /var/lib/hass/pyscript/khione_todo.py
  fi

  local rendered_snippet
  rendered_snippet="$(mktemp)"
  sed "s|@KHIONE_PANELS_VERSION@|$panels_version|g" \
    "$dashboard_dir/configuration-snippet.yaml" > "$rendered_snippet"
  merge_ha_configuration_snippet "$rendered_snippet" /var/lib/hass/configuration.yaml
  rm -f "$rendered_snippet"
}

# ---------------------------------------------------------------------
# Jellyfin runs as its own `jellyfin` user, which only sees media it has
# group access to. Library folders (e.g. Samba shares made in Cockpit,
# owned by the user) go in the shared `media` group -- first-boot.md has
# the one-time chgrp for them.
# ---------------------------------------------------------------------
configure_jellyfin() {
  local arch_user="$1"
  if ! pacman -Q jellyfin-server &>/dev/null; then
    echo "jellyfin-server not installed, skipping."
    return 0
  fi
  echo "Configuring Jellyfin media access..."
  sudo groupadd -f media
  sudo usermod -aG media jellyfin
  sudo usermod -aG media "$arch_user"
  # Exists before first boot, so AIDE's initial database and auditd's
  # FIM_EXTRA_WATCH both cover a real directory from the start.
  sudo install -d -m750 -o jellyfin -g jellyfin /var/lib/jellyfin/plugins
}

# khione_setup.py: the prompts, Jellyfin sign-in and AIDE step that the
# Server's interactive setup commands (khione-jellyfin-plugins,
# khione-arr-setup) share. They import it from /usr/local/lib/khione.
configure_setup_lib() {
  local lib_file="$1"
  if [[ -z "$lib_file" ]]; then
    echo "No setup command library for this mode, skipping."
    return 0
  fi
  echo "Installing the setup commands' shared library..."
  sudo install -Dm644 "$lib_file" /usr/local/lib/khione/khione_setup.py
}

# khione-jellyfin-plugins: installs and sets up Trakt, TheTVDB, AniList,
# Ani-Sync (MyAnimeList) and Intro Skipper. It can't run here: it signs in
# with the admin account the setup wizard creates on first boot, so this
# only installs the command and first-boot.md says when to run it.
configure_jellyfin_plugins_tool() {
  local tool_file="$1"
  if [[ -z "$tool_file" ]]; then
    echo "No Jellyfin plugins command for this mode, skipping."
    return 0
  fi
  if ! pacman -Q jellyfin-server &>/dev/null; then
    echo "jellyfin-server not installed, skipping the Jellyfin plugins command."
    return 0
  fi
  echo "Installing khione-jellyfin-plugins..."
  sudo install -Dm755 "$tool_file" /usr/local/bin/khione-jellyfin-plugins

  # Same Terminal=true KRunner-launchable pattern as khione-setup-backup.desktop.
  sudo tee /usr/share/applications/khione-jellyfin-plugins.desktop >/dev/null <<'EOF'
[Desktop Entry]
Type=Application
Name=Set Up Jellyfin Plugins
Comment=Add Trakt and MyAnimeList sync, Skip Intro buttons and anime metadata to Jellyfin
Icon=preferences-plugin
Exec=/usr/local/bin/khione-jellyfin-plugins
Terminal=true
Categories=System;
EOF
}

# The Server's start page: darkhttpd serves /usr/share/khione-home on port
# 80, to the home network and the VPN only (FIREWALL_RULES_LAN). A
# one-minute timer checks which services answer and writes the page's
# status file to /run/khione-home. The page is the list of services: a new
# row in its index.html is all it takes to add one.
configure_landing_page() {
  local page_dir="$1"
  local fonts_dir="$2"
  local user="$3"
  if [[ -z "$page_dir" ]]; then
    echo "No landing page for this mode, skipping."
    return 0
  fi
  if [[ ! -f "$page_dir/index.html" ]]; then
    echo "ERROR: landing page not found: $page_dir/index.html"
    return 1
  fi
  echo "Installing the start page..."

  local dest=/usr/share/khione-home
  sudo install -d -m755 "$dest" "$dest/fonts" "$dest/status"
  sudo install -m644 "$page_dir"/{home.css,home.js,server-badge.png} "$dest/"
  sudo install -m644 "$fonts_dir"/{JetBrainsMono-Regular.subset.woff2,JetBrainsMono-Bold.subset.woff2,OFL.txt} "$dest/fonts/"
  # @USER@ first: "@USER@@@HOSTNAME@" has to come out as user@hostname.
  local host
  host="$(head -n1 /etc/hostname 2>/dev/null | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"
  sed -e "s/@USER@/$user/g" -e "s/@HOSTNAME@/${host:-khione-svr}/g" "$page_dir/index.html" |
    sudo install -m644 /dev/stdin "$dest/index.html"

  sudo install -Dm755 "$page_dir/khione-home-status" /usr/local/bin/khione-home-status
  sudo install -m644 "$page_dir"/{khione-home.service,khione-home-status.service,khione-home-status.timer} /etc/systemd/system/
  sudo install -Dm644 "$page_dir/khione-home.sysusers" /etc/sysusers.d/khione-home.conf
  sudo install -Dm644 "$page_dir/khione-home.tmpfiles" /etc/tmpfiles.d/khione-home.conf
  sudo systemd-sysusers /etc/sysusers.d/khione-home.conf
  # /run belongs to the running system, and at boot this happens by itself.
  in_chroot || sudo systemd-tmpfiles --create /etc/tmpfiles.d/khione-home.conf
  systemctl_live daemon-reload
}

# Khione Mocha theme for Jellyfin's web client. The recolour engine is
# the Steam theme's generate.py, so both themes map colours identically.
# Runs once here; the pacman hook re-runs it after every jellyfin-web,
# jellyfin-server or .NET runtime update, then restarts Jellyfin. Run
# as root, the generator drops to the jellyfin user itself.
configure_jellyfin_theme() {
  local theme_dir="$1"
  local engine_file="$2"
  if [[ -z "$theme_dir" ]]; then
    echo "No Jellyfin theme for this mode, skipping."
    return 0
  fi
  if ! pacman -Q jellyfin-web &>/dev/null; then
    echo "jellyfin-web not installed, skipping the Jellyfin theme."
    return 0
  fi
  if [[ ! -f "$engine_file" ]]; then
    echo "WARNING: recolour engine missing ($engine_file), skipping the Jellyfin theme."
    return 0
  fi
  echo "Installing the Khione Mocha theme for Jellyfin..."
  local lib=/usr/local/lib/khione
  sudo install -Dm644 "$engine_file" "$lib/mocha_recolor.py"
  sudo install -Dm644 "$theme_dir/base.css" "$lib/jellyfin-theme/base.css"
  local f
  for f in "$theme_dir"/fonts/*; do
    sudo install -Dm644 "$f" "$lib/jellyfin-theme/fonts/$(basename "$f")"
  done
  sudo install -Dm755 "$theme_dir/khione-jellyfin-theme" /usr/local/bin/khione-jellyfin-theme
  sudo install -Dm644 "$theme_dir/khione-jellyfin-theme.hook" \
    /etc/pacman.d/hooks/khione-jellyfin-theme.hook
  # Jellyfin isn't running yet (chroot), so writing branding.xml is
  # enough: it's read on first start.
  if ! sudo /usr/local/bin/khione-jellyfin-theme; then
    echo "WARNING: Jellyfin theme generation failed; Jellyfin keeps its default look."
    echo "         Re-run after first boot: sudo khione-jellyfin-theme && sudo systemctl restart jellyfin"
  fi
}

# ---------------------------------------------------------------------
# Immich (self-hosted photo/video backup), via docker compose -- the
# official images run multiple interdependent containers (server, ML,
# valkey, postgres), unlike Home Assistant's single `docker run`, so
# this manages it with `docker compose` instead of hand-rolling that.
#
# /var/lib/immich is 700 root:root, not 755: confirmed live (same
# finding as /var/lib/hass this project hit before) that every Immich
# container image runs as root internally with no -u override, so
# root-only access doesn't affect them at all, while 755 would let
# any other local account (e.g. a service account for an
# internet-facing app) read the photo library and Postgres data.
#
# DB_PASSWORD is generated once into .env and never touched again --
# Postgres bakes it into its data dir on first init, so regenerating it
# on a later re-run of this installer would lock the existing database
# out of its own data. IMMICH_VERSION is deliberately left unset so the
# compose file's own `${IMMICH_VERSION:-release}` fallback applies,
# tracking the latest stable image rather than pinning a version, as
# home-assistant.service's `:stable` tag does. Unlike HA, Immich updates
# itself: khione-containers-update pulls new images nightly and restarts
# immich.service when one changed.
#
# Needs a working Docker bridge network (immich-server <-> redis <->
# postgres all talk over it) -- unlike every other container in this
# project, which uses --network=host specifically to avoid needing one.
# Confirmed live: a kernel upgrade whose module directory had already
# been pruned by this project's own daily update timer, with no reboot
# yet, broke bridge networking entirely (the `veth` module for the
# *running* kernel no longer existed on disk) until the next reboot.
# If Immich ever fails to start with a "failed to create endpoint ...
# operation not supported" error, suspect a pending-reboot kernel
# mismatch first: `uname -r` vs `ls /lib/modules/`.
# ---------------------------------------------------------------------
configure_immich() {
  local compose_dir="$1"
  if [[ -z "$compose_dir" ]]; then
    echo "No Immich compose assets for this mode, skipping."
    return 0
  fi
  if [[ ! -f "$compose_dir/docker-compose.yml" ]]; then
    echo "ERROR: Immich docker-compose.yml not found: $compose_dir/docker-compose.yml"
    return 1
  fi
  echo "Installing Immich (docker compose)..."

  sudo install -d -m700 /var/lib/immich /var/lib/immich/library /var/lib/immich/postgres
  sudo install -d -m755 /etc/immich
  sudo install -Dm644 "$compose_dir/docker-compose.yml" /etc/immich/docker-compose.yml

  if [[ ! -f /etc/immich/.env ]]; then
    echo "Generating /etc/immich/.env (one-time -- the DB password inside"
    echo "is baked into Postgres's data dir on first start, never rotated"
    echo "by a later re-run of this installer)..."
    local db_password
    # Immich requires the password to be plain A-Za-z0-9, no exceptions.
    db_password="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 32)"
    {
      echo "# Managed by this repo's installer -- see payload/common/lib/common.sh"
      echo "UPLOAD_LOCATION=/var/lib/immich/library"
      echo "DB_DATA_LOCATION=/var/lib/immich/postgres"
      echo "TZ=$(system_timezone)"
      echo "DB_USERNAME=postgres"
      echo "DB_DATABASE_NAME=immich"
      printf 'DB_PASSWORD=%s\n' "$db_password"
    } | sudo tee /etc/immich/.env >/dev/null
    sudo chmod 600 /etc/immich/.env
  fi

  sudo tee /etc/systemd/system/immich.service >/dev/null <<'EOF'
[Unit]
Description=Immich (containerised, via docker compose)
Wants=network-online.target
After=network-online.target docker.service
Requires=docker.service

[Service]
Restart=always
RestartSec=10
# First-ever start pulls 4 images (~2-3GB combined); later starts skip
# straight to `up` since docker compose only pulls what's missing.
TimeoutStartSec=900
WorkingDirectory=/etc/immich
# Updated nightly by khione-containers-update.timer. To hold Immich on
# one version, set IMMICH_VERSION=vX.Y.Z in /etc/immich/.env.
ExecStart=/usr/bin/docker compose up --remove-orphans
ExecStop=/usr/bin/docker compose down

[Install]
WantedBy=multi-user.target
EOF
  systemctl_live daemon-reload
}

# ---------------------------------------------------------------------
# Docker publishes container ports through its own iptables chains, so
# ufw's LAN-only rules never see that traffic. Confirmed live with Immich:
# Docker's DOCKER chain ACCEPTs forwarded traffic from 0.0.0.0/0, and
# DOCKER-USER -- the chain Docker leaves for user rules, checked before
# its own -- ships empty, so a published port is reachable from the
# internet whatever ufw says. This sends every Docker-published web port
# (ports_array) through one chain that lets in the LAN, WireGuard devices
# and containers talking to each other (they arrive on Docker's bridges:
# Sonarr reaches qBittorrent on 8090 that way), and drops the rest.
# Docker recreates DOCKER-USER on every boot, so a oneshot service
# re-applies it. Replaces khione-immich-docker-user-lockdown, which
# covered Immich's 2283 only.
# ---------------------------------------------------------------------
configure_docker_port_lockdown() {
  local -n lockdown_ports="$1"
  if ((${#lockdown_ports[@]} == 0)); then
    echo "No Docker-published ports for this mode, skipping the DOCKER-USER lockdown."
    return 0
  fi
  local ports
  ports="$(IFS=,; echo "${lockdown_ports[*]}")"
  echo "Keeping Docker-published ports $ports to the LAN and VPN..."
  sudo install -Dm755 /dev/stdin /usr/local/bin/khione-docker-user-lockdown <<'EOF'
#!/bin/bash
# Usage: khione-docker-user-lockdown PORT[,PORT...]  (up to 15 ports)
set -euo pipefail
ports="$1"
iface="$(ip -4 route show default 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="dev") print $(i+1)}' | head -1)"
subnet="$(ip -4 route list scope link dev "$iface" 2>/dev/null | awk '{print $1; exit}')"
if [[ -z "$subnet" ]]; then
  echo "khione-docker-user-lockdown: couldn't detect a LAN subnet, not touching DOCKER-USER." >&2
  exit 1
fi
iptables -N KHIONE-DOCKER-LAN 2>/dev/null || iptables -F KHIONE-DOCKER-LAN
iptables -A KHIONE-DOCKER-LAN -i wg0 -j RETURN       # VPN devices: only known keys get in
iptables -A KHIONE-DOCKER-LAN -i docker0 -j RETURN   # containers talking to each other
iptables -A KHIONE-DOCKER-LAN -i br-+ -j RETURN  # (Docker names its networks br-<id>)
iptables -A KHIONE-DOCKER-LAN -s "$subnet" -j RETURN # the LAN
iptables -A KHIONE-DOCKER-LAN -j DROP
iptables -C DOCKER-USER -p tcp -m multiport --dports "$ports" -j KHIONE-DOCKER-LAN 2>/dev/null || \
  iptables -I DOCKER-USER -p tcp -m multiport --dports "$ports" -j KHIONE-DOCKER-LAN
# The Immich-only rule this replaced, if it's still loaded from before.
iptables -D DOCKER-USER ! -i wg0 -p tcp --dport 2283 ! -s "$subnet" -j DROP 2>/dev/null || true
EOF
  sudo tee /etc/systemd/system/khione-docker-user-lockdown.service >/dev/null <<EOF
[Unit]
Description=Keep Docker-published web ports to the LAN and VPN (DOCKER-USER, not ufw)
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
ExecStart=/usr/local/bin/khione-docker-user-lockdown $ports

[Install]
WantedBy=multi-user.target
EOF
  if [[ -f /etc/systemd/system/khione-immich-docker-user-lockdown.service ]]; then
    sudo systemctl disable --now khione-immich-docker-user-lockdown.service 2>/dev/null || true
    sudo rm -f /etc/systemd/system/khione-immich-docker-user-lockdown.service \
      /usr/local/bin/khione-immich-docker-user-lockdown
  fi
  systemctl_live daemon-reload
  sudo systemctl enable khione-docker-user-lockdown.service
  systemctl_live restart khione-docker-user-lockdown.service
}

# ---------------------------------------------------------------------
# The download apps: Sonarr, Radarr, Lidarr, Prowlarr, qBittorrent,
# Bazarr and Seerr, one docker compose stack behind Gluetun, the ProtonVPN
# kill switch (see the compose file's header). Same shape as
# configure_immich: compose file in /etc/arr, secrets in /etc/arr/.env,
# generated once and never regenerated (the apps keep the API keys in
# their databases), data in /var/lib/arr. Nothing is asked here. The
# stack can't start without a ProtonVPN key, so arr.service is installed
# but left off: khione-arr-setup ("Set Up Downloads" in KRunner) asks for
# the key and the media folders, starts it and wires the apps together.
#
# /var/lib/arr is 700 root, as /var/lib/immich is: other local accounts
# have no business reading the apps' databases or API keys. Each app's
# folder belongs to the PUID/PGID the linuxserver.io images drop to: the
# main user's, who also owns whatever an exFAT media drive holds.
# ---------------------------------------------------------------------
configure_arr() {
  local assets_dir="$1" arch_user="${2:-}"
  if [[ -z "$assets_dir" ]]; then
    echo "No download apps for this mode, skipping."
    return 0
  fi
  if [[ ! -f "$assets_dir/docker-compose.yml" ]]; then
    echo "ERROR: download apps' docker-compose.yml not found: $assets_dir/docker-compose.yml"
    return 1
  fi
  echo "Installing the download apps (docker compose, behind Gluetun)..."

  sudo install -d -m755 /etc/arr
  sudo install -Dm644 "$assets_dir/docker-compose.yml" /etc/arr/docker-compose.yml
  sudo install -m644 "$assets_dir/gluetun-port.sh" /etc/arr/gluetun-port.sh
  sudo install -m644 "$assets_dir/youtube-fixes.py" /etc/arr/youtube-fixes.py
  sudo install -m644 "$assets_dir/youtube_songs.py" /etc/arr/youtube_songs.py
  # The apps' Mocha colours, which the containers pick up at every start.
  sudo install -d -m755 /etc/arr/theme /etc/arr/theme/init
  sudo install -m644 "$assets_dir"/theme/{servarr.css,bazarr.css,qbittorrent.css,qbittorrent.py,seerr.mjs} /etc/arr/theme/
  sudo install -m755 "$assets_dir/theme/init/khione-theme.sh" /etc/arr/theme/init/

  if [[ ! -f /etc/arr/.env ]]; then
    echo "Generating /etc/arr/.env (one-time: the apps keep these API keys)..."
    local app
    {
      echo "# Managed by Khione: configure_arr (payload/common/lib/common.sh) writes this once,"
      echo "# and Set Up Downloads (khione-arr-setup) fills in the empty lines."
      echo "TZ=$(system_timezone)"
      echo "PUID=$(id -u "$arch_user")"
      echo "PGID=$(id -g "$arch_user")"
      echo "MEDIA_DIR="
      echo "WIREGUARD_PRIVATE_KEY="
      echo "SERVER_COUNTRIES="
      for app in SONARR RADARR LIDARR PROWLARR; do
        printf '%s_API_KEY=%s\n' "$app" "$(openssl rand -hex 16)"
      done
    } | sudo install -m600 /dev/stdin /etc/arr/.env
  fi

  # Gluetun's control server answers only these read-only questions, and
  # only with this key: the dashboard and Set Up Downloads ask them.
  if [[ ! -f /etc/arr/gluetun-auth.toml ]]; then
    {
      echo "# Who may ask Gluetun's control server (127.0.0.1:8000) what. Managed by Khione."
      echo "[[roles]]"
      echo 'name = "khione"'
      echo 'routes = ["GET /v1/vpn/status", "GET /v1/publicip/ip", "GET /v1/portforward"]'
      echo 'auth = "apikey"'
      printf 'apikey = "%s"\n' "$(openssl rand -hex 16)"
    } | sudo install -m600 /dev/stdin /etc/arr/gluetun-auth.toml
  fi

  # From the file rather than from the user: an older install keeps the ids it started with.
  local uid gid
  uid="$(sudo sed -n 's/^PUID=//p' /etc/arr/.env)"
  gid="$(sudo sed -n 's/^PGID=//p' /etc/arr/.env)"
  sudo install -d -m700 /var/lib/arr
  local dir
  for dir in qbittorrent prowlarr sonarr radarr lidarr bazarr seerr youtube; do
    sudo install -d -m700 -o "$uid" -g "$gid" "/var/lib/arr/$dir"
  done
  # Gluetun's port-forwarding command needs qBittorrent to skip its login
  # for localhost from the very first start. qBittorrent keeps its own
  # defaults for everything else; Set Up Downloads sets the rest.
  local qbt_conf=/var/lib/arr/qbittorrent/qBittorrent/qBittorrent.conf
  if [[ ! -f "$qbt_conf" ]]; then
    sudo install -d -m700 -o "$uid" -g "$gid" "$(dirname "$qbt_conf")"
    printf '[Preferences]\nWebUI\\LocalHostAuth=false\nWebUI\\Port=8090\n' |
      sudo install -m600 -o "$uid" -g "$gid" /dev/stdin "$qbt_conf"
  fi

  # Linux gives a UDP socket 208 KB for incoming packets, and qBittorrent overruns that at a few
  # MB/s. Each packet dropped makes whoever sent it slow down.
  sudo tee /etc/sysctl.d/90-khione-downloads.conf >/dev/null <<'EOF'
# khione: room for fast downloads. See configure_arr in payload/common/lib/common.sh.
net.core.rmem_default = 4194304
net.core.rmem_max = 16777216
net.core.wmem_default = 1048576
net.core.wmem_max = 16777216
net.core.netdev_max_backlog = 5000
EOF
  in_chroot || sudo sysctl -q -p /etc/sysctl.d/90-khione-downloads.conf

  sudo tee /etc/systemd/system/arr.service >/dev/null <<'EOF'
[Unit]
Description=Download apps behind the ProtonVPN kill switch (containerised, via docker compose)
Wants=network-online.target
After=network-online.target docker.service
Requires=docker.service

[Service]
Restart=always
RestartSec=10
# The first start pulls about 2GB of images; later starts go straight to `up`.
TimeoutStartSec=900
WorkingDirectory=/etc/arr
# Updated nightly by khione-containers-update.timer. Set Up Downloads
# enables this unit and adds RequiresMountsFor= for the media drive.
ExecStart=/usr/bin/docker compose up --remove-orphans
ExecStop=/usr/bin/docker compose down

[Install]
WantedBy=multi-user.target
EOF
  # Hands the apps the sites Prowlarr can't. It does nothing while they're off.
  sudo install -Dm755 "$assets_dir/khione-arr-sites" /usr/local/bin/khione-arr-sites
  sudo install -m644 "$assets_dir"/{khione-arr-sites.service,khione-arr-sites.timer} /etc/systemd/system/
  # Lidarr's searches go through this, so it finds artists whose names aren't in Latin letters.
  sudo install -Dm755 "$assets_dir/khione-lidarr-search" /usr/local/bin/khione-lidarr-search
  sudo install -m644 "$assets_dir/khione-lidarr-search.service" /etc/systemd/system/
  # Looks after the downloads kept on the system drive until they're complete. It runs inside
  # qBittorrent's container, so it's handed to python3 there rather than run from /usr/local/bin.
  sudo install -Dm644 "$assets_dir/khione-qbittorrent-tidy" /usr/local/lib/khione/khione-qbittorrent-tidy
  sudo install -m644 "$assets_dir"/{khione-qbittorrent-tidy.service,khione-qbittorrent-tidy.timer} /etc/systemd/system/
  # Imports what YouTube had from albums it didn't have in full. Run the same way, in its container.
  sudo install -Dm644 "$assets_dir/khione-youtube-import" /usr/local/lib/khione/khione-youtube-import
  sudo install -m644 "$assets_dir"/{khione-youtube-import.service,khione-youtube-import.timer} /etc/systemd/system/
  # Has Lidarr replace torrents nobody has the rest of any more.
  sudo install -Dm755 "$assets_dir/khione-stalled-music" /usr/local/bin/khione-stalled-music
  sudo install -m644 "$assets_dir"/{khione-stalled-music.service,khione-stalled-music.timer} /etc/systemd/system/
  systemctl_live daemon-reload

  # Sonarr, Radarr, Lidarr and Seerr reach Jellyfin, which runs on the
  # host, at the stack network's gateway. ufw drops that by default.
  if command -v ufw &>/dev/null; then
    sudo ufw allow from 172.31.73.0/24 to any port 8096 proto tcp comment 'download apps to Jellyfin'
    sudo ufw allow from 172.31.73.0/24 to any port 9697 proto tcp comment 'Lidarr to its search helper'
  fi

  if [[ -f "$assets_dir/khione-arr-setup" ]]; then
    sudo install -Dm755 "$assets_dir/khione-arr-setup" /usr/local/bin/khione-arr-setup
    # Same Terminal=true KRunner-launchable pattern as khione-jellyfin-plugins.desktop.
    sudo tee /usr/share/applications/khione-arr-setup.desktop >/dev/null <<'EOF'
[Desktop Entry]
Type=Application
Name=Set Up Downloads
Comment=Connect ProtonVPN and wire Sonarr, Radarr, Lidarr, Prowlarr, qBittorrent, Bazarr and Seerr together
Icon=folder-download
Exec=/usr/local/bin/khione-arr-setup
Terminal=true
Categories=System;
EOF
  fi
}

# ---------------------------------------------------------------------
# Off-site backup: restic -> rsync.net (a dedicated restic/Borg account,
# not a general-purpose cloud drive). Off-site-only per this project's
# decision -- no local second copy this pass. Secrets follow
# configure_immich()'s convention exactly: generated once into root-only
# files under /etc/khione-backup, never passed as a CLI arg (restic's own
# --password-file and -o sftp.command flags keep them out of `ps`), never
# regenerated on reinstall. The actual rsync.net account and SSH host-key
# trust step can't be automated -- khione-setup-backup (installed below)
# is the one-time interactive KRunner shortcut for that, mirroring
# khione-setup-ha-integrations's "generate locally, require one manual
# external step, prompt for what comes back" shape.
# ---------------------------------------------------------------------
configure_backup_restic() {
  local assets_dir="$1"
  if [[ -z "$assets_dir" ]]; then
    echo "No off-site backup assets for this mode, skipping."
    return 0
  fi
  if [[ ! -d "$assets_dir" ]]; then
    echo "ERROR: Off-site backup assets dir not found: $assets_dir"
    return 1
  fi
  echo "Installing off-site backup (restic + rsync.net)..."

  sudo install -d -m700 /etc/khione-backup
  sudo install -d -m755 /var/lib/khione-backup

  local f name
  for f in "$assets_dir"/*; do
    [[ -f "$f" ]] || continue
    name="$(basename "$f")"
    case "$name" in
      *.service | *.timer)
        sudo install -Dm644 "$f" "/etc/systemd/system/$name"
        ;;
      *)
        sudo install -Dm755 "$f" "/usr/local/bin/$name"
        ;;
    esac
  done

  # Same Terminal=true KRunner-launchable pattern as khione-setup-ha-integrations.desktop.
  sudo tee /usr/share/applications/khione-setup-backup.desktop >/dev/null <<'EOF'
[Desktop Entry]
Type=Application
Name=Set Up Off-Site Backup
Comment=Connect this server's restic backups to your rsync.net account
Icon=drive-harddisk
Exec=/usr/local/bin/khione-setup-backup
Terminal=true
Categories=System;
EOF

  # etckeeper gives /etc useful history for disaster recovery; folded in
  # here since it exists only in service of this feature (restic backs
  # up /etc as one of its sources).
  if command -v etckeeper &>/dev/null && [[ ! -d /etc/.git ]]; then
    echo "Initializing etckeeper (git history for /etc)..."
    sudo etckeeper init
    sudo git -C /etc config user.email "root@khione.local"
    sudo git -C /etc config user.name "etckeeper"
    sudo etckeeper commit "khione: initial etckeeper snapshot" || true
  fi

  systemctl_live daemon-reload
}

# ---------------------------------------------------------------------
# WireGuard VPN. The server's key is generated once and never regenerated on
# reinstall (same as configure_immich's secrets) -- every device's config
# depends on it. Devices, and the hostname they dial, are added afterwards
# with khione-vpn-add-device. Forwarding 51820/udp on the router can't be
# automated; first-boot.md covers it.
# ---------------------------------------------------------------------
configure_vpn() {
  local assets_dir="$1" subnet="$2"
  if [[ -z "$assets_dir" ]]; then
    echo "No VPN for this mode, skipping."
    return 0
  fi
  echo "Installing WireGuard VPN..."
  sudo install -Dm755 "$assets_dir/khione-vpn-add-device" /usr/local/bin/khione-vpn-add-device
  sudo install -m644 "$assets_dir/khione-ddns.service" "$assets_dir/khione-ddns.timer" /etc/systemd/system/

  if ! sudo test -f /etc/wireguard/wg0.conf; then
    printf '[Interface]\nAddress = %s.1/24\nListenPort = 51820\nPrivateKey = %s\n' "${subnet%.*}" "$(wg genkey)" |
      sudo install -Dm600 /dev/stdin /etc/wireguard/wg0.conf
  fi

  # Same Terminal=true KRunner-launchable pattern as khione-setup-backup.desktop.
  sudo tee /usr/share/applications/khione-vpn-add-device.desktop >/dev/null <<'EOF'
[Desktop Entry]
Type=Application
Name=Add VPN Device
Comment=Let a phone or laptop reach this server from anywhere
Icon=network-vpn
Exec=/usr/local/bin/khione-vpn-add-device
Terminal=true
Categories=System;
EOF
  systemctl_live daemon-reload
}

# ---------------------------------------------------------------------
# KRunner-launchable shortcut for the one manual step first-boot.md
# can't fully script: adding the Weather/System Monitor/Speedtest.net
# integrations. Shows up by name in KRunner (Alt+Space) via a plain
# .desktop entry -- no custom runner needed, the stock Application
# Launcher runner already surfaces any .desktop file here.
#
# khione-setup-ha-integrations adds them via HA's config_entries flow
# REST API -- the same API the frontend's own "+ Add Integration"
# button calls. Runs as the plain desktop user, no pkexec: it only
# talks to HA over localhost:8123. Needs one long-lived access token,
# pasted once (profile -> Security -> Long-Lived Access Tokens in the
# HA UI) -- minting that token needs an already-logged-in HA session,
# so it's the one piece of this that has to stay a human step. Renaming
# the weather entity to weather.home and enabling the two disabled-by-
# default System Monitor sensors are still a couple of manual clicks
# after this runs: entity-registry changes go through HA's websocket
# API, not the plain REST surface this script uses, and confirming a
# websocket client's exact command shape isn't worth it for two
# checkbox clicks. See first-boot.md for those.
#
# There used to be a second shortcut here for installing HACS. Removed
# 2026-11-28, confirmed live on Khione-SVR: HA 2026.11 folded HACS into
# core as a built-in "Marketplace" integration and now refuses to let
# HACS install itself as a custom integration at all ("HACS does not
# work on Home Assistant 2026.11 and newer... replaced by the native
# Marketplace integration"). Every future install pulls
# home-assistant:stable, which only ever means 2026.11+ from here on,
# so that shortcut could never work again -- pyscript (what it existed
# for) is just Settings -> Marketplace -> Discover -> search "pyscript"
# -> Install now, no separate HACS step or GitHub device-code at all.
# ---------------------------------------------------------------------
configure_ha_desktop_shortcuts() {
  local dashboard_dir="$1"
  if [[ -z "$dashboard_dir" ]]; then
    echo "No HA dashboard for this mode, skipping the HA setup shortcuts."
    return 0
  fi
  echo "Installing the KRunner shortcut for HA integration setup..."

  sudo install -Dm755 /dev/stdin /usr/local/bin/khione-setup-ha-integrations <<'EOF'
#!/bin/bash
set -uo pipefail
# Same reasoning as khione-install-hacs: this runs inside a Terminal=true
# desktop launch, so the EXIT trap guarantees there's always a pause (and
# the output above it to actually read) before the window can close.
trap 'echo; read -r -p "Press Enter to close: " _ || true' EXIT

token="$(kdialog --title "Khione: Finish HA setup" --password "Paste a Home Assistant long-lived access token.\n\nCreate one in HA: your profile (bottom-left) -> Security -> Long-Lived Access Tokens -> Create Token.")"
if [[ -z "${token:-}" ]]; then
  exit 0
fi

# Deliberately plain `curl -s`, not `-f`: `-f` discards the response body on
# any non-2xx status, which was hiding exactly the error text that would
# explain a failure (401, a rejected handler, a "form" step wanting real
# data instead of the empty confirm below, ...).
add_integration() {
  local handler="$1" confirm_data="${2:-{\}}" resp flow_id resp2 flow_type
  resp="$(curl -s -H "Authorization: Bearer $token" -H "Content-Type: application/json" \
    -X POST -d "{\"handler\": \"$handler\"}" http://localhost:8123/api/config/config_entries/flow)"
  flow_id="$(echo "$resp" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("flow_id",""))' 2>/dev/null)"
  if [[ -z "$flow_id" ]]; then
    echo "$handler -- could not start its setup. Response:"
    echo "  $resp"
    return 0
  fi
  resp2="$(curl -s -H "Authorization: Bearer $token" -H "Content-Type: application/json" \
    -X POST -d "$confirm_data" "http://localhost:8123/api/config/config_entries/flow/$flow_id")"
  flow_type="$(echo "$resp2" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("type",""))' 2>/dev/null)"
  if [[ "$flow_type" == "create_entry" ]]; then
    echo "$handler -- added."
  else
    echo "$handler -- started but didn't finish (probably needs real form data, not an empty confirm). Response:"
    echo "  $resp2"
  fi
}

# Met.no's confirm step wants real location data, not an empty {} --
# confirmed live (2026-11-28): {"errors":{"location":"required key not
# provided","elevation":"required key not provided"}}. HA already has this
# instance's home location from onboarding -- /api/config is a stable,
# documented REST endpoint that returns it, so pulling from there instead
# of asking the user (or guessing coordinates) for data HA already has.
home_cfg="$(curl -s -H "Authorization: Bearer $token" http://localhost:8123/api/config)"
met_data="$(echo "$home_cfg" | python3 -c '
import json, sys
c = json.load(sys.stdin)
print(json.dumps({
    "location": {"latitude": c["latitude"], "longitude": c["longitude"]},
    "elevation": c["elevation"],
}))
' 2>/dev/null)"
if [[ -z "$met_data" ]]; then
  echo "met -- could not read this instance's location from /api/config, skipping. Response:"
  echo "  $home_cfg"
else
  add_integration met "$met_data"
fi
add_integration systemmonitor
add_integration speedtestdotnet

echo
echo "Two manual bits left (Settings -> Entities in HA, for whichever of"
echo "the above actually got added):"
echo " - rename the weather entity (added as something like weather.forecast_home) to weather.home"
echo " - enable sensor.system_monitor_processor_use and"
echo "   sensor.system_monitor_memory_usage (they start disabled)"
EOF

  sudo tee /usr/share/applications/khione-setup-ha-integrations.desktop >/dev/null <<'EOF'
[Desktop Entry]
Type=Application
Name=Finish Home Assistant integrations
Comment=Add the Weather, System Monitor, and Speedtest.net integrations
Icon=preferences-system-network
Exec=/usr/local/bin/khione-setup-ha-integrations
Terminal=true
Categories=System;
EOF
}

configure_greetd() {
  local session_cmd="${1:-/usr/bin/startplasma-wayland}"
  echo "Configuring greetd..."
  sudo tee /etc/greetd/config.toml >/dev/null <<EOF
[terminal]
vt = 1

[default_session]
command = "tuigreet --remember --remember-session --time --time-format '%Y-%m-%d %H:%M:%S' --width 80 --container-padding 2 --greeting 'Please enter your password.' --cmd $session_cmd"
EOF
}

configure_pam_kwallet() {
  echo "Configuring PAM..."
  sudo tee /etc/pam.d/greetd >/dev/null <<'EOF'
#%PAM-1.0
auth       required     pam_securetty.so
auth       requisite    pam_nologin.so
auth       include      system-local-login
auth       optional     pam_kwallet5.so
account    include      system-local-login
session    include      system-local-login
session    optional     pam_kwallet5.so auto_start force_run
EOF

  sudo tee /etc/pam.d/login >/dev/null <<'EOF'
auth            optional        pam_kwallet5.so
session         optional        pam_kwallet5.so auto_start force_run
EOF
}

configure_pam() {
  echo "Configuring PAM..."
  sudo tee /etc/pam.d/greetd >/dev/null <<'EOF'
#%PAM-1.0
auth       required     pam_securetty.so
auth       requisite    pam_nologin.so
auth       include      system-local-login
auth       optional     pam_gnome_keyring.so
account    include      system-local-login
session    include      system-local-login
session    optional     pam_gnome_keyring.so auto_start
EOF

  sudo tee /etc/pam.d/login >/dev/null <<'EOF'
auth            optional        pam_gnome_keyring.so
session         optional        pam_gnome_keyring.so auto_start
EOF
}

set_wallet_enabled() {
  local arch_user="$1"
  sudo -u "$arch_user" kwriteconfig6 --file kdeglobals --group KDE --key WalletEnabled true
}

install_cursor_theme() {
  local arch_user="$1"
  local archive="$2"
  local archive_type="$3" # "gz" or "xz"

  echo "Installing cursor theme..."
  if [ ! -f "$archive" ]; then
    echo "Missing: $archive"
    exit 1
  fi
  sudo -u "$arch_user" mkdir -p "$USER_ICONS"

  case "$archive_type" in
    gz) sudo -u "$arch_user" tar -xzf "$archive" -C "$USER_ICONS" ;;
    xz) sudo -u "$arch_user" tar -xJf "$archive" -C "$USER_ICONS" ;;
    *)
      echo "Unknown cursor archive type: $archive_type"
      exit 1
      ;;
  esac
}

apply_dotfiles() {
  local arch_user="$1"
  local src="$2"

  echo "Applying dotfiles..."
  if [ ! -d "$src" ]; then
    echo "Missing dotfiles dir: $src"
    exit 1
  fi

  sudo -u "$arch_user" mkdir -p "$USER_CONFIG" "$USER_LOCAL"

  if [ -d "$src/config" ]; then
    # Copy every app dir under config/ as-is, so adding a new one to the
    # dotfiles tree is enough to ship it — no code change needed here.
    shopt -s nullglob dotglob
    local -a config_entries=("$src/config/"*)
    shopt -u nullglob dotglob
    if [ "${#config_entries[@]}" -gt 0 ]; then
      sudo -u "$arch_user" cp -r "${config_entries[@]}" "$USER_CONFIG/"
    fi
  fi

  if [ -d "$src/local" ]; then
    # Avoid failing when local/ exists but is empty.
    shopt -s nullglob dotglob
    local -a local_entries=("$src/local/"*)
    shopt -u nullglob dotglob
    if [ "${#local_entries[@]}" -gt 0 ]; then
      sudo -u "$arch_user" cp -r "${local_entries[@]}" "$USER_LOCAL/"
    fi
  fi

  if [ -d "$src/themes" ]; then
    # ~/.themes: GTK/window-manager themes (e.g. xfwm4 borders) that don't
    # live under .config or .local.
    shopt -s nullglob dotglob
    local -a theme_entries=("$src/themes/"*)
    shopt -u nullglob dotglob
    if [ "${#theme_entries[@]}" -gt 0 ]; then
      sudo -u "$arch_user" mkdir -p "$USER_HOME/.themes"
      sudo -u "$arch_user" cp -r "${theme_entries[@]}" "$USER_HOME/.themes/"
    fi
  fi
}

# The parts of the dotfiles that depend on the machine: Blender keeps full paths in its binary
# settings, and OBS is set to record with the graphics chip through VA-API, which only the AMD
# and Intel drivers here offer.
fit_dotfiles() {
  local arch_user="$1" config="$2" home="$3"
  local pref profile="$config/obs-studio/basic/profiles/Untitled/basic.ini"
  for pref in "$config"/blender/*/config/userpref.blend; do
    [[ -f "$pref" ]] || continue
    sudo -u "$arch_user" python3 -I - "$pref" "$home" <<'PY'
import re, sys
path, home = sys.argv[1], sys.argv[2].encode()
with open(path, "rb") as f:
    data = f.read()
# Each path sits in a field of a fixed size, filled up with zeros.
def fill(field):
    new = home + field[1]
    return new.ljust(len(field[0]), b"\0") if len(new) < len(field[0]) else field[0]
with open(path, "wb") as f:
    f.write(re.sub(rb"@HOME@([^\0]*)\0+", fill, data))
PY
  done
  if [[ -f "$profile" ]] && ! gpu_driver_packages 2>/dev/null | grep -qE '^(vulkan-radeon|vulkan-intel)$'; then
    sudo -u "$arch_user" sed -i 's/^RecEncoder=ffmpeg_vaapi_tex$/RecEncoder=obs_x264/' "$profile"
  fi
}

install_rootfs_files() {
  local src_dir="$1"
  if [[ -z "$src_dir" ]]; then
    echo "No rootfs overlay for this mode, skipping."
    return 0
  fi
  if [[ ! -d "$src_dir" ]]; then
    echo "ERROR: rootfs overlay dir not found: $src_dir"
    return 1
  fi
  echo "Installing system files from rootfs overlay..."
  # cp without -a, so the files end up owned by root regardless of how
  # they're checked out of git.
  sudo cp -r "$src_dir/." /
}

install_icon_theme() {
  local archive="$1"
  if [[ -z "$archive" ]]; then
    echo "No icon theme for this mode, skipping."
    return 0
  fi
  if [[ ! -f "$archive" ]]; then
    echo "ERROR: icon theme archive not found: $archive"
    return 1
  fi
  echo "Installing icon theme..."
  sudo mkdir -p /usr/share/icons
  sudo tar -xzf "$archive" -C /usr/share/icons/
}

configure_cursor_theme() {
  local theme_name="$1"
  local size="$2"
  if [[ -z "$theme_name" ]]; then
    echo "No cursor theme for this mode, skipping."
    return 0
  fi

  echo "Configuring system-wide cursor theme..."

  # The "default" icon theme is what libXcursor falls back to for any app
  # with no per-user override -- GTK, Qt, and plain Xlib clients (kitty
  # included) alike. Setting Gtk/CursorThemeName in xsettings only reaches
  # GTK apps that subscribe to XSETTINGS; kitty doesn't.
  sudo mkdir -p /usr/share/icons/default
  sudo tee /usr/share/icons/default/index.theme >/dev/null <<EOF
[Icon Theme]
Inherits=$theme_name
EOF

  # /etc/environment is read by pam_env for every login session (greetd
  # included), so XCURSOR_THEME/XCURSOR_SIZE reach every app via libXcursor
  # itself, system-wide for every user, without relying on the desktop
  # environment or a per-user .Xresources to set them.
  sudo touch /etc/environment
  sudo sed -i '/^XCURSOR_THEME=/d; /^XCURSOR_SIZE=/d' /etc/environment
  printf 'XCURSOR_THEME=%s\nXCURSOR_SIZE=%s\n' "$theme_name" "$size" | sudo tee -a /etc/environment >/dev/null
}

install_kitty_translucency_fix() {
  local arch_user="$1"
  local src_dir="$2"
  if [[ -z "$src_dir" ]]; then
    echo "No kitty translucency fix for this mode, skipping."
    return 0
  fi
  if [[ ! -d "$src_dir" ]]; then
    echo "ERROR: kitty translucency fix dir not found: $src_dir"
    return 1
  fi

  local f
  for f in /usr/bin/kitty \
           /usr/share/applications/kitty.desktop \
           /usr/share/applications/kitty-open.desktop \
           /usr/share/xfce4/helpers/kitty.desktop; do
    if [[ ! -e "$f" ]]; then
      echo "Kitty translucency fix skipped: missing $f"
      return 0
    fi
  done

  # kitty asks GLX for a framebuffer config that is transparent AND
  # sRGB-capable. On GPUs/VMs whose GLX advertises the sRGB extensions but
  # has zero sRGB-capable configs (e.g. software-rendered llvmpipe, no
  # glamor — the VBoxVGA adapter this rice was captured on), nothing
  # matches and kitty silently falls back to a 24-bit, alpha-less visual,
  # so background_opacity has nothing for picom to blend. This LD_PRELOAD
  # shim hides those two extension names from kitty only, so it picks a
  # 32-bit ARGB config instead. See kitty-alpha.c for the full story.
  echo "Installing kitty translucency fix..."

  local user_home="/home/$arch_user"
  local lib="$user_home/.local/lib/kitty-alpha"
  local apps="$user_home/.local/share/applications"
  local helpers="$user_home/.local/share/xfce4/helpers"

  sudo -u "$arch_user" mkdir -p "$lib" "$apps" "$helpers"
  sudo -u "$arch_user" cp "$src_dir/kitty-alpha.c" "$lib/kitty-alpha.c"
  sudo -u "$arch_user" cp "$src_dir/kitty" "$lib/kitty"
  sudo -u "$arch_user" chmod 644 "$lib/kitty-alpha.c"
  sudo -u "$arch_user" chmod 755 "$lib/kitty"

  if command -v gcc >/dev/null 2>&1; then
    # Prints one harmless -Wnonnull-compare warning.
    sudo -u "$arch_user" gcc -shared -fPIC -O2 -Wall \
      -o "$lib/kitty-alpha.so" "$lib/kitty-alpha.c" -ldl
  else
    echo "gcc not found, using the prebuilt kitty-alpha.so (x86_64, glibc >= 2.34)"
    sudo -u "$arch_user" cp "$src_dir/kitty-alpha.so" "$lib/kitty-alpha.so"
    sudo -u "$arch_user" chmod 755 "$lib/kitty-alpha.so"
  fi

  # .desktop files can't expand ~ or $HOME, so the absolute path to the
  # wrapper has to be baked in here rather than shipped as a static file.
  sed "s|^Exec=kitty|Exec=$lib/kitty|; s|^TryExec=kitty|TryExec=$lib/kitty|" \
    /usr/share/applications/kitty.desktop | sudo -u "$arch_user" tee "$apps/kitty.desktop" >/dev/null
  sed "s|^Exec=kitty|Exec=$lib/kitty|; s|^TryExec=kitty|TryExec=$lib/kitty|" \
    /usr/share/applications/kitty-open.desktop | sudo -u "$arch_user" tee "$apps/kitty-open.desktop" >/dev/null
  sed "s|^X-XFCE-Binaries=kitty;|X-XFCE-Binaries=$lib/kitty;|" \
    /usr/share/xfce4/helpers/kitty.desktop | sudo -u "$arch_user" tee "$helpers/kitty.desktop" >/dev/null

  sudo -u "$arch_user" update-desktop-database "$apps" 2>/dev/null || true

  for f in "$apps/kitty.desktop" "$apps/kitty-open.desktop" "$helpers/kitty.desktop"; do
    grep -q "$lib/kitty" "$f" || echo "WARNING: $f does not point at $lib/kitty; check its Exec/X-XFCE-Binaries lines"
  done
}

install_kara_pager_from_source() {
  local arch_user="$1"
  local kara_git_url="${2:-https://github.com/dhruv8sh/kara.git}"
  local kara_git_ref="${3:-v1.0.0}"
  local source_dir="/home/$arch_user/.local/src/kara"
  local plasmoid_dir="/home/$arch_user/.local/share/plasma/plasmoids/org.dhruv8sh.kara"

  echo "Installing Kara pager from source..."

  sudo pacman -S --needed --noconfirm \
    base-devel cmake extra-cmake-modules git \
    qt6-base qt6-declarative kwin libplasma plasma-activities plasma-workspace \
    vulkan-headers vulkan-icd-loader

  sudo -u "$arch_user" mkdir -p "/home/$arch_user/.local/src"
  if [ -d "$source_dir/.git" ]; then
    sudo -u "$arch_user" git -C "$source_dir" fetch --tags --prune
  else
    sudo -u "$arch_user" git clone "$kara_git_url" "$source_dir"
  fi

  sudo -u "$arch_user" git -C "$source_dir" checkout --force "$kara_git_ref"

  # Konsave can restore an older Kara plasmoid snapshot. Clear it before reinstall.
  sudo -u "$arch_user" rm -rf "$plasmoid_dir"

  # Run upstream installer flow because Kara currently expects this path setup.
  sudo -u "$arch_user" env HOME="/home/$arch_user" bash -lc "
set -euo pipefail
cd '$source_dir'
bash ./install.sh
"

  # Refresh KDE cache so the new plugin paths/modules are discovered.
  sudo -u "$arch_user" env HOME="/home/$arch_user" bash -lc "
set -euo pipefail
if command -v kbuildsycoca6 >/dev/null 2>&1; then
  kbuildsycoca6 || true
fi
"

  # Back up the freshly compiled plasmoid so the theme switcher can restore it
  # after konsave -a clobbers it with a stale QML-only snapshot from the .knsv.
  local kara_backup_dir="/home/$arch_user/.local/share/khione/kara-plasmoid-backup"
  if [ -d "$plasmoid_dir" ]; then
    sudo -u "$arch_user" rm -rf "$kara_backup_dir"
    sudo -u "$arch_user" mkdir -p "$(dirname "$kara_backup_dir")"
    sudo -u "$arch_user" cp -a "$plasmoid_dir" "$kara_backup_dir"
    echo "Kara plasmoid backed up to $kara_backup_dir"
  fi
}

disable_kde_welcome_popup() {
  local arch_user="$1"
  local autostart_dir="/home/$arch_user/.config/autostart"
  local override_file="$autostart_dir/org.kde.plasma-welcome.desktop"

  echo "Disabling KDE welcome popup..."

  sudo -u "$arch_user" mkdir -p "$autostart_dir"
  sudo -u "$arch_user" tee "$override_file" >/dev/null <<'EOF'
[Desktop Entry]
Hidden=true
EOF

  # Plasma Welcome's KDED module reads these values from ~/.config/plasma-welcomerc.
  sudo -u "$arch_user" kwriteconfig6 --file plasma-welcomerc --group General --key LastSeenVersion "999.0.0" || true
  sudo -u "$arch_user" kwriteconfig6 --file plasma-welcomerc --group General --key ShowUpdatePage false || true
  sudo -u "$arch_user" kwriteconfig6 --file plasma-welcomerc --group General --key LiveEnvironment false || true

  # Keep this for older/alternate implementations.
  sudo -u "$arch_user" kwriteconfig6 --file plasma-welcomerc --group General --key FirstRun false || true

  # Belt-and-suspenders: disable the KDED launcher module if present.
  sudo -u "$arch_user" kwriteconfig6 --file kded6rc --group Module-plasma-welcome --key autoload false || true
  sudo -u "$arch_user" kwriteconfig6 --file kded5rc --group Module-plasma-welcome --key autoload false || true
}

install_first_boot_dialog_autostart_required() {
  local arch_user="$1"
  local markdown_file="$2"
  local dialog_title="${3:-Khione}"
  local renderer_source="${4:-$(dirname "$markdown_file")/render-first-boot-dialog.py}"
  local welcome_source="${5:-$(dirname "$renderer_source")/khione-welcome}"

  local required
  for required in "$markdown_file" "$renderer_source" "$welcome_source"; do
    if [ ! -f "$required" ]; then
      echo "Missing required first-boot dialog file: $required"
      exit 1
    fi
  done

  echo "Installing the welcome page (first login, then the Khione Welcome app entry)..."

  local state_dir="/home/$arch_user/.config/khione"
  local bin_dir="/home/$arch_user/.local/bin"
  local apps_dir="/home/$arch_user/.local/share/applications"
  local autostart_dir="/home/$arch_user/.config/autostart"
  local welcome_script="$bin_dir/khione-welcome"

  sudo -u "$arch_user" mkdir -p "$bin_dir" "$apps_dir" "$autostart_dir" "$state_dir"
  sudo -u "$arch_user" cp "$markdown_file" "$state_dir/first-boot-dialog.md"
  printf '%s\n' "$dialog_title" | sudo -u "$arch_user" tee "$state_dir/first-boot-dialog-title.txt" >/dev/null
  sudo -u "$arch_user" install -m755 "$renderer_source" "$bin_dir/khione-render-first-boot-dialog.py"
  sudo -u "$arch_user" install -m755 "$welcome_source" "$welcome_script"

  # .desktop files can't expand ~ or $HOME, hence the absolute paths.
  sudo -u "$arch_user" tee "$autostart_dir/khione-first-boot-dialog.desktop" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Khione First Boot Message
Exec=$welcome_script --first-boot
X-KDE-autostart-after=plasma-desktop
OnlyShowIn=KDE;XFCE;
EOF

  # KRunner, and Xfce's app finder on ULW, both list ~/.local/share/applications.
  sudo -u "$arch_user" tee "$apps_dir/khione-welcome.desktop" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Khione Welcome
Comment=Show the welcome page from your first login again
Icon=help-about
Exec=$welcome_script
Terminal=false
Categories=System;
EOF
}

configure_dashboard_launcher() {
  local arch_user="$1"
  echo "Installing dashboard URL launcher..."

  local bin_dir="/home/$arch_user/.local/bin"
  local apps_dir="/home/$arch_user/.local/share/applications"
  local autostart_dir="/home/$arch_user/.config/autostart"
  local state_dir="/home/$arch_user/.config/khione"
  local set_script="$bin_dir/khione-set-dashboard-url"
  local launch_script="$bin_dir/khione-dashboard-url-launch"

  sudo -u "$arch_user" mkdir -p "$bin_dir" "$apps_dir" "$autostart_dir" "$state_dir"

  sudo -u "$arch_user" tee "$set_script" >/dev/null <<'EOF'
#!/bin/bash
set -uo pipefail

STATE_DIR="$HOME/.config/khione"
URL_FILE="$STATE_DIR/dashboard-url"
mkdir -p "$STATE_DIR"

current=""
[ -f "$URL_FILE" ] && current="$(cat "$URL_FILE")"

url="$(kdialog --title "Khione Dashboard" --inputbox "Page to open automatically on login:" "$current")"
if [[ -z "${url:-}" ]]; then
  exit 0
fi

printf '%s\n' "$url" >"$URL_FILE"
kdialog --title "Khione Dashboard" --msgbox "Saved. It will open automatically on your next login."
EOF
  sudo -u "$arch_user" chmod +x "$set_script"

  sudo -u "$arch_user" tee "$launch_script" >/dev/null <<'EOF'
#!/bin/bash
set -euo pipefail

URL_FILE="$HOME/.config/khione/dashboard-url"
[ -s "$URL_FILE" ] || exit 0

exec firefox "$(cat "$URL_FILE")"
EOF
  sudo -u "$arch_user" chmod +x "$launch_script"

  # KRunner's own Application plugin indexes ~/.local/share/applications,
  # so dropping a .desktop file here is all "a new KRunner entry" needs --
  # no custom DBus runner plugin required. Typing "dashboard" into
  # Alt+Space finds this by Name/Keywords like any other app.
  sudo -u "$arch_user" tee "$apps_dir/khione-set-dashboard-url.desktop" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Set Dashboard URL
Comment=Choose the page Firefox opens automatically on login
Exec=$set_script
Icon=firefox
Terminal=false
Keywords=dashboard;homepage;url;firefox;
EOF

  sudo -u "$arch_user" tee "$autostart_dir/khione-dashboard-launch.desktop" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Khione Dashboard
Exec=$launch_script
X-KDE-autostart-after=plasma-desktop
OnlyShowIn=KDE;XFCE;
EOF
}

install_theme_switcher_required() {
  local arch_user="$1"
  local profiles_source_dir="$2"
  local metadata_source_file="$3"
  local switcher_source="$4"
  local wallpapers_source_dir="$5"
  local metadata_helper_source="$6"
  local entry_sep=$'\x1f'

  if [ ! -d "$profiles_source_dir" ]; then
    echo "Missing required theme profile directory: $profiles_source_dir"
    exit 1
  fi

  if [ ! -f "$switcher_source" ]; then
    echo "Missing required theme switcher helper: $switcher_source"
    exit 1
  fi

  if [ ! -f "$metadata_source_file" ]; then
    echo "Missing required theme metadata file: $metadata_source_file"
    exit 1
  fi

  if [ ! -d "$wallpapers_source_dir" ]; then
    echo "Missing required wallpaper source directory: $wallpapers_source_dir"
    exit 1
  fi

  if [ ! -f "$metadata_helper_source" ]; then
    echo "Missing required theme metadata helper: $metadata_helper_source"
    exit 1
  fi

  local python_bin
  python_bin="$(command -v python3 || command -v python || true)"
  if [ -z "$python_bin" ]; then
    echo "python3 or python is required to validate theme metadata."
    exit 1
  fi

  local -a metadata_rows=()
  mapfile -t metadata_rows < <("$python_bin" "$metadata_helper_source" installer-rows "$metadata_source_file")

  if [ "${#metadata_rows[@]}" -eq 0 ]; then
    echo "No valid profiles found in theme metadata: $metadata_source_file"
    exit 1
  fi

  local -a required_knsv_files=()
  local -a required_wallpapers=()
  local -a required_dotfiles=()
  local row id knsv wallpaper dotfiles

  for row in "${metadata_rows[@]}"; do
    IFS="$entry_sep" read -r id knsv wallpaper dotfiles <<<"$row"
    required_knsv_files+=("$knsv")
    required_dotfiles+=("$dotfiles")

    if [ -n "$wallpaper" ]; then
      required_wallpapers+=("$wallpaper")
    fi
  done

  echo "Installing theme switcher..."

  local user_home="/home/$arch_user"
  local user_bin="$user_home/.local/bin"
  local user_data_dir="$user_home/.local/share/khione"
  local user_profiles_dir="$user_data_dir/konsave-profiles"
  local user_metadata_file="$user_data_dir/theme-profiles.json"
  local user_wallpapers_dir="$user_data_dir/wallpapers"
  local user_dotfiles_dir="$user_data_dir/theme-dotfiles"
  local switcher_script="$user_bin/khione-theme-switcher"
  local metadata_helper_script="$user_bin/khione-theme-metadata"
  local app_dir="$user_home/.local/share/applications"
  local desktop_file="$app_dir/khione-theme-switcher.desktop"
  sudo -u "$arch_user" mkdir -p "$user_bin" "$user_profiles_dir" "$user_wallpapers_dir" "$user_dotfiles_dir" "$app_dir"

  # konsave is the core dependency of the theme switcher — install it now via pipx
  # so the switcher can call it at install time and at runtime.
  echo "Installing konsave via pipx..."
  sudo pacman -S --needed --noconfirm python-pipx
  sudo -u "$arch_user" env HOME="$user_home" pipx install --force konsave

  sudo -u "$arch_user" cp "$switcher_source" "$switcher_script"
  sudo -u "$arch_user" cp "$metadata_helper_source" "$metadata_helper_script"
  sudo -u "$arch_user" chmod +x "$switcher_script"
  sudo -u "$arch_user" chmod +x "$metadata_helper_script"

  sudo -u "$arch_user" find "$user_profiles_dir" -maxdepth 1 -type f -name '*.knsv' -delete

  local src_file
  local -a matches=()
  for knsv in "${required_knsv_files[@]}"; do
    mapfile -t matches < <(find "$profiles_source_dir" -maxdepth 2 -type f -name "$knsv")
    if [ "${#matches[@]}" -eq 0 ]; then
      echo "Missing .knsv referenced by metadata: $knsv"
      exit 1
    fi
    if [ "${#matches[@]}" -gt 1 ]; then
      echo "Ambiguous .knsv filename (found multiple matches): $knsv"
      printf ' - %s\n' "${matches[@]}"
      exit 1
    fi
    src_file="${matches[0]}"
    sudo -u "$arch_user" cp -f "$src_file" "$user_profiles_dir/"

    # Install the cursor theme archive if one sits alongside this .knsv.
    # konsave saves cursor settings by name (in kdeglobals/kcminputrc) but does
    # not bundle the cursor files themselves — we must install them separately.
    local knsv_dir
    knsv_dir="$(dirname "$src_file")"
    if [ -f "$knsv_dir/cursor.tar.gz" ]; then
      echo "Installing cursor theme for profile $knsv..."
      install_cursor_theme "$arch_user" "$knsv_dir/cursor.tar.gz" "gz"
    elif [ -f "$knsv_dir/cursor.tar.xz" ]; then
      echo "Installing cursor theme for profile $knsv..."
      install_cursor_theme "$arch_user" "$knsv_dir/cursor.tar.xz" "xz"
    fi
  done

  sudo -u "$arch_user" cp "$metadata_source_file" "$user_metadata_file"

  # Keep wallpaper assets in a stable location for the theme switcher.
  sudo -u "$arch_user" find "$user_wallpapers_dir" -maxdepth 1 -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.webp' \) -delete

  for wallpaper in "${required_wallpapers[@]}"; do
    mapfile -t matches < <(find "$wallpapers_source_dir" -maxdepth 2 -type f -name "$wallpaper")
    if [ "${#matches[@]}" -eq 0 ]; then
      echo "Missing wallpaper referenced by metadata: $wallpaper"
      exit 1
    fi
    if [ "${#matches[@]}" -gt 1 ]; then
      echo "Ambiguous wallpaper filename (found multiple matches): $wallpaper"
      printf ' - %s\n' "${matches[@]}"
      exit 1
    fi
    src_file="${matches[0]}"
    sudo -u "$arch_user" cp -f "$src_file" "$user_wallpapers_dir/"
  done

  # Keep per-theme dotfiles in a stable location for theme switches.
  sudo -u "$arch_user" find "$user_dotfiles_dir" -mindepth 1 -maxdepth 1 -type d -exec rm -rf {} +

  local -A copied_dotfiles=()
  local dotfiles_key dotfiles_source dotfiles_dest
  for dotfiles_key in "${required_dotfiles[@]}"; do
    if [ -n "${copied_dotfiles[$dotfiles_key]:-}" ]; then
      continue
    fi
    copied_dotfiles[$dotfiles_key]=1

    dotfiles_source="$profiles_source_dir/$dotfiles_key/dotfiles"
    if [ ! -d "$dotfiles_source" ]; then
      echo "Missing dotfiles directory referenced by metadata: $dotfiles_source"
      exit 1
    fi

    dotfiles_dest="$user_dotfiles_dir/$dotfiles_key"
    sudo -u "$arch_user" mkdir -p "$dotfiles_dest"

    if [ -d "$dotfiles_source/config" ]; then
      sudo -u "$arch_user" cp -a "$dotfiles_source/config" "$dotfiles_dest/"
    fi
    if [ -d "$dotfiles_source/local" ]; then
      sudo -u "$arch_user" cp -a "$dotfiles_source/local" "$dotfiles_dest/"
    fi
    if [ ! -d "$dotfiles_dest/config" ] && [ ! -d "$dotfiles_dest/local" ]; then
      echo "Dotfiles directory has no config/ or local/ payload: $dotfiles_source"
      exit 1
    fi
  done

  sudo -u "$arch_user" tee "$desktop_file" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Khione Theme Switcher
Comment=Apply a saved KDE/Konsave profile
Exec=$switcher_script
Icon=preferences-desktop-theme
Terminal=false
Categories=Settings;DesktopSettings;
EOF
}

apply_theme_via_switcher_required() {
  local arch_user="$1"
  local theme_id="$2"

  local user_home="/home/$arch_user"
  local switcher_script="$user_home/.local/bin/khione-theme-switcher"
  local metadata_helper_script="$user_home/.local/bin/khione-theme-metadata"
  local user_data_dir="$user_home/.local/share/khione"
  local user_profiles_dir="$user_data_dir/konsave-profiles"
  local user_metadata_file="$user_data_dir/theme-profiles.json"
  local user_wallpapers_dir="$user_data_dir/wallpapers"
  local user_dotfiles_dir="$user_data_dir/theme-dotfiles"

  if [ ! -x "$switcher_script" ]; then
    echo "Theme switcher script not found: $switcher_script"
    exit 1
  fi

  if [ ! -f "$metadata_helper_script" ]; then
    echo "Theme metadata helper script not found: $metadata_helper_script"
    exit 1
  fi

  echo "Applying default theme via theme switcher logic..."

  sudo -u "$arch_user" env \
    HOME="$user_home" \
    KHIONE_KNSV_DIR="$user_profiles_dir" \
    KHIONE_THEME_CONFIG="$user_metadata_file" \
    KHIONE_WALLPAPER_DIR="$user_wallpapers_dir" \
    KHIONE_DOTFILES_DIR="$user_dotfiles_dir" \
    KHIONE_THEME_METADATA_HELPER="$metadata_helper_script" \
    "$switcher_script" --apply-id "$theme_id" --no-reload

  # Resolve the absolute wallpaper path for this theme so we can install a
  # first-login autostart that applies it via Plasma's live scripting API.
  local python_bin wallpaper_rel wallpaper_abs
  python_bin="$(command -v python3 || command -v python || true)"
  if [ -n "$python_bin" ] && [ -f "$user_metadata_file" ] && [ -f "$metadata_helper_script" ]; then
    wallpaper_rel="$("$python_bin" "$metadata_helper_script" installer-rows "$user_metadata_file" \
                      | awk -F$'\x1f' -v tid="$theme_id" '$1==tid{print $3}')"
    if [ -n "$wallpaper_rel" ]; then
      wallpaper_abs="$user_wallpapers_dir/$wallpaper_rel"
      if [ -f "$wallpaper_abs" ]; then
        install_wallpaper_autostart "$arch_user" "$wallpaper_abs"
      fi
    fi
  fi
}

# yabridge connects Windows plugins to Bitwig. Its last release hangs with it, so
# this builds a newer one, until an official release is newer still.
install_yabridge() {
  local arch_user="$1"
  local recipe="$2/PKGBUILD"
  local version official build_dir pkg_file=""

  version="$(sed -n 's/^pkgver=//p' "$recipe")-$(sed -n 's/^pkgrel=//p' "$recipe")"
  official="$(LC_ALL=C pacman -Si yabridge 2>/dev/null | awk '/^Version/ { print $3; exit }' || true)"
  if [[ -n "$official" && "$(vercmp "$official" "$version")" -gt 0 ]]; then
    sudo pacman -S --needed --noconfirm yabridge
    return 0
  fi

  echo "Building yabridge $version (about 5 minutes)..."
  build_dir="$(sudo -u "$arch_user" mktemp -d)"
  sudo -u "$arch_user" tee "$build_dir/PKGBUILD" <"$recipe" >/dev/null
  if (cd "$build_dir" && sudo -u "$arch_user" env HOME="/home/$arch_user" \
        PATH="/usr/local/sbin:/usr/local/bin:/usr/bin:/usr/sbin:/sbin" makepkg -sr --noconfirm); then
    pkg_file="$(find "$build_dir" -maxdepth 1 -name 'yabridge-*.pkg.tar.*' ! -name '*.sig' | head -n 1)"
  fi
  if [[ -z "$pkg_file" ]] || ! sudo pacman -U --noconfirm "$pkg_file"; then
    echo "WARNING: yabridge couldn't be built. Installing the last release, which can hang in Bitwig."
    sudo pacman -S --needed --noconfirm yabridge || true
  fi
  sudo rm -rf -- "$build_dir"
}

install_audio_base() {
  local arch_user="$1"
  local repo_root="$2"
  local setup_script_source="$repo_root/editions/desktop/fl-miku-setup.sh"
  local audio_dir="$repo_root/editions/desktop/audio"
  local f

  echo "Setting up audio production environment..."

  if [[ ! -f "$setup_script_source" ]]; then
    echo "Missing fl-miku-setup.sh: $setup_script_source"
    exit 1
  fi

  # Add the user to the realtime group so PipeWire/audio processes can request
  # real-time scheduling priority (created by the realtime-privileges package).
  if getent group realtime >/dev/null 2>&1; then
    echo "Adding $arch_user to realtime group..."
    sudo usermod -aG realtime "$arch_user"
  else
    echo "Warning: realtime group not found. Ensure realtime-privileges is installed."
  fi

  # Owned by root on purpose: Windows plugins run as the user, and mustn't be able
  # to rewrite what starts them.
  sudo install -Dm644 "$audio_dir/vst-lib.sh" /usr/local/lib/khione/vst-lib.sh
  for f in khione-vst khione-vst-miku khione-vst-wineloader khione-plugins bitwig-studio; do
    sudo install -Dm755 "$audio_dir/$f" "/usr/local/bin/$f"
  done
  sudo install -Dm644 "$audio_dir/music-production.md" /usr/local/share/doc/khione/music-production.md
  sudo install -Dm644 -t /usr/share/applications \
    "$audio_dir/khione-plugins.desktop" "$audio_dir/khione-plugins-miku.desktop"
  sed "s/@@ARCH_USER@@/$arch_user/g" "$audio_dir/yabridge-sync.hook" \
    | sudo install -Dm644 /dev/stdin /etc/pacman.d/hooks/khione-yabridge-sync.hook
  install_yabridge "$arch_user" "$audio_dir/yabridge"

  local user_home="/home/$arch_user"
  local user_bin="$user_home/.local/bin"
  local app_dir="$user_home/.local/share/applications"
  local prefix_root="$user_home/.local/share/wineprefixes"
  local setup_script="$user_bin/fl-miku-setup"

  sudo -u "$arch_user" mkdir -p \
    "$user_bin" \
    "$app_dir" \
    "$prefix_root" \
    "$user_home/Installers/Audio/MikuV4X"

  sudo -u "$arch_user" cp "$setup_script_source" "$setup_script"
  sudo -u "$arch_user" chmod +x "$setup_script"

  # Desktop entry so the setup wizard appears in KRunner immediately after install.
  sudo -u "$arch_user" tee "$app_dir/fl-miku-setup.desktop" >/dev/null <<EOF
[Desktop Entry]
Name=Set Up FL Studio + Miku
Comment=Initialise the fl-miku Wine prefix and install FL Studio
Exec=$setup_script
Icon=audio-x-generic
Terminal=true
Type=Application
Categories=Audio;
Keywords=fl;studio;miku;wine;setup;
EOF

  echo "Audio production environment ready."
  echo "Windows plugins for Bitwig: open 'Windows Plugins' from KRunner."
  echo "FL Studio: run 'Set Up FL Studio + Miku' from KRunner."
}

install_wallpaper_autostart() {
  local arch_user="$1"
  local wallpaper_abs="$2"

  local user_home="/home/$arch_user"
  local state_dir="$user_home/.config/khione"
  local wallpaper_state="$state_dir/pending-wallpaper.txt"
  local user_script="$user_home/.local/bin/khione-set-wallpaper-once.sh"
  local autostart_dir="$user_home/.config/autostart"
  local desktop_file="$autostart_dir/khione-set-wallpaper.desktop"

  echo "Installing first-login wallpaper autostart..."

  sudo -u "$arch_user" mkdir -p "$autostart_dir" "$state_dir" "$(dirname "$user_script")"

  # Write the wallpaper path to a state file so the autostart script knows
  # which image to apply.
  printf '%s\n' "$wallpaper_abs" | sudo -u "$arch_user" tee "$wallpaper_state" >/dev/null

  sudo -u "$arch_user" tee "$user_script" >/dev/null <<'SCRIPT'
#!/bin/bash
set -euo pipefail

# First-login one-shot: apply wallpaper via Plasma's live scripting API.
# Removes itself after a successful run.

STATE_DIR="$HOME/.config/khione"
WALLPAPER_STATE="$STATE_DIR/pending-wallpaper.txt"
AUTOSTART_FILE="$HOME/.config/autostart/khione-set-wallpaper.desktop"
SELF="$0"

if [ ! -f "$WALLPAPER_STATE" ]; then
  # Nothing to do — clean up and exit.
  rm -f "$AUTOSTART_FILE" "$SELF"
  exit 0
fi

WALLPAPER_PATH="$(cat "$WALLPAPER_STATE")"
if [ ! -f "$WALLPAPER_PATH" ]; then
  echo "Khione wallpaper autostart: wallpaper file missing: $WALLPAPER_PATH" >&2
  rm -f "$WALLPAPER_STATE" "$AUTOSTART_FILE" "$SELF"
  exit 0
fi

# Locate qdbus (Plasma 6 ships qdbus6; some systems alias it as qdbus).
QDBUS=""
for candidate in qdbus6 qdbus; do
  if command -v "$candidate" >/dev/null 2>&1; then
    QDBUS="$candidate"
    break
  fi
done
if [ -z "$QDBUS" ]; then
  echo "Khione wallpaper autostart: qdbus/qdbus6 not found" >&2
  exit 0
fi

WALLPAPER_URL="file://$WALLPAPER_PATH"

# The lock screen wallpaper isn't covered by desktops() below, and konsave's
# restored kscreenlockerrc still points at whichever machine captured the
# theme snapshot. Fix it directly — this is a plain config write, no need to
# wait for plasmashell.
if command -v kwriteconfig6 >/dev/null 2>&1; then
  kwriteconfig6 --file kscreenlockerrc \
    --group Greeter --group Wallpaper --group org.kde.image --group General \
    --key Image "$WALLPAPER_URL"
  kwriteconfig6 --file kscreenlockerrc \
    --group Greeter --group Wallpaper --group org.kde.image --group General \
    --key PreviewImage "$WALLPAPER_URL"
fi

# Use Plasma's JavaScript scripting API to set the wallpaper on every desktop.
# desktops() returns one Desktop object per screen × activity, so this covers
# all monitors and all activities.
JS_SCRIPT="$(cat <<EOF
var ds = desktops();
for (var i = 0; i < ds.length; i++) {
    var d = ds[i];
    d.wallpaperPlugin = "org.kde.image";
    d.currentConfigGroup = Array("Wallpaper", "org.kde.image", "General");
    d.writeConfig("Image", "$WALLPAPER_URL");
}
EOF
)"

# Plasma may not be fully ready immediately on first login.  Retry a few times
# with a short delay.
MAX_RETRIES=10
DELAY=3
for attempt in $(seq 1 "$MAX_RETRIES"); do
  if "$QDBUS" org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell.evaluateScript "$JS_SCRIPT" 2>/dev/null; then
    echo "Khione: wallpaper applied successfully."
    rm -f "$WALLPAPER_STATE" "$AUTOSTART_FILE" "$SELF"
    exit 0
  fi
  sleep "$DELAY"
done

echo "Khione wallpaper autostart: all retries exhausted" >&2
# Leave the autostart in place so it retries on next login.
SCRIPT

  sudo -u "$arch_user" chmod +x "$user_script"

  sudo -u "$arch_user" tee "$desktop_file" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Khione Wallpaper Setup
Exec=$user_script
X-KDE-autostart-after=plasma-desktop
OnlyShowIn=KDE;
EOF
}

install_user_systemd_guard() {
  local arch_user="$1"
  local script_source="$2"
  local path_unit_source="$3"
  local service_unit_source="$4"

  local user_home="/home/$arch_user"
  local user_bin="$user_home/.local/bin"
  local user_systemd_dir="$user_home/.config/systemd/user"
  local wants_dir="$user_systemd_dir/default.target.wants"
  local script_name path_name service_name

  script_name="$(basename "$script_source")"
  path_name="$(basename "$path_unit_source")"
  service_name="$(basename "$service_unit_source")"

  sudo -u "$arch_user" mkdir -p "$user_bin" "$wants_dir"
  sudo -u "$arch_user" cp "$script_source" "$user_bin/$script_name"
  sudo -u "$arch_user" chmod +x "$user_bin/$script_name"
  sudo -u "$arch_user" cp "$path_unit_source" "$user_systemd_dir/$path_name"
  sudo -u "$arch_user" cp "$service_unit_source" "$user_systemd_dir/$service_name"

  # No systemd --user instance is running yet to "systemctl --user enable"
  # against at install time -- this is the same .wants symlink that command
  # would create. The user's real --user manager picks it up normally at
  # first login.
  sudo -u "$arch_user" ln -sf "../$path_name" "$wants_dir/$path_name"
  sudo -u "$arch_user" ln -sf "../$service_name" "$wants_dir/$service_name"
}

configure_betterdiscord() {
  local arch_user="$1"
  local guard_dir="$2"

  if [[ -z "$guard_dir" ]]; then
    echo "No BetterDiscord config for this mode, skipping."
    return 0
  fi

  echo "Configuring BetterDiscord..."

  local user_home="/home/$arch_user"
  local themes_dir="$user_home/.config/BetterDiscord/themes"
  # BD's data path for the stable channel -- matches this distro's discord
  # package always being pinned to CHANNEL=stable (see betterdiscordctl's
  # own table entry above).
  local channel_dir="$user_home/.config/BetterDiscord/data/stable"
  local theme_url="https://raw.githubusercontent.com/catppuccin/discord/main/themes/mocha.theme.css"

  # Catppuccin Mocha theme (the distro default): best-effort, network
  # dependent, like every download in this installer. Drops the file into BD's
  # Themes folder so it's visible/toggleable in BD's Themes list (BD lists
  # it by its @name header), AND separately into BD's Custom CSS slot with
  # that builtin force-enabled in settings.json, so it actually applies
  # without the user needing to find and flip it on themselves.
  #
  # The Custom CSS path reaches into BD's internal settings.json schema
  # (verified against BD's current `development` branch source --
  # stores/json.ts for the file path/format, builtins/customcss.ts for the
  # ("settings", "customcss", "customcss") key BD checks to auto-enable it
  # on startup) rather than its documented UI. BD's own loader merges
  # unknown/missing keys from its real defaults, so a partial file here is
  # safe; if a future BD version changes this schema, this just silently
  # stops auto-enabling rather than breaking anything.
  sudo -u "$arch_user" mkdir -p "$themes_dir" "$channel_dir"
  if sudo -u "$arch_user" curl -fsSL -o "$themes_dir/mocha.theme.css" "$theme_url"; then
    sudo -u "$arch_user" cp "$themes_dir/mocha.theme.css" "$channel_dir/custom.css"
    if ! sudo -u "$arch_user" python3 -I -c "
import json
path = '$channel_dir/settings.json'
try:
    with open(path) as f:
        data = json.load(f)
except (FileNotFoundError, json.JSONDecodeError):
    data = {}
data.setdefault('customcss', {})['customcss'] = True
with open(path, 'w') as f:
    json.dump(data, f, indent=4)
"; then
      echo "Warning: could not enable BetterDiscord's Custom CSS setting, skipping."
    fi
  else
    echo "Warning: Catppuccin Mocha BetterDiscord theme download failed, skipping (network issue?)."
  fi
}

configure_betterdiscord_guard() {
  local arch_user="$1"
  local guard_dir="$2"

  if [[ -z "$guard_dir" ]]; then
    echo "No BetterDiscord guard source for this mode, skipping."
    return 0
  fi

  echo "Installing BetterDiscord self-healing guard..."
  install_user_systemd_guard "$arch_user" \
    "$guard_dir/betterdiscord-guard.sh" \
    "$guard_dir/betterdiscord-guard.path" \
    "$guard_dir/betterdiscord-guard.service"
}

configure_discord_launcher_guard() {
  local arch_user="$1"
  local guard_dir="$2"

  if [[ -z "$guard_dir" ]]; then
    echo "No Discord launcher guard source for this mode, skipping."
    return 0
  fi

  echo "Installing Discord launcher self-healing guard..."
  install_user_systemd_guard "$arch_user" \
    "$guard_dir/discord-launcher-guard.sh" \
    "$guard_dir/discord-launcher-guard.path" \
    "$guard_dir/discord-launcher-guard.service"
}

configure_millennium() {
  local arch_user="$1"

  if [[ ! -d /usr/lib/millennium ]]; then
    echo "Millennium not installed, skipping."
    return 0
  fi

  echo "Hooking Millennium into Steam..."

  # The millennium package's own install hook only links users who already
  # have a ~/.local/share/Steam, which no fresh install has yet. These are the
  # same two links it makes: Steam loads libXtst.so.6 from its runtime dirs,
  # and Millennium's bootstrap stands in for it. Steam's bootstrap archive and
  # self-updates never touch these paths, and package upgrades re-link them.
  # The theme itself and the activeTheme setting ship as desktop dotfiles.
  local steam_dir="/home/$arch_user/.local/share/Steam"
  sudo -u "$arch_user" mkdir -p "$steam_dir/ubuntu12_64" "$steam_dir/steamrt64"
  sudo -u "$arch_user" ln -sf /usr/lib/millennium/libmillennium_bootstrap_hhx64.so \
    "$steam_dir/ubuntu12_64/libXtst.so.6"
  # SteamRT3 runs the client in a pressure-vessel container that sees the
  # host's /usr under /run/host.
  sudo -u "$arch_user" ln -sf /run/host/usr/lib/millennium/libmillennium_bootstrap_x64.so \
    "$steam_dir/steamrt64/libXtst.so.6"
}
