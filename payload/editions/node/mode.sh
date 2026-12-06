#!/bin/bash
set -euo pipefail

MODE_NAME="node"

OFFICIAL_PACKAGES=(
  linux-lts linux-lts-headers linux-firmware
  xorg plasma plasma-workspace greetd greetd-tuigreet kwallet kwallet-pam libsecret
  kdialog
  ufw nano btop flatpak kitty dolphin fastfetch firefox sof-firmware git partitionmanager 7zip
  python python-markdown python-pip python-pipx
  avahi nss-mdns
  noto-fonts noto-fonts-cjk noto-fonts-emoji ttf-dejavu ttf-jetbrains-mono
  arch-audit informant audit
)

AUR_PACKAGES=( aide )

SERVICES_ENABLE=( NetworkManager.service greetd.service ufw.service )
SERVICES_MASK=( sleep.target suspend.target hibernate.target hybrid-sleep.target )

FIREWALL_RULES=()

FIRST_BOOT_DIALOG_TITLE="Welcome to Khione Node"

# Lets the user set the boot-time dashboard URL from KRunner instead of
# manually pinning a Firefox tab -- see configure_dashboard_launcher().
SETUP_DASHBOARD_LAUNCHER="true"

# See payload/editions/desktop/mode.sh for why fail2ban/CrowdSec/apparmor
# are deliberately left out here.
SETUP_SECURITY_HARDENING="true"
FIM_SCOPE="system-only"

ICON_THEME_REL="YAMIS.tar.gz"
