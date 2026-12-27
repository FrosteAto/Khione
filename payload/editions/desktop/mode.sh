#!/bin/bash
set -euo pipefail

MODE_NAME="desktop"

OFFICIAL_PACKAGES=(
  xorg plasma plasma-workspace greetd greetd-tuigreet kwallet kwallet-pam libsecret
  curl unzip
  ufw nano btop fastfetch flatpak kitty dolphin
  firefox steam krita godot obs-studio audacity elisa blender kdenlive libreoffice gwenview mpv easyeffects calf darktable anki
  feishin             # music from the Khione Server's Jellyfin (replaced Spotify)
  python python-pip python-pipx python-virtualenv php composer nodejs npm docker docker-compose make cmake git archiso partitionmanager
  cups cups-pdf print-manager sane skanlite hplip avahi nss-mdns
  libinput libwacom xf86-input-wacom
  pyside6             # Khione's own windows
  noto-fonts noto-fonts-cjk noto-fonts-emoji ttf-dejavu ttf-jetbrains-mono
  sof-firmware
  wine wine-mono wine-gecko winetricks 7zip
  yabridgectl         # Windows plugins for Bitwig
  pipewire-jack       # JACK through PipeWire, for Bitwig and other audio apps
  realtime-privileges
  lib32-pipewire lib32-libpulse lib32-alsa-lib lib32-alsa-plugins
  gimp inkscape carla ark qbittorrent prismlauncher protontricks kamoso
  arch-audit informant audit libnotify
  pacman-contrib      # khione-tidy-packages removes old downloads with it
)

# The installer adds graphics drivers for the GPU it finds; Steam's 32-bit games need
# the 32-bit Vulkan driver as well.
GPU_DRIVERS_32BIT=true

AUR_PACKAGES=(
  discord betterdiscord-installer-bin betterdiscordctl visual-studio-code-bin
  gamescope unityhub proton-vpn-gtk-app
  jellyfin-desktop    # films and shows from the Khione Server's Jellyfin
  kwin-effects-better-blur-dx kwin-effect-rounded-corners-git
  kwin-scripts-krohnkite  # not the -git one: its site times out on a full copy of the source
  bitwig-studio
  lsp-plugins hayase-desktop-bin input-wacom-dkms-git
  millennium
  # tone3000-plugin disabled: slow install
  aide
)

FLATPAK_PACKAGES=(
  com.usebottles.bottles
)

SERVICES_ENABLE=(
  NetworkManager.service greetd.service ufw.service
  avahi-daemon.service   # finds the Server by name, and printers
  cups.socket            # printing starts when something prints
  bluetooth.service
)
SERVICES_MASK=()

FIREWALL_RULES=()

SETUP_AUDIO_PRODUCTION=true
SETUP_THEMING_GUARDS=true
ICON_THEME_REL="YAMIS.tar.gz"

# No fail2ban/CrowdSec/apparmor here -- no sshd on this edition to
# protect, and AppArmor's documented systemd-boot+UKI+Secure-Boot boot
# risk can't be ruled out on hardware this installer doesn't control
# the way it could be confirmed safe on the server. AIDE/auditd/sysctls/
# pam_faillock/the update timer all still apply -- generic hardening,
# not tied to running an exposed service.
SETUP_SECURITY_HARDENING="true"
FIM_SCOPE="system-only"
