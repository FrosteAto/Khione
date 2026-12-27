#!/bin/bash
set -euo pipefail

MODE_NAME="server"

OFFICIAL_PACKAGES=(
  linux-lts linux-lts-headers linux-firmware
  xorg plasma plasma-workspace greetd greetd-tuigreet kwallet kwallet-pam libsecret
  ufw nano btop flatpak kitty dolphin ark fastfetch firefox sof-firmware git partitionmanager 7zip wget unzip
  ffmpeg              # with 7zip: khione-failed-imports opens music downloads Lidarr can't
  python python-pip python-pipx
  openssh
  avahi nss-mdns
  darkhttpd  # serves the start page (khione-home.service)
  pyside6             # Khione's own windows
  noto-fonts noto-fonts-cjk noto-fonts-emoji ttf-dejavu ttf-jetbrains-mono
  samba cockpit smartmontools
  pacman-contrib      # checkupdates for the dashboard, and khione-tidy-packages
  arch-audit          # feeds khione-system's security_updates/security_detail attributes AND the daily CVE-check timer
  docker              # runs the Home Assistant container
  docker-compose      # the `docker compose` plugin -- Immich's multi-container stack
  fail2ban audit informant
  sqlite              # sqlite3 CLI -- khione-security reads fail2ban's own ban-history db with it
  restic              # off-site backup engine -> rsync.net
  etckeeper           # git history for /etc, backed up alongside everything else
  wireguard-tools     # VPN for reaching the LAN-only services from elsewhere
  qrencode            # khione-vpn-add-device shows phone configs as a QR code
  jellyfin-server     # media server; official repo, so the daily news-gated update covers it
  jellyfin-web        # its web UI on :8096 (pulls jellyfin-ffmpeg in as a dependency)
)

AUR_PACKAGES=(
  wsdd                # makes the server visible in Windows Explorer's Network browser
  cockpit-file-sharing  # Samba share management GUI inside Cockpit
  cockpit-storaged      # disk/partition/RAID management GUI inside Cockpit
  aide crowdsec crowdsec-firewall-bouncer-nftables
)

SERVICES_ENABLE=(
  NetworkManager.service
  greetd.service
  jellyfin.service
  avahi-daemon.service
  ufw.service
  smb.service
  nmb.service
  cockpit.socket
  smartd.service
  wsdd.service
  sshd.service
  ha-rss.timer ha-rss.service
  khione-system.timer khione-system.service
  khione-disks.timer khione-disks.service
  khione-temps.timer khione-temps.service
  khione-security.timer khione-security.service
  khione-netwatch.timer khione-netwatch.service
  khione-patching.timer khione-patching.service
  khione-netnoise.timer khione-netnoise.service
  khione-downloads.timer khione-downloads.service
  khione-arr-sites.timer   # gives the download apps the sites Prowlarr can't hand them
  khione-lidarr-search.service   # Lidarr's searches go through it
  khione-qbittorrent-tidy.timer   # unfinished downloads on the system drive: room, names, moving on
  khione-youtube-import.timer   # albums YouTube had only part of, if you switched it on
  khione-failed-imports.timer   # music Lidarr downloaded but turned away
  khione-stalled-downloads.timer   # downloads that have stopped getting anywhere
  khione-home.service   # the start page, on port 80
  khione-home-status.timer khione-home-status.service
  khione-action-update-official.path
  khione-action-update-aur.path
  khione-action-aide-accept.path
  khione-action-shutdown.path
  docker.service
  home-assistant.service
  immich.service
  khione-immich-theme.service   # gives Immich Khione's colours, once
  khione-containers-update.timer   # nightly image updates for Immich and the download apps
  khione-backup.timer   # timer only -- khione-backup.service is run by the timer, not enabled itself
  wg-quick@wg0.service
  khione-ddns.timer
)

SERVICES_MASK=( sleep.target suspend.target hibernate.target hybrid-sleep.target samba.service )

# SSH is rate-limited (not just allowed) by configure_firewall; discovery
# protocols (SSDP/mDNS) are link-local broadcast and not meaningfully
# scopeable by source subnet, so they stay here too.
# 51820 is WireGuard, which never answers a packet that isn't signed by a
# known device's key.
FIREWALL_RULES=( 22/tcp 1900/udp 5353/udp 51820/udp )

