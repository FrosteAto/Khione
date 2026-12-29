#!/bin/bash
set -euo pipefail

MODE_NAME="ulw"

OFFICIAL_PACKAGES=(
  xorg xfce4 greetd greetd-tuigreet gnome-keyring libsecret
  python-gobject libadwaita   # Khione Welcome and Khione Hub
  ufw nano btop flatpak kitty thunar thunar-archive-plugin file-roller gvfs-smb smbclient fastfetch firefox sof-firmware git gparted 7zip geany
  python python-pip python-pipx
  avahi nss-mdns
  noto-fonts noto-fonts-cjk noto-fonts-emoji ttf-dejavu ttf-jetbrains-mono ttf-jetbrains-mono-nerd
  xfce4-docklike-plugin xfce4-weather-plugin xfce4-genmon-plugin xfce4-pulseaudio-plugin
  playerctl pipewire-pulse wireplumber network-manager-applet adw-gtk-theme picom
  xfce4-screenshooter xfce4-taskmanager
  ristretto           # opens pictures
  arch-audit informant audit libnotify
  pacman-contrib      # khione-tidy-packages removes old downloads with it
  linux-lts           # a second kernel to start with if a new one doesn't work
  power-profiles-daemon  # battery or performance, in Xfce's power manager
  blueman             # Bluetooth
  cups system-config-printer
)

AUR_PACKAGES=()

FLATPAK_PACKAGES=()

SERVICES_ENABLE=(
  NetworkManager.service greetd.service ufw.service
  avahi-daemon.service   # finds the Server by name, and printers
  cups.socket            # printing starts when something prints
  bluetooth.service
  power-profiles-daemon.service
)
SERVICES_MASK=()

FIREWALL_RULES=()

DESKTOP_ENVIRONMENT="xfce"
GREETD_SESSION_CMD="/usr/bin/startxfce4"

ROOTFS_OVERLAY_REL="editions/ulw/rootfs"
ICON_THEME_REL="YAMIS.tar.gz"

CURSOR_THEME_REL="editions/ulw/cursor/Rei-Moss-Regular.tar.gz"
CURSOR_THEME_NAME="Rei-Moss-Regular"
CURSOR_THEME_SIZE="32"

KITTY_TRANSLUCENCY_FIX_REL="editions/ulw/kitty-translucency-fix"

# See payload/editions/desktop/mode.sh for why fail2ban/CrowdSec/apparmor/AIDE
# are deliberately left out here.
SETUP_SECURITY_HARDENING="true"
