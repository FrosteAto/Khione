#!/bin/bash
set -euo pipefail

require_user() {
  local u="$1"
  if ! id "$u" &>/dev/null; then
    echo "User '$u' does not exist. Exiting."
    exit 1
  fi
  if [[ "$(id -u "$u")" == 0 ]]; then
    echo "Khione is set up for an ordinary user, not $u. Exiting."
    exit 1
  fi
}

init_paths() {
  local repo_root="$1"
  local arch_user="$2"

  # Every edition carries its dotfiles at editions/<mode>/dotfiles by
  # convention; MODE_NAME is set by the mode.sh sourced before this runs.
  # shellcheck disable=SC2034  # install.sh uses it
  DOTFILES_DIR="$repo_root/editions/$MODE_NAME/dotfiles"

  USER_HOME="/home/$arch_user"
  USER_CONFIG="$USER_HOME/.config"
  USER_LOCAL="$USER_HOME/.local"
  USER_ICONS="$USER_HOME/.icons"
}

# An update runs the same steps as an install, on a computer that's in use. KHIONE_UPDATE is then
# the folder where payload/update.py has put what the steps need to know:
#   packages, services, firewall   what the version before asked for, one on each line
#   keep                           settings somebody changed, or took away
updating() {
  [[ -n "${KHIONE_UPDATE:-}" ]]
}

# A setting somebody changed or took away. Its path starts with ~ in the home folder.
kept() {
  updating && grep -qxF -- "$1" "$KHIONE_UPDATE/keep"
}

# Takes what the version before had as well out of a list. Its names there may start with $3.
only_new() {
  local kind="$1" prefix="${3:-}" name
  local -n all="$2"
  local -a new=()
  for name in "${all[@]}"; do
    grep -qxF -- "$prefix$name" "$KHIONE_UPDATE/$kind" || new+=("$name")
  done
  all=("${new[@]}")
}