# Scoped to the LAN subnet (and VPN_SUBNET below) instead of the whole
# internet -- Plex was reachable from anywhere when this project's Nov 2026
# incident happened, and none of these services has a reason to be
# internet-facing. From outside the house, reach them through WireGuard.
FIREWALL_RULES_LAN=(
  80/tcp          # Khione start page
  8096/tcp        # Jellyfin web UI + API
  7359/udp        # Jellyfin client auto-discovery
  9090/tcp        # Cockpit web UI
  137/udp 138/udp # Samba NetBIOS
  139/tcp 445/tcp # Samba SMB
  8123/tcp        # Home Assistant web UI
  2283/tcp        # Immich web UI -- Immich's own docs say never expose this directly
)

# Docker publishes container ports past ufw (see configure_docker_port_lockdown
# in common.sh), so these are kept to the LAN and VPN in DOCKER-USER instead:
# Immich, then the download apps (qBittorrent, Prowlarr, Sonarr, Radarr,
# Lidarr, Bazarr, Seerr).
DOCKER_LAN_PORTS=( 2283 8090 9696 8989 7878 8686 6767 5055 )

# VPN devices get the same access as the LAN (FIREWALL_RULES_LAN above), and
# the server is always .1. See configure_vpn() in common.sh.
VPN_SUBNET="10.73.0.0/24"
VPN_DIR_REL="editions/server/vpn"

SETUP_SECURITY_HARDENING="true"
# "cockpit" has no fail2ban filter shipped for it anywhere -- the one
# configure_fail2ban writes for it was built and verified against this
# server's own real journal (triggered real failed logins, checked the
# actual PAM log lines, validated the regex with fail2ban-regex), not
# guessed.
FAIL2BAN_JAILS=( sshd cockpit )
# Jellyfin's plugin folder is where third-party code lands on this box --
# the role Plex's Codecs/Plug-in Support folders played in the Plex2Shell
# incident. Watched by both AIDE (daily diff) and auditd (write/attribute-
# change alerts). configure_jellyfin creates it before first boot.
FIM_EXTRA_WATCH=( "/var/lib/jellyfin/plugins" )
AUDITD_EXTRA_WATCH=( "/var/lib/jellyfin/plugins" )
# Jellyfin is official-repo, so the auto-update timer covers it. CrowdSec
# is the internet-facing AUR software left here. A non-empty list is also
# what makes install.sh write the dashboard's "Apply AUR updates" script.
AUR_UPDATE_CHECKS=( crowdsec crowdsec-firewall-bouncer-nftables )

HOME_ASSISTANT_UNIT_REL="editions/server/home-assistant.service"
HA_DASHBOARD_DIR_REL="editions/server/ha-dashboard"
HA_COLLECTORS_DIR_REL="editions/server/ha-dashboard/collectors"
HA_PANELS_DIR_REL="editions/server/ha-dashboard/panels"
IMMICH_DIR_REL="editions/server/immich"
# Sonarr, Radarr, Lidarr, Prowlarr, qBittorrent, Bazarr and Seerr behind
# Gluetun (the ProtonVPN kill switch). See configure_arr() in common.sh.
ARR_DIR_REL="editions/server/arr"
JELLYFIN_THEME_DIR_REL="editions/server/jellyfin-theme"
COCKPIT_THEME_DIR_REL="editions/server/cockpit"
# The start page on port 80. Also uses the Jellyfin theme's fonts.
LANDING_PAGE_DIR_REL="editions/server/home"
JELLYFIN_PLUGINS_TOOL_REL="editions/server/jellyfin-plugins/khione-jellyfin-plugins"
# What the setup tools share: their questions, and the window that shows them.
SETUP_TOOLS_DIR_REL="editions/server/lib"

# Off-site backup (restic -> rsync.net). Off-site-only this pass -- no
# local second copy. See configure_backup_restic() in common.sh.
SETUP_OFFSITE_BACKUP="true"
BACKUP_DIR_REL="editions/server/backup"

ICON_THEME_REL="YAMIS.tar.gz"
