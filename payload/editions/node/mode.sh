#!/bin/bash
set -euo pipefail

MODE_NAME="node"

OFFICIAL_PACKAGES=(
  linux-lts linux-lts-headers linux-firmware
  xorg plasma plasma-workspace greetd greetd-tuigreet kwallet kwallet-pam libsecret
  ufw nano btop flatpak kitty dolphin fastfetch firefox sof-firmware git partitionmanager 7zip
  python python-pip python-pipx
  avahi nss-mdns
  pyside6             # Khione's own windows
  noto-fonts noto-fonts-cjk noto-fonts-emoji ttf-dejavu ttf-jetbrains-mono
  arch-audit informant audit libnotify
  pacman-contrib      # khione-tidy-packages removes old downloads with it
)

AUR_PACKAGES=( aide )

SERVICES_ENABLE=(
  NetworkManager.service greetd.service ufw.service
  avahi-daemon.service   # finds the Server by name
  bluetooth.service
)
SERVICES_MASK=( sleep.target suspend.target hibernate.target hybrid-sleep.target )

FIREWALL_RULES=()

# Set Dashboard Page: a web page that opens at every sign-in.
DASHBOARD_LAUNCHER_DIR_REL="editions/node/dashboard"

# See payload/editions/desktop/mode.sh for why fail2ban/CrowdSec/apparmor
# are deliberately left out here.
SETUP_SECURITY_HARDENING="true"
FIM_SCOPE="system-only"

ICON_THEME_REL="YAMIS.tar.gz"