# Arch's own two servers come first: they're wherever you are, and never far behind. The ones chosen
# at install are picked once, and one that stops being updated looks like there's nothing new. They
# stay, for when Arch's don't answer. Reflector's list is left alone: somebody set that up.
configure_download_servers() {
  local list="${KHIONE_MIRRORLIST:-/etc/pacman.d/mirrorlist}"
  if [[ ! -f "$list" ]] || grep -qiE 'reflector|^Server *= *https://(geo|fastly)\.mirror\.pkgbuild\.com/' "$list"; then
    return 0
  fi
  echo "Putting Arch's own download servers first..."
  # shellcheck disable=SC2016  # pacman fills those in
  { printf '# khione: %s\n' "Arch's own servers. The ones below are for when these don't answer."
    printf 'Server = https://%s.mirror.pkgbuild.com/$repo/os/$arch\n' geo fastly
    echo
    cat "$list"; } | sudo install -m644 /dev/stdin "$list.khione-new"
  sudo sync "$list.khione-new"
  sudo mv -fT "$list.khione-new" "$list"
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
  local -n official="$1"
  [ ${#official[@]} -eq 0 ] && return 0
  echo "Installing official packages..."
  # The two JACKs can't be installed together, and --noconfirm answers "no" to
  # swapping them, which would stop everything.
  if [[ " ${official[*]} " == *" pipewire-jack "* ]] && pacman -Qq jack2 &>/dev/null; then
    sudo pacman -Rdd --noconfirm jack2
  fi
  sudo pacman -S --needed --noconfirm "${official[@]}"
}

# Takes the spare kernel back out of the list if /boot is small. A full one would leave the main
# kernel's next update half written, and that's the one the computer starts with.
only_with_room_in_boot() {
  local -n wanted_ones="$1"
  local name free
  local -a rest=()
  [[ " ${wanted_ones[*]} " == *" linux-lts "* ]] && ! pacman -Qq linux-lts &>/dev/null || return 0
  free="$(df --output=avail -BM /boot | tail -1 | tr -dc 0-9)"
  ((free < 250)) || return 0
  echo "WARNING: /boot has ${free} MB free, too little for a spare kernel, so there isn't one."
  for name in "${wanted_ones[@]}"; do
    [[ "$name" == linux-lts ]] || rest+=("$name")
  done
  wanted_ones=("${rest[@]}")
}

# Has the start menu offer the spare kernel, for when the newest one doesn't work. The Server and
# Node have only linux-lts, so there's nothing to do there.
configure_spare_kernel() {
  local -n just_installed="$1"
  local settings="${KHIONE_GRUB_SETTINGS:-/etc/default/grub}" menu="${KHIONE_GRUB_MENU:-/boot/grub/grub.cfg}"
  [[ " ${just_installed[*]} " == *" linux-lts "* ]] && pacman -Qq linux &>/dev/null || return 0
  if ! sudo test -f "$menu"; then
    echo "WARNING: there's a spare kernel now, linux-lts, but this computer doesn't start with GRUB, so it isn't in the start menu yet."
    return 0
  fi
  echo "Putting the spare kernel in the start menu..."
  # GRUB takes linux-lts for the newer one, by its name, and would start with it from now on.
  grep -q "^GRUB_TOP_LEVEL=" "$settings" ||
    printf '\n# khione: the kernel to start with. The other is under Advanced options.\nGRUB_TOP_LEVEL=/boot/vmlinuz-linux\n' |
    sudo tee -a "$settings" >/dev/null
  # Beside the old one first: grub-mkconfig empties the one it's given before it fills it in, and if
  # the power goes before that's on the disk, the computer doesn't start any more.
  if sudo grub-mkconfig -o "$menu.khione-new"; then
    sudo sync "$menu.khione-new"
    sudo mv -fT "$menu.khione-new" "$menu"
    sudo sync -f "$menu"
  else
    echo "WARNING: the start menu couldn't be made again. Try: sudo grub-mkconfig -o $menu"
  fi
}

# Settings for everything built from the AUR; makepkg reads this for every build, yay's included.
# Go's default GOPATH is a visible ~/go, and AUR builds of Go programs (yay itself, crowdsec)
# fill it with over a gigabyte of modules. Go also builds in /tmp, which is held in memory: half
# of it, so 4 GB on an 8 GB machine. crowdsec needs more, and its build stopped with "no space
# left". Arch's own settings also make a second package of each, with symbols for debuggers.
configure_package_builds() {
  echo "Setting up how AUR packages are built..."
  sudo rm -f /etc/makepkg.conf.d/khione-go.conf  # its name in older versions
  sudo install -Dm644 /dev/stdin /etc/makepkg.conf.d/khione.conf <<'EOF'
# Khione: Go builds keep their module cache in ~/.cache/go, not a visible ~/go,
# and their temporary files on the disk instead of in memory.
export GOPATH="${XDG_CACHE_HOME:-$HOME/.cache}/go"
export GOTMPDIR=/var/tmp
# No extra "-debug" package with each one.
OPTIONS+=(!debug)
EOF
}

# pacman and yay never throw a download away by themselves.
configure_package_tidying() {
  local assets_dir="$1"
  echo "Setting up the weekly removal of old package downloads..."
  sudo install -Dm755 "$assets_dir/khione-tidy-packages" /usr/local/bin/khione-tidy-packages
  sudo install -m644 "$assets_dir"/khione-tidy-packages.{service,timer} /etc/systemd/system/
  systemctl_live daemon-reload
  switch_on khione-tidy-packages.timer
}

# What was only needed to install: every package's download, programs that only built others,
# and those builds. From the ISO, all of it came from this install. On a PC that was there
# already some may be somebody's, so there it's left to khione-tidy-packages.
clean_up_after_install() {
  in_chroot || return 0
  echo "Removing what was only needed to install..."
  local unneeded
  mapfile -t unneeded < <(pacman -Qdtq)
  if ((${#unneeded[@]})); then
    sudo pacman -Rns --noconfirm "${unneeded[@]}" || echo "WARNING: these could be removed: ${unneeded[*]}"
  fi
  sudo find /var/cache/pacman/pkg -mindepth 1 -delete
  # yay's own list of versions stays: it's how it knows when a -git package has changed.
  if [[ -d "$USER_HOME/.cache/yay" ]]; then
    sudo find "$USER_HOME/.cache/yay" -mindepth 1 -maxdepth 1 -type d -exec rm -rf {} +
  fi
  sudo rm -rf "$USER_HOME"/.cache/{go,go-build,pip} "$USER_HOME"/.{bun,cargo}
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

# Runs a command for each name in a list. They come from many different sites, and
# one of those being busy shouldn't leave an app out, so whatever failed gets two
# more tries at the end.
install_each() {
  local kind="$1" list="$2"
  shift 2
  local -n wanted="$list"
  local name round todo=("${wanted[@]}") failed=()

  for round in 1 2 3; do
    failed=()
    for name in "${todo[@]}"; do
      echo "→ $name"
      "$@" "$name" || failed+=("$name")
    done
    if ((${#failed[@]} == 0 || round == 3)); then break; fi
    echo "Trying again in 30 seconds: ${failed[*]}"
    sleep 30
    todo=("${failed[@]}")
  done

  if [ ${#failed[@]} -ne 0 ]; then
    echo "$kind failures:"
    printf ' - %s\n' "${failed[@]}"
    ! updating || echo "WARNING: these couldn't be installed: ${failed[*]}"
  fi
}

install_aur_packages() {
  echo "Installing AUR packages..."
  local check
  check="$(mktemp)"
  # What install_from_aur has yay run: the name, and the PKGBUILDs it's about to build.
  cat >"$check" <<'EOF'
for file in "${@:2}"; do
  if grep -qxF "pkgname = $1" "${file%/*}/.SRCINFO"; then exit 0; fi
done
echo "The AUR gave another package instead of $1, so nothing was built." >&2
exit 1
EOF
  chmod 644 "$check"
  install_each AUR "$2" install_from_aur "$1" "$check"
  rm -f "$check"
}

# When the AUR doesn't answer yay's question for a name, yay takes the first package that only
# claims to be it: octopi-git instead of octopi, made by somebody else. Before it builds, yay
# can show the build files to an editor, and stops if that fails. Here the "editor" is a check.
# shortcut: a dependency can still be swapped that way, until yay itself stops doing it.
install_from_aur() {
  sudo -u "$1" yay -S --needed --noconfirm --removemake \
    --editmenu --answeredit=All --editor=bash --editorflags="$2 $3" "$3" </dev/null
}

install_flatpak_packages() {
  local -n apps="$1"
  [ ${#apps[@]} -eq 0 ] && return 0
  command -v flatpak >/dev/null 2>&1 || return 0

  echo "Installing Flatpak packages..."
  install_each Flatpak "$1" flatpak install --system --noninteractive -y flathub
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
  # An update restarts what it changed itself at the end, and only that.
  if updating && [[ "$1" == restart ]]; then
    return 0
  fi
  if in_chroot; then
    echo "Skipping 'systemctl $*' inside the install chroot -- it will apply on first boot."
    return 0
  fi
  sudo systemctl "$@"
}

# Switches a service on. In an update, one that somebody has masked stays off: systemctl refuses to
# switch those on, which would be the end of the update.
switch_on() {
  if updating && [[ "$(readlink "/etc/systemd/system/$1")" == /dev/null ]]; then
    echo "$1 is masked, so it stays off."
    return 0
  fi
  sudo systemctl enable "$1"
}

enable_services() {
  local -n svcs="$1"
  [ ${#svcs[@]} -eq 0 ] && return 0
  echo "Enabling services..."
  for s in "${svcs[@]}"; do
    switch_on "$s"
  done
}

mask_services() {
  local -n svcs="$1"
  [ ${#svcs[@]} -eq 0 ] && return 0
  echo "Masking services..."
  sudo systemctl mask "${svcs[@]}"
}

# Arch installs what looks up names like khione-svr.local, but doesn't have programs ask it.
# Only for IPv4 addresses: the Server lets the home network in over IPv4, so a browser given
# an IPv6 one would sit waiting for it.
configure_local_names() {
  echo "Turning on .local names..."
  sudo sed -i -E '/^hosts:/{/mdns/!s/\b(resolve|dns)\b/mdns4_minimal [NOTFOUND=return] \1/}' \
    "${KHIONE_NSSWITCH:-/etc/nsswitch.conf}"
}

# ufw.service loads the rules at startup only if ufw.conf says ENABLED=yes, and
# it ships saying no. `ufw enable` writes that, but also loads the rules into the
# running kernel right away, which is the installer's own when installing from the ISO.
enable_firewall_at_startup() {
  sudo sed -i 's/^ENABLED=.*/ENABLED=yes/' "${KHIONE_UFW_CONF:-/etc/ufw/ufw.conf}"
  echo "The firewall's rules are set, and it comes on at the first boot."
}

configure_firewall() {
  local -n rules="$1"
  local -n lan_rules="$2"
  local vpn_subnet="${3:-}"
  local kernel_release

  if updating; then
    ((${#rules[@]} + ${#lan_rules[@]})) || return 0
    command -v ufw >/dev/null || return 0
  fi
  echo "Configuring firewall..."
  if ! updating; then
    sudo pacman -S --needed --noconfirm ufw
    sudo ufw default deny incoming
    sudo ufw default allow outgoing
  fi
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
    # Only for the network it's on. That's the one its way out goes through: just
    # taking the first would find Docker's, which is listed before it.
    local iface subnet="" src
    local -a sources
    iface="$(ip -4 route show default 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="dev") print $(i+1)}' | head -1)" || true
    if [[ -n "$iface" ]]; then
      subnet="$(ip -4 route list scope link dev "$iface" 2>/dev/null | awk '{print $1; exit}')" || true
    fi
    if [[ -n "$subnet" ]]; then
      sources=("$subnet")
    else
      echo "WARNING: couldn't detect the LAN's subnet, so every private address is allowed instead."
      sources=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16)
    fi
    echo "Scoping ${#lan_rules[@]} rule(s) to ${sources[*]}${vpn_subnet:+ and the VPN, $vpn_subnet}..."
    for src in "${sources[@]}" ${vpn_subnet:+"$vpn_subnet"}; do
      for r in "${lan_rules[@]}"; do
        sudo ufw allow from "$src" to any port "${r%/*}" proto "${r#*/}"
      done
    done
  fi

  updating && return 0   # on or off, as it was
  if in_chroot; then
    enable_firewall_at_startup
    return 0
  fi

  kernel_release="$(uname -r)"
  if [[ ! -d "/lib/modules/$kernel_release" ]]; then
    # A kernel update removed the running kernel's modules, so it can't load them now.
    enable_firewall_at_startup
    return 0
  fi

  if ! sudo ufw --force enable; then
    echo "Warning: the firewall couldn't be turned on during the install."
    enable_firewall_at_startup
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
  # mdadm watches RAID arrays by itself, but stops if nobody has told it what to do when a drive
  # drops out. This has the dashboard say so at once.
  sudo install -Dm644 /dev/stdin /etc/mdadm.conf.d/khione.conf <<<"PROGRAM /usr/local/bin/khione-disks"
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
  # Everything Home Assistant keeps is in here, passwords and all. Its container
  # runs as root, so nobody else needs to be able to look.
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

# Home Assistant's container can change everything in /var/lib/hass, and this runs as root. So whatever
# is at target_file is only read if it's a file and not a link, and what's written is a new file that
# takes its place: a link would have root read or write any file on the computer.
merge_ha_configuration_snippet() {
  local snippet_file="$1"
  local target_file="$2"
  sudo python3 -I - "$snippet_file" "$target_file" <<'PY'
import os
import stat
import sys
import tempfile

BEGIN = b"# --- khione-ha-dashboard:begin (managed by the Khione installer, do not edit between markers) ---"
END = b"# --- khione-ha-dashboard:end ---"
snippet, target = sys.argv[1:]
mode, owner = 0o644, (0, 0)
try:
    # A pipe would keep it waiting for ever without O_NONBLOCK.
    with open(target, "rb", opener=lambda path, flags: os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        about = os.fstat(f.fileno())
        if not stat.S_ISREG(about.st_mode):
            raise OSError
        mode, owner, text = about.st_mode & 0o777, (about.st_uid, about.st_gid), f.read()
except FileNotFoundError:
    print("No existing HA configuration.yaml — seeding a fresh one.")
    text = b"default_config:\n"
except OSError:
    print(f"WARNING: {target} isn't an ordinary file, so Khione's part of it was left out.")
    sys.exit()

# Always taken out and put in again, as what's in the snippet changes from one version to the next.
# An earlier version of this, or somebody's own change, may have left more than one.
kept, inside = [], False
for line in text.split(b"\n"):
    if line in (BEGIN, END):
        inside = line == BEGIN
    elif not inside:
        kept.append(line)
with open(snippet, "rb") as f:
    text = b"\n".join(kept).rstrip(b"\n") + b"\n\n" + BEGIN + b"\n" + f.read() + END + b"\n"

handle, new = tempfile.mkstemp(prefix=".configuration.yaml.", dir=os.path.dirname(target))
try:
    with os.fdopen(handle, "wb") as f:
        f.write(text)
        os.fchmod(handle, mode)
        if not os.geteuid():
            os.fchown(handle, *owner)
    os.replace(new, target)
except BaseException:
    os.unlink(new)
    raise
PY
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

  # As in merge_ha_configuration_snippet: a link the container left here could lead root anywhere.
  local folder
  for folder in snapshots themes triggers pyscript www www/panels; do
    if [[ -L "/var/lib/hass/$folder" ]]; then
      echo "WARNING: /var/lib/hass/$folder is a link, so the dashboard wasn't put in. It has to be an ordinary folder."
      return 0
    fi
  done

  # The khione-system/-disks/-temps/ha-rss collector scripts (installed by
  # configure_host_collectors, run as root) write here; the HA container
  # only ever reads this directory.
  sudo install -d -m755 /var/lib/hass/snapshots
  sudo install -d -m755 /var/lib/hass/themes
  sudo install -d -m755 /var/lib/hass/triggers
  [[ -f /var/lib/hass/snapshots/khione_actions.json ]] || echo '{"action": null}' | sudo install -m644 /dev/stdin /var/lib/hass/snapshots/khione_actions.json

  sudo install -Dm644 "$dashboard_dir/khione-theme.yaml" /var/lib/hass/themes/khione.yaml

  # Each version of the panels gets its own folder, named after what's in it.
  # Browsers keep them for a month, and Home Assistant's own cache does too, so
  # at one address an update wouldn't be seen for weeks.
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
# owned by the user) go in the shared `media` group -- the welcome guide has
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
  # FIM_EXTRA_WATCH both cover a real directory from the start. Made as jellyfin: all of
  # /var/lib/jellyfin is Jellyfin's, and a link it left here could lead root anywhere.
  if [[ ! -d /var/lib/jellyfin/plugins ]]; then
    sudo setpriv --reuid=jellyfin --regid=jellyfin --clear-groups install -d -m750 /var/lib/jellyfin/plugins ||
      echo "WARNING: Couldn't make /var/lib/jellyfin/plugins."
  fi
}

# What the Server's setup tools (khione-arr-setup, khione-jellyfin-plugins,
# khione-setup-backup, khione-restore, khione-vpn-add-device, khione-setup-ha-integrations)
# share: khione_setup.py, which asks their questions, khione-setup-window,
# which shows them in a window, and the wording of its password prompt.
configure_setup_tools() {
  local lib_dir="$1"
  if [[ -z "$lib_dir" ]]; then
    echo "No setup tools for this mode, skipping."
    return 0
  fi
  echo "Installing the setup tools' window..."
  sudo install -Dm644 "$lib_dir/khione_setup.py" /usr/local/lib/khione/khione_setup.py
  sudo install -Dm755 "$lib_dir/khione-setup-window" /usr/local/bin/khione-setup-window
  # Only the Server's tools change the system, and this names each of them.
  [[ "${MODE:-server}" != server ]] ||
    sudo install -Dm644 "$lib_dir/org.khione.setup.policy" /usr/share/polkit-1/actions/org.khione.setup.policy
}

# A setup tool, and its entry in KRunner. The entry opens it in
# khione-setup-window; typed in a terminal, it asks there instead.
install_setup_tool() {
  local tool_file="$1" name="$2" comment="$3" icon="$4" keywords="$5"
  local command
  command="$(basename "$tool_file")"
  sudo install -Dm755 "$tool_file" "/usr/local/bin/$command"
  sudo tee "/usr/share/applications/$command.desktop" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=$name
Comment=$comment
Icon=$icon
Exec=/usr/local/bin/khione-setup-window $command
Terminal=false
Categories=System;
Keywords=$keywords
EOF
}

# Puts files in a folder, each in one go. install(1) takes the old one away first, and if the power
# goes then there's an empty one. For what somebody needs to finish an update that stopped.
#   install_whole <mode> <folder> <files...>
install_whole() {
  local mode="$1" folder="$2" file new
  sudo install -d -m755 "$folder"
  for file in "${@:3}"; do
    new="$folder/.${file##*/}.khione-new"
    sudo install -m"$mode" "$file" "$new"
    sudo sync "$new"
    sudo mv -fT "$new" "$folder/${file##*/}"
  done
}

# What Khione's windows share: khione_launch.py (what their buttons do) and
# khione_ui.py (the Qt pieces, unused on Xfce). They import both from here.
install_window_library() {
  echo "Installing the library Khione's windows share..."
  install_whole 644 /usr/local/lib/khione "$1"/*.py
}

# khione-jellyfin-plugins: installs and sets up Trakt, TheTVDB, AniList,
# Ani-Sync (MyAnimeList) and Intro Skipper. It can't run here: it signs in
# with the admin account the setup wizard creates on first boot, so this
# only installs the command and the welcome window says when to run it.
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
  install_setup_tool "$tool_file" "Set Up Jellyfin Plugins" \
    "Add Trakt and MyAnimeList sync, Skip Intro buttons and anime metadata to Jellyfin" \
    preferences-plugin "trakt;myanimelist;anime;intro;"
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
  sudo install -d -m755 "$dest" "$dest/fonts" "$dest/status" "$dest/youtube"
  sudo install -m644 "$page_dir"/{home.css,home.js,youtube.js,server-badge.png} "$dest/"
  sudo install -m644 "$fonts_dir"/{JetBrainsMono-Regular.subset.woff2,JetBrainsMono-Bold.subset.woff2,OFL.txt} "$dest/fonts/"
  # @USER@ first: "@USER@@@HOSTNAME@" has to come out as user@hostname.
  local host
  host="$(head -n1 /etc/hostname 2>/dev/null | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"
  local page
  for page in index.html youtube.html; do
    sed -e "s/@USER@/$user/g" -e "s/@HOSTNAME@/${host:-khione-svr}/g" "$page_dir/$page" |
      sudo install -m644 /dev/stdin "$dest/$page"
  done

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

# Cockpit in Catppuccin Mocha: most pages through /etc/cockpit/branding, where Cockpit looks
# for a machine's branding, and the few that don't load that through a copy of the page.
configure_cockpit_theme() {
  local theme_dir="$1"
  if [[ -z "$theme_dir" ]]; then
    echo "No Cockpit theme for this mode, skipping."
    return 0
  fi
  echo "Installing the Khione Mocha theme for Cockpit..."
  sudo install -Dm644 "$theme_dir/branding.css" /etc/cockpit/branding/branding.css
  sudo install -Dm755 "$theme_dir/khione-cockpit-theme" /usr/local/bin/khione-cockpit-theme
  sudo install -Dm644 "$theme_dir/khione-cockpit-theme.hook" /etc/pacman.d/hooks/khione-cockpit-theme.hook
  sudo /usr/local/bin/khione-cockpit-theme ||
    echo "WARNING: some of Cockpit's pages keep their own look. Try again with: sudo khione-cockpit-theme"
}

# ---------------------------------------------------------------------
# Immich (photos), as the containers Immich itself puts together.
#
# /var/lib/immich is for root only: its containers run as root, and nobody else
# here should be able to look through the photos or the database.
#
# DB_PASSWORD is made once and never again. Postgres takes it when it first
# starts, so a new one would lock Immich out of its own data. IMMICH_VERSION
# isn't set, so it's always the newest release: khione-containers-update gets it
# nightly. Set it in /etc/immich/.env to stay on one.
#
# If it won't start, with "failed to create endpoint ... operation not
# supported", a kernel update is waiting for a restart. Its containers need a
# network between them, and the running kernel's modules for that are gone.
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

  # Its colours. They go in Immich's database, so this waits for Immich's first start.
  sudo install -Dm644 "$compose_dir/khione-mocha.css" /usr/local/lib/khione/immich-theme/khione-mocha.css
  sudo install -Dm755 "$compose_dir/khione-immich-theme" /usr/local/bin/khione-immich-theme
  sudo install -Dm644 "$compose_dir/khione-immich-theme.service" /etc/systemd/system/khione-immich-theme.service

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
# Docker opens the ports it publishes in iptables chains of its own, past
# ufw, so by itself every one of them is open to whoever can reach the
# server. DOCKER-USER is the chain it leaves for rules like these, checked
# before its own. They let in the LAN, the VPN's devices, and containers
# talking to each other (over Docker's bridges: Sonarr reaches qBittorrent
# on 8090 that way), and drop the rest.
#
# They go in before Docker starts, so there's no moment without them:
# Docker makes the chain only if it isn't there, and leaves what's in it.
# With no network to look at, which is how a start after a power cut can
# go, they let in every private address, but never the internet.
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
iface="$(ip -4 route show default | awk '{for (i=1;i<=NF;i++) if ($i=="dev") print $(i+1)}' | head -1)" || true
subnet=""
if [[ -n "$iface" ]]; then
  subnet="$(ip -4 route list scope link dev "$iface" | awk '{print $1; exit}')" || true
fi
if [[ -n "$subnet" ]]; then
  lan=("$subnet")
else
  echo "Couldn't tell which network is the LAN, so every private address is let in until this runs again." >&2
  lan=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16)
fi
iptables -N KHIONE-DOCKER-LAN 2>/dev/null || iptables -F KHIONE-DOCKER-LAN
iptables -A KHIONE-DOCKER-LAN -i wg0 -j RETURN       # VPN devices: only known keys get in
iptables -A KHIONE-DOCKER-LAN -i docker0 -j RETURN   # containers talking to each other
iptables -A KHIONE-DOCKER-LAN -i br-+ -j RETURN      # (Docker names its networks br-<id>)
for source in "${lan[@]}"; do
  iptables -A KHIONE-DOCKER-LAN -s "$source" -j RETURN
done
iptables -A KHIONE-DOCKER-LAN -j DROP
iptables -N DOCKER-USER 2>/dev/null || true
iptables -C DOCKER-USER -p tcp -m multiport --dports "$ports" -j KHIONE-DOCKER-LAN 2>/dev/null ||
  iptables -I DOCKER-USER -p tcp -m multiport --dports "$ports" -j KHIONE-DOCKER-LAN
EOF
  sudo tee /etc/systemd/system/khione-docker-user-lockdown.service >/dev/null <<EOF
[Unit]
Description=Keep Docker-published web ports to the LAN and VPN (DOCKER-USER, not ufw)
Wants=network-online.target
After=network-online.target ufw.service
Before=docker.service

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
  switch_on khione-docker-user-lockdown.service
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
  # Made as qBittorrent, whose folder this is: a link it left here could
  # lead root anywhere.
  local qbt_dir=/var/lib/arr/qbittorrent
  if [[ ! -f "$qbt_dir/qBittorrent/qBittorrent.conf" ]]; then
    printf '[Preferences]\nWebUI\\LocalHostAuth=false\nWebUI\\Port=8090\n' |
      sudo bash -c 'cd "$1" && exec setpriv --reuid="$2" --regid="$3" --clear-groups bash -c \
        "umask 077; mkdir -p qBittorrent && cd qBittorrent && rm -f qBittorrent.conf && cat >qBittorrent.conf"' _ "$qbt_dir" "$uid" "$gid" ||
      echo "WARNING: Couldn't put qBittorrent's first settings in $qbt_dir/qBittorrent."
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
  # Fetches songs Lidarr has no album for, from a list. The start page shows how it's going.
  sudo install -Dm755 "$assets_dir/khione-youtube-songs" /usr/local/lib/khione/khione-youtube-songs
  sudo install -m644 "$assets_dir"/{khione-youtube-songs.service,khione-youtube-songs.timer} /etc/systemd/system/
  # Imports the rest of what Lidarr turns away: packed, one file per disc, or another edition.
  sudo install -Dm755 "$assets_dir/khione-failed-imports" /usr/local/bin/khione-failed-imports
  sudo install -m644 "$assets_dir"/{khione-failed-imports.service,khione-failed-imports.timer} /etc/systemd/system/
  # Has Sonarr, Radarr and Lidarr replace torrents nobody has the rest of any more.
  sudo install -Dm755 "$assets_dir/khione-stalled-downloads" /usr/local/bin/khione-stalled-downloads
  sudo install -m644 "$assets_dir"/{khione-stalled-downloads.service,khione-stalled-downloads.timer} /etc/systemd/system/
  systemctl_live daemon-reload

  # Sonarr, Radarr, Lidarr and Seerr reach Jellyfin, which runs on the
  # host, at the stack network's gateway. ufw drops that by default.
  if command -v ufw &>/dev/null; then
    sudo ufw allow from 172.31.73.0/24 to any port 8096 proto tcp comment 'download apps to Jellyfin'
    sudo ufw allow from 172.31.73.0/24 to any port 9697 proto tcp comment 'Lidarr to its search helper'
  fi

  if [[ -f "$assets_dir/khione-arr-setup" ]]; then
    install_setup_tool "$assets_dir/khione-arr-setup" "Set Up Downloads" \
      "Connect ProtonVPN and wire Sonarr, Radarr, Lidarr, Prowlarr, qBittorrent, Bazarr and Seerr together" \
      folder-download "torrent;sonarr;radarr;lidarr;prowlarr;protonvpn;"
  fi
}

# ---------------------------------------------------------------------
# Off-site backup: restic -> rsync.net (a dedicated restic/Borg account,
# not a general-purpose cloud drive). Off-site-only per this project's
# decision -- no local second copy this pass. Secrets follow
# configure_immich()'s convention exactly: generated once into root-only
# files under /etc/khione-backup, never passed as a CLI arg (restic's own
# --password-file and -o sftp.args flags keep them out of `ps`), never
# regenerated on reinstall. The actual rsync.net account and SSH host-key
# trust step can't be automated -- khione-setup-backup (installed below)
# is the one-time tool for that.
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

  install_setup_tool "$assets_dir/khione-setup-backup" "Set Up Off-Site Backup" \
    "Connect this server's nightly backups to your rsync.net account" \
    drive-harddisk "backup;restic;rsync;"
  install_setup_tool "$assets_dir/khione-restore" "Restore From Backup" \
    "Put photos, Home Assistant, Jellyfin and more back as they were on an earlier day" \
    edit-undo "backup;restore;undo;restic;"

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

# Back Up This PC, on Desktop: the home folder goes to the Khione Server. Nothing runs until somebody
# has set it up, which is also what switches its timer on.
configure_pc_backup() {
  local assets_dir="$1"
  [[ -n "$assets_dir" ]] || return 0
  echo "Installing Back Up This PC..."
  install_setup_tool "$assets_dir/khione-pc-backup" "Back Up This PC" \
    "Send this PC's files to your Khione Server every day" \
    drive-harddisk "backup;restore;server;"
  sudo install -Dm644 -t /etc/systemd/user "$assets_dir"/khione-pc-backup.{service,timer}
}

# ---------------------------------------------------------------------
# WireGuard VPN. The server's key is generated once and never regenerated on
# reinstall (same as configure_immich's secrets) -- every device's config
# depends on it. Devices, and the hostname they dial, are added afterwards
# with khione-vpn-add-device. Forwarding 51820/udp on the router can't be
# automated; the welcome guide covers it.
# ---------------------------------------------------------------------
configure_vpn() {
  local assets_dir="$1" subnet="$2"
  if [[ -z "$assets_dir" ]]; then
    echo "No VPN for this mode, skipping."
    return 0
  fi
  echo "Installing WireGuard VPN..."
  install_setup_tool "$assets_dir/khione-vpn-add-device" "Add VPN Device" \
    "Let a phone or laptop reach this server from anywhere" \
    network-vpn "wireguard;phone;laptop;remote;"
  sudo install -m644 "$assets_dir/khione-ddns.service" "$assets_dir/khione-ddns.timer" /etc/systemd/system/

  if ! sudo test -f /etc/wireguard/wg0.conf; then
    local key
    key="$(wg genkey)"  # on its own line, so that a failure stops here and not with an empty key saved
    printf '[Interface]\nAddress = %s.1/24\nListenPort = 51820\nPrivateKey = %s\n' "${subnet%.*}" "$key" |
      sudo install -Dm600 /dev/stdin /etc/wireguard/wg0.conf
  fi
  systemctl_live daemon-reload
}

# ---------------------------------------------------------------------
# Set Up Home Assistant: adds the Weather, System Monitor and
# Speedtest.net integrations the dashboard shows, through the same
# config-flow API as Home Assistant's own Add Integration button. It
# needs an access token, which only a signed-in person can make, so it
# can't run here. HACS has no tool of its own: Home Assistant 2026.11
# made it the built-in Marketplace, where pyscript is a normal install.
# ---------------------------------------------------------------------
configure_ha_setup_tool() {
  local dashboard_dir="$1"
  if [[ -z "$dashboard_dir" ]]; then
    echo "No HA dashboard for this mode, skipping its setup tool."
    return 0
  fi
  install_setup_tool "$dashboard_dir/khione-setup-ha-integrations" "Set Up Home Assistant" \
    "Add the weather, processor, memory and internet speed the dashboard shows" \
    go-home "integrations;weather;speedtest;dashboard;"
}

configure_greetd() {
  local session_cmd="${1:-/usr/bin/startplasma-wayland}"
  if updating && [[ ! -d /etc/greetd ]]; then
    return 0   # another login screen took its place
  fi
  echo "Configuring greetd..."
  sudo tee /etc/greetd/config.toml >/dev/null <<EOF
[terminal]
vt = 1

[default_session]
command = "tuigreet --remember --remember-session --time --time-format '%Y-%m-%d %H:%M:%S' --width 80 --container-padding 2 --greeting 'Please enter your password.' --cmd $session_cmd"
EOF
}

# Has the password typed at sign-in, on the login screen or a text console, open the wallet as
# well: KWallet, or GNOME Keyring on Xfce. These files are complete ones, because whatever kind
# of rule one leaves out comes from pam.d/other, which refuses everyone.
configure_pam() {
  local module="$1" options="$2"
  if updating && [[ ! -d /etc/greetd ]]; then
    return 0
  fi
  echo "Configuring PAM..."
  sudo tee /etc/pam.d/greetd >/dev/null <<EOF
#%PAM-1.0
auth       required     pam_securetty.so
auth       requisite    pam_nologin.so
auth       include      system-local-login
auth       optional     $module
account    include      system-local-login
session    include      system-local-login
session    optional     $module $options
EOF

  sudo tee /etc/pam.d/login >/dev/null <<EOF
#%PAM-1.0
auth       requisite    pam_nologin.so
auth       include      system-local-login
auth       optional     $module
account    include      system-local-login
session    include      system-local-login
session    optional     $module $options
password   include      system-local-login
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

  if updating; then
    update_dotfiles "$@"
    return
  fi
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
  fit_dotfiles "$arch_user" "$USER_CONFIG" "$USER_HOME"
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
  if [[ -f "$profile" ]] && ! grep -qE '^(vulkan-radeon|vulkan-intel)$' < <(gpu_driver_packages 2>/dev/null); then
    sudo -u "$arch_user" sed -i 's/^RecEncoder=ffmpeg_vaapi_tex$/RecEncoder=obs_x264/' "$profile"
  fi
}

# The same for an update, file by file: a setting somebody changed or took away stays that way.
# Khione's own version of it goes in a folder beside, for update.py to tell them about. They're made
# ready first and then moved, so one is never left half done when the update stops there.
update_dotfiles() {
  local arch_user="$1" src="$2" ready="$USER_HOME/.cache/khione/new-settings" part file name
  echo "Updating the settings nobody changed..."
  sudo -u "$arch_user" rm -rf "$ready"
  sudo -u "$arch_user" mkdir -p "$ready"
  sudo -u "$arch_user" cp -rP "$src/." "$ready"
  fit_dotfiles "$arch_user" "$ready/config" "$USER_HOME"
  for part in config local themes; do
    [[ -d "$src/$part" ]] || continue
    while IFS= read -r -d '' file; do
      name=".$part/$file"
      # shellcheck disable=SC2088  # that's how it's written in the lists
      if kept "~/$name"; then
        sudo install -Dm644 "$ready/$part/$file" "$KHIONE_UPDATE/new/~/$name"
      else
        # shellcheck disable=SC2016  # that shell fills them in
        sudo -u "$arch_user" bash -c 'mkdir -p "$(dirname "$2")"; [[ ! -f "$2" ]] || chmod --reference="$2" "$1"; mv -T "$1" "$2"' \
          _ "$ready/$part/$file" "$USER_HOME/$name"
      fi
    done < <(cd "$src/$part" && find . ! -type d -printf '%P\0')
  done
  sudo -u "$arch_user" rm -rf "$ready"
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
  # The ISO keeps no execute permissions, so its programs need theirs back.
  local program
  for program in "$src_dir"/usr/local/bin/*; do
    [[ ! -f "$program" ]] || sudo chmod 755 "/usr/local/bin/${program##*/}"
  done
}

# Dirn's YAMIS icons, which every theme uses: the newest there are, at each install and update.
install_yamis() {
  local url="$1" new=/usr/share/icons/.YAMIS.khione-new archive
  echo "Downloading the newest YAMIS icons..."
  archive="$(mktemp)"
  sudo rm -rf "$new"
  sudo mkdir -p "$new"
  if curl -fsSL --retry 3 -m 300 -o "$archive" "$url" &&
    sudo tar -xzf "$archive" --no-same-owner --strip-components=1 -C "$new" && [[ -f "$new/index.theme" ]]; then
    sudo rm -rf /usr/share/icons/YAMIS
    sudo mv -T "$new" /usr/share/icons/YAMIS
  else
    sudo rm -rf "$new"
    echo "WARNING: couldn't download the newest YAMIS icons. Any that are there already stay, and the next update of Khione tries again."
  fi
  rm -f "$archive"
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
  # Root's own, not whoever's number the archive was packed with: that's usually the user's.
  sudo tar -xzf "$archive" --no-same-owner -C /usr/share/icons/
}

configure_cursor_theme() {
  local theme_name="$1"
  local size="$2"
  if [[ -z "$theme_name" ]]; then
    echo "No cursor theme for this mode, skipping."
    return 0
  fi
  updating && return 0   # they may have picked another since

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

  # Prints one harmless -Wnonnull-compare warning.
  sudo -u "$arch_user" gcc -shared -fPIC -O2 -Wall \
    -o "$lib/kitty-alpha.so" "$lib/kitty-alpha.c" -ldl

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
  local kara_git_url="$2"
  local kara_git_ref="$3"
  local source_dir="/home/$arch_user/.local/src/kara"
  local plasmoid_dir="/home/$arch_user/.local/share/plasma/plasmoids/org.dhruv8sh.kara"

  if updating && [[ -d "$plasmoid_dir" && "$(sudo -u "$arch_user" git -C "$source_dir" rev-parse HEAD 2>/dev/null)" == "$kara_git_ref" ]]; then
    echo "The Kara pager is this version already."
    return 0
  fi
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

# Khione Welcome, which opens at the first login, and Khione Hub, which has a
# button for every tool Khione adds. $3 is the edition's own content:
# welcome.json (the first steps), hub.json (the tools), logo.png and, except
# on ULW, guide.md.
install_welcome_and_hub() {
  local arch_user="$1" common_dir="$2" content_dir="$3"
  echo "Installing Khione Welcome and Khione Hub..."

  sudo install -Dm755 "$common_dir/welcome/khione-welcome" /usr/local/bin/khione-welcome
  sudo install -Dm755 "$common_dir/hub/khione-hub" /usr/local/bin/khione-hub
  sudo install -Dm755 "$common_dir/report/khione-report" /usr/local/bin/khione-report
  sudo install -Dm644 "$common_dir/report/khione-report.desktop" /usr/share/applications/khione-report.desktop
  sudo rm -rf /usr/local/share/khione/welcome
  sudo install -d -m755 /usr/local/share/khione/welcome
  sudo install -m644 "$content_dir"/* /usr/local/share/khione/welcome/

  sudo install -Dm644 /dev/stdin /usr/share/applications/khione-welcome.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Khione Welcome
Comment=What to do first, and how things work
Icon=help-about
Exec=/usr/local/bin/khione-welcome
Terminal=false
Categories=System;
Keywords=guide;help;start;setup;
EOF
  sudo install -Dm644 /dev/stdin /usr/share/applications/khione-hub.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Khione Hub
Comment=Every tool Khione adds, in one place
Icon=/usr/local/share/khione/welcome/logo.png
Exec=/usr/local/bin/khione-hub
Terminal=false
Categories=System;
Keywords=tools;setup;settings;commands;
EOF

  local autostart_dir="/home/$arch_user/.config/autostart"
  sudo -u "$arch_user" mkdir -p "$autostart_dir"
  sudo -u "$arch_user" tee "$autostart_dir/khione-welcome.desktop" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Khione Welcome
Exec=/usr/local/bin/khione-welcome --first-boot
X-KDE-autostart-after=plasma-desktop
OnlyShowIn=KDE;XFCE;
EOF
}

# Set Dashboard Page, and the sign-in entry that opens the page it saves.
configure_dashboard_launcher() {
  local arch_user="$1" dashboard_dir="$2"
  if [[ -z "$dashboard_dir" ]]; then
    echo "No dashboard page for this mode, skipping."
    return 0
  fi
  echo "Installing the dashboard page..."

  sudo install -m755 "$dashboard_dir"/{khione-set-dashboard-url,khione-dashboard-url-launch} /usr/local/bin/

  sudo install -Dm644 /dev/stdin /usr/share/applications/khione-set-dashboard-url.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Set Dashboard Page
Comment=Choose the page Firefox opens when you sign in
Exec=/usr/local/bin/khione-set-dashboard-url
Icon=firefox
Terminal=false
Categories=Settings;
Keywords=dashboard;homepage;url;firefox;
EOF

  local autostart_dir="/home/$arch_user/.config/autostart"
  sudo -u "$arch_user" mkdir -p "$autostart_dir"
  sudo -u "$arch_user" tee "$autostart_dir/khione-dashboard-launch.desktop" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Khione Dashboard
Exec=/usr/local/bin/khione-dashboard-url-launch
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

  local -a metadata_rows=()
  mapfile -t metadata_rows < <(python3 "$metadata_helper_source" installer-rows "$metadata_source_file")

  if [ "${#metadata_rows[@]}" -eq 0 ]; then
    echo "No valid profiles found in theme metadata: $metadata_source_file"
    exit 1
  fi

  local -a required_knsv_files=()
  local -a required_wallpapers=()
  local -a required_dotfiles=()
  local row knsv wallpaper dotfiles

  for row in "${metadata_rows[@]}"; do
    IFS="$entry_sep" read -r _ knsv wallpaper dotfiles <<<"$row"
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

  # The theme switcher does its work with konsave, and puts it back in order itself when a new
  # version of Python breaks it.
  if ! updating || ! sudo -u "$arch_user" env HOME="$user_home" "$user_bin/konsave" --version &>/dev/null; then
    echo "Installing konsave..."
    sudo -u "$arch_user" env HOME="$user_home" pipx install --force konsave==2.3.0
  fi

  sudo -u "$arch_user" cp "$switcher_source" "$switcher_script"
  sudo -u "$arch_user" cp "$metadata_helper_source" "$metadata_helper_script"
  sudo -u "$arch_user" chmod +x "$switcher_script"
  sudo -u "$arch_user" chmod +x "$metadata_helper_script"
  sudo install -m755 "$(dirname "$switcher_source")/khione-theme-window" /usr/local/bin/khione-theme-window

  # An update takes away the ones Khione has dropped by itself, and somebody may have added their own.
  updating || sudo -u "$arch_user" find "$user_profiles_dir" -maxdepth 1 -type f -name '*.knsv' -delete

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
  updating || sudo -u "$arch_user" find "$user_wallpapers_dir" -maxdepth 1 -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.webp' \) -delete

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
  updating || sudo -u "$arch_user" find "$user_dotfiles_dir" -mindepth 1 -maxdepth 1 -type d -exec rm -rf {} +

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
Comment=Change the colours, wallpaper, icons and panels together
Exec=/usr/local/bin/khione-theme-window
Icon=preferences-desktop-theme
Terminal=false
Categories=Settings;DesktopSettings;
Keywords=wallpaper;colours;appearance;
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
  local wallpaper
  wallpaper="$(python3 "$metadata_helper_script" installer-rows "$user_metadata_file" |
    awk -F$'\x1f' -v tid="$theme_id" '$1==tid{print $3}')"
  if [ -f "$user_wallpapers_dir/${wallpaper:-none}" ]; then
    install_wallpaper_autostart "$arch_user" "$user_wallpapers_dir/$wallpaper"
  fi
}

# Whether the one here is from before this version of Khione. Nobody's is, if they took it off.
older_yabridge() {
  local have want
  have="$(pacman -Q yabridge 2>/dev/null | cut -d' ' -f2)" || return 1
  want="$(sed -n 's/^pkgver=//p' "$1")-$(sed -n 's/^pkgrel=//p' "$1")"
  [[ -n "$have" && "$(vercmp "$have" "$want")" -lt 0 ]]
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
  sudo install -m644 -o "$arch_user" "$recipe" "$build_dir/PKGBUILD"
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
  local audio_dir="$repo_root/editions/desktop/audio"
  local f

  echo "Setting up audio production environment..."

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
  for f in khione-vst khione-vst-miku khione-vst-wineloader khione-fl-studio khione-plugins bitwig-studio; do
    sudo install -Dm755 "$audio_dir/$f" "/usr/local/bin/$f"
  done
  sudo install -Dm644 "$audio_dir/music-production.md" /usr/local/share/doc/khione/music-production.md
  sudo install -Dm644 -t /usr/share/applications \
    "$audio_dir/khione-plugins.desktop" "$audio_dir/khione-plugins-miku.desktop" \
    "$audio_dir/khione-plugins-fl-studio.desktop"
  sed "s/@@ARCH_USER@@/$arch_user/g" "$audio_dir/yabridge-sync.hook" \
    | sudo install -Dm644 /dev/stdin /etc/pacman.d/hooks/khione-yabridge-sync.hook

  echo "Audio production environment ready."
  echo "Windows plugins for Bitwig: open 'Windows Plugins' from KRunner."
}

# Khione Updates: its window, the daily look for a newer version, and the keys that has to be signed with.
configure_updates() {
  local src="$1" key
  echo "Installing Khione Updates..."
  install_whole 644 /usr/local/lib/khione "$src/khione_update.py"
  sudo install -d -m755 /usr/local/lib/khione/update-keys
  for key in "$src"/keys/*.pub; do
    [[ ! -e "$key" ]] || install_whole 644 /usr/local/lib/khione/update-keys "$key"
  done
  # One that's no longer trusted goes, whatever else. After the new ones, so there's never none.
  for key in /usr/local/lib/khione/update-keys/*.pub; do
    [[ -e "$src/keys/${key##*/}" ]] || sudo rm -f "$key"
  done
  install_whole 755 /usr/local/bin "$src/khione-update" "$src/khione-updates"
  # Not even for a moment: an update that stops needs what somebody has in it to go on.
  if kept etc/khione/updates.conf; then
    sudo install -Dm644 "$src/updates.conf" "$KHIONE_UPDATE/new/etc/khione/updates.conf"
  else
    sudo install -Dm644 "$src/updates.conf" /etc/khione/updates.conf
  fi
  sudo install -Dm644 "$src/org.khione.updates.policy" /usr/share/polkit-1/actions/org.khione.updates.policy
  sudo install -Dm644 "$src/khione-updates.desktop" /usr/share/applications/khione-updates.desktop
  sudo install -Dm644 -t /etc/systemd/user "$src"/khione-update-check.{service,timer}
  sudo systemctl enable --global khione-update-check.timer
}

# Which Khione this is, for the updates after it. What the one-off steps are for, a new install has already.
note_version() {
  local repo_root="$1" edition="$2" arch_user="$3" version
  version="$(<"$repo_root/VERSION")"
  echo "This is Khione $version."
  sudo install -Dm644 /dev/stdin /etc/khione/release <<EOF
VERSION=$version
EDITION=$edition
KHIONE_USER=$arch_user
EOF
  find "$repo_root/one-off" -name '*.sh' -printf '%f\n' | sort | sudo install -Dm644 /dev/stdin /var/lib/khione/one-off-done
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
  local script_name path_name service_name unit unit_source target

  script_name="$(basename "$script_source")"
  path_name="$(basename "$path_unit_source")"
  service_name="$(basename "$service_unit_source")"

  sudo -u "$arch_user" mkdir -p "$user_bin" "$user_systemd_dir"
  sudo -u "$arch_user" cp "$script_source" "$user_bin/$script_name"
  sudo -u "$arch_user" chmod +x "$user_bin/$script_name"
  sudo -u "$arch_user" cp "$path_unit_source" "$user_systemd_dir/$path_name"
  sudo -u "$arch_user" cp "$service_unit_source" "$user_systemd_dir/$service_name"

  # No systemd --user instance is running yet to "systemctl --user enable"
  # against at install time -- this is the same .wants symlink that command
  # would create. The user's real --user manager picks it up normally at
  # first login. The target has to be the unit's own: a service that waits for
  # the desktop but belongs to default.target makes a loop, and systemd breaks
  # it by dropping parts of Plasma, like the one that asks for passwords.
  for unit_source in "$path_unit_source" "$service_unit_source"; do
    unit="$(basename "$unit_source")"
    target="$(sed -n 's/^WantedBy=//p' "$unit_source")"
    sudo -u "$arch_user" mkdir -p "$user_systemd_dir/$target.wants"
    sudo -u "$arch_user" ln -sf "../$unit" "$user_systemd_dir/$target.wants/$unit"
  done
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

  # Catppuccin Mocha theme (the distro default). The file only names the
  # theme's address: it changes along with Discord, so BD fetches it each
  # time. Goes into BD's Themes folder so it's visible/toggleable there (BD lists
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
  sudo -u "$arch_user" cp "$guard_dir/mocha.theme.css" "$themes_dir/mocha.theme.css"
  sudo -u "$arch_user" cp "$guard_dir/mocha.theme.css" "$channel_dir/custom.css"
  if updating && [[ -f "$channel_dir/settings.json" ]]; then
    return 0   # they may have switched it off
  fi
  if ! sudo -u "$arch_user" python3 -I - "$channel_dir/settings.json" <<'EOF'
import json
import sys

path = sys.argv[1]
try:
    with open(path) as f:
        data = json.load(f)
except (FileNotFoundError, json.JSONDecodeError):
    data = {}
data.setdefault("customcss", {})["customcss"] = True
with open(path, "w") as f:
    json.dump(data, f, indent=4)
EOF
  then
    echo "WARNING: couldn't turn on Discord's theme. In Discord: Settings > Themes > Catppuccin Mocha."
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

# The theme itself is one of the desktop dotfiles. Nothing here waits for the desktop: it's
# done before anyone can have opened Feishin.
configure_feishin_theme() {
  local arch_user="$1" guard_dir="$2"
  local units="/home/$arch_user/.config/systemd/user"

  echo "Having Feishin start in Khione Mocha..."
  sudo install -Dm755 "$guard_dir/khione-feishin-theme" /usr/local/bin/khione-feishin-theme
  sudo install -d -m755 /usr/local/lib/khione/feishin-theme
  sudo install -m644 "$guard_dir"/feishin-theme/* /usr/local/lib/khione/feishin-theme/
  sudo -u "$arch_user" mkdir -p "$units/default.target.wants"
  sudo -u "$arch_user" cp "$guard_dir/khione-feishin-theme.service" "$units/"
  sudo -u "$arch_user" ln -sf ../khione-feishin-theme.service "$units/default.target.wants/"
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
