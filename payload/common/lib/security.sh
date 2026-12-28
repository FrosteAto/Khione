#!/bin/bash
set -euo pipefail

# Added after two cryptocurrency miners got onto a Khione Server through Plex
# in November 2026, and ran for three weeks before anybody noticed. Each
# function closes something that let them in, or would have shown them.
# They only set up what mode.sh's package lists have already installed.

# ---------------------------------------------------------------------
# SSH hardening
# ---------------------------------------------------------------------
configure_ssh_hardening() {
  local user="$1"
  if ! command -v sshd &>/dev/null; then
    echo "sshd not installed, skipping SSH hardening."
    return 0
  fi

  echo "Hardening SSH..."
  local authorized_keys="/home/$user/.ssh/authorized_keys"
  local disable_passwords="no"
  local config=/etc/ssh/sshd_config.d/99-khione-hardening.conf
  local before
  before="$(sudo cat "$config" 2>/dev/null || true)"
  if updating; then
    # As it was. Somebody may have added a key since, and still sign in with a password elsewhere.
    if grep -q "^PasswordAuthentication no" <<<"$before"; then disable_passwords="yes"; fi
  elif [[ -s "$authorized_keys" ]]; then
    disable_passwords="yes"
  else
    echo "WARNING: $authorized_keys is empty -- leaving password auth"
    echo "enabled so you don't lock yourself out. Add a public key, then"
    echo "set PasswordAuthentication no by hand in"
    echo "/etc/ssh/sshd_config.d/99-khione-hardening.conf and reload sshd."
  fi

  {
    echo "# Managed by this repo's installer -- see payload/common/lib/security.sh"
    echo "PermitRootLogin no"
    echo "MaxAuthTries 3"
    echo "X11Forwarding no"
    if [[ "$disable_passwords" == "yes" ]]; then
      echo "PasswordAuthentication no"
      echo "KbdInteractiveAuthentication no"
    fi
  } | sudo tee "$config" >/dev/null

  # sshd -t needs host keys, and a fresh install has none until sshd first starts.
  sudo ssh-keygen -A >/dev/null
  if sudo sshd -t; then
    sudo systemctl reload sshd 2>/dev/null || systemctl_live restart sshd
  else
    # The mistake may be in somebody's own settings, so the ones from before stay: without
    # them anybody could try passwords again.
    echo "WARNING: SSH won't take its settings, so Khione's for it are as they were. To see why: sudo sshd -t"
    if [[ -n "$before" ]]; then
      echo "$before" | sudo tee "$config" >/dev/null
    else
      sudo rm -f "$config"
    fi
  fi
}

# ---------------------------------------------------------------------
# Local account lockout (pam_faillock) -- CIS-standard, covers console/
# physical logins, which key-only SSH doesn't touch at all.
# ---------------------------------------------------------------------
configure_pam_faillock() {
  echo "Configuring local account lockout (pam_faillock)..."
  if ! grep -q "^deny" /etc/security/faillock.conf 2>/dev/null; then
    sudo tee -a /etc/security/faillock.conf >/dev/null <<'EOF'

# khione: signing in at the computer itself, which fail2ban doesn't see
deny = 5
unlock_time = 900
even_deny_root
EOF
  fi
  # Arch's own sign-in setup asks faillock. Somebody's changed one may not.
  if ! grep -rq "pam_faillock.so" /etc/pam.d/system-auth 2>/dev/null; then
    echo "WARNING: pam_faillock.so not found in /etc/pam.d/system-auth --"
    echo "faillock.conf's settings won't take effect. This usually means"
    echo "pambase needs updating (pacman -S pambase) or was customized;"
    echo "not editing PAM stacks directly here, that's too risky to automate."
  fi
}

# ---------------------------------------------------------------------
# Kernel hardening via sysctl. Deliberately does NOT touch unprivileged
# user namespaces -- Docker, Flatpak/bubblewrap, and every browser's own
# sandbox depend on them being available, and systemd's own PrivateUsers=
# sandboxing (already used elsewhere in this repo's hardening) needs them
# too. A kernel-wide disable would undercut hardening decided elsewhere
# on the same host, not just trade one risk for another.
# ---------------------------------------------------------------------
configure_sysctl_hardening() {
  echo "Applying kernel hardening sysctls..."
  sudo tee /etc/sysctl.d/99-khione-hardening.conf >/dev/null <<'EOF'
# khione: see payload/common/lib/security.sh for why each of these.
kernel.kptr_restrict = 2
kernel.dmesg_restrict = 1
kernel.yama.ptrace_scope = 1
net.ipv4.conf.all.rp_filter = 1
net.ipv4.conf.default.rp_filter = 1
kernel.unprivileged_bpf_disabled = 1
fs.protected_hardlinks = 1
fs.protected_symlinks = 1
fs.protected_fifos = 2
fs.protected_regular = 2
EOF
  sudo sysctl --system >/dev/null
}

# ---------------------------------------------------------------------
# fail2ban
# ---------------------------------------------------------------------
configure_fail2ban() {
  local -n jails="$1"
  if ! command -v fail2ban-client &>/dev/null; then
    echo "fail2ban not installed, skipping."
    return 0
  fi
  echo "Configuring fail2ban jails: ${jails[*]}..."

  # fail2ban knows sshd, but has nothing for Cockpit. These are the lines the
  # journal gets for a wrong password there, and for a user there isn't.
  for j in "${jails[@]}"; do
    if [[ "$j" == "cockpit" ]]; then
      sudo tee /etc/fail2ban/filter.d/cockpit.conf >/dev/null <<'EOF'
[Definition]
failregex = ^.*cockpit-session\[\d+\]: pam_unix\(cockpit:auth\): authentication failure;.*rhost=<HOST>
ignoreregex =
EOF
    fi
  done

  {
    for j in "${jails[@]}"; do
      if [[ "$j" == "cockpit" ]]; then
        printf '[cockpit]\nenabled = true\nbackend = systemd\njournalmatch = _COMM=cockpit-session\nmaxretry = 4\nfindtime = 10m\nbantime = 1h\nbantime.increment = true\n\n'
      else
        printf '[%s]\nenabled = true\nmaxretry = 4\nfindtime = 10m\nbantime = 1h\nbantime.increment = true\n\n' "$j"
      fi
    done
  } | sudo tee /etc/fail2ban/jail.d/99-khione.conf >/dev/null
  switch_on fail2ban.service
  systemctl_live restart fail2ban.service
}

# ---------------------------------------------------------------------
# CrowdSec, and the part of it that has the firewall act on what it decides.
# Not in a container, as that couldn't get at the firewall. It has nothing for
# Samba or Cockpit, which is why there's fail2ban as well.
# ---------------------------------------------------------------------
configure_crowdsec() {
  if ! command -v cscli &>/dev/null; then
    echo "crowdsec not installed, skipping."
    return 0
  fi
  echo "Configuring CrowdSec..."
  # It signs in to its blocklist as it starts, and stops for a minute if there's no
  # network yet. The first boot's DNS change also drops the network for a moment.
  sudo install -Dm644 /dev/stdin /etc/systemd/system/crowdsec.service.d/khione-network.conf <<'EOF'
[Unit]
Wants=network-online.target
After=network-online.target khione-post-boot-tasks.service
EOF
  switch_on crowdsec.service
  # The rest is in its own files and accounts, and may have been changed there since. If a new
  # version needs any of it done again, that's a one-off step.
  updating && return 0

  local collection
  for collection in crowdsecurity/sshd crowdsecurity/linux crowdsecurity/linux-lpe; do
    sudo cscli collections install "$collection" ||
      echo "WARNING: CrowdSec doesn't have its $collection rules, so it won't notice those attacks. Get them with: sudo cscli collections install $collection"
  done
  sudo systemctl reload crowdsec.service 2>/dev/null || true

  # The firewall bouncer's own package install script normally registers
  # itself with LAPI and writes its API key automatically; this is a
  # fallback for the case where LAPI wasn't up yet when it installed.
  if command -v cs-firewall-bouncer &>/dev/null; then
    local bouncer_cfg=/etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml
    if [[ -f "$bouncer_cfg" ]] && grep -q "^api_key: *$" "$bouncer_cfg" 2>/dev/null; then
      local key
      key="$(sudo cscli bouncers add khione-firewall-bouncer -o raw)"
      # Piped through sed's stdin (-f /dev/stdin) rather than passed as a
      # sed argument, so the key never appears in `ps` output.
      printf 's/^api_key: *$/api_key: %s/\n' "$key" | sudo sed -i -f /dev/stdin "$bouncer_cfg"
    fi
    switch_on crowdsec-firewall-bouncer.service
    systemctl_live restart crowdsec-firewall-bouncer.service
  fi

  # The shared blocklist. Signing up for it also starts sending CrowdSec what
  # this server sees, so both of its settings for that are turned off below.
  if [[ ! -s /etc/crowdsec/online_api_credentials.yaml ]]; then
    # Its site being down is no reason to stop. CrowdSec starts without a login, but not without the file.
    sudo cscli capi register || {
      sudo touch /etc/crowdsec/online_api_credentials.yaml
      echo "WARNING: couldn't sign up for CrowdSec's shared blocklist. Try again with: sudo cscli capi register && sudo systemctl restart crowdsec"
    }
  fi
  if ! sudo grep -q "^ *sharing: false" /etc/crowdsec/config.yaml 2>/dev/null; then
    sudo sed -i "/credentials_path: \/etc\/crowdsec\/online_api_credentials.yaml/a\\      sharing: false" /etc/crowdsec/config.yaml
  fi
  sudo cscli console disable custom tainted 2>/dev/null || true
  systemctl_live restart crowdsec.service

  echo "CrowdSec configured, community blocklist consumed, nothing shared"
  echo "(verify any time: sudo cscli capi status). To also use the hosted"
  echo "dashboard (optional, needs a one-time web-UI click AND re-enables"
  echo "some sharing by default): sudo cscli console enroll <id>"
}

# ---------------------------------------------------------------------
# AIDE: a daily list of the system files that have changed. scope="full" is the
# Server. "system-only", for the others, leaves out home folders, Steam and
# Flatpak, whose daily changes would bury the ones that matter. The folders in
# the second argument's list are always watched.
# ---------------------------------------------------------------------
configure_file_integrity_monitoring() {
  local scope="$1"
  local -n extra_watch="$2"
  if ! command -v aide &>/dev/null; then
    echo "aide not installed, skipping."
    return 0
  fi
  echo "Setting up AIDE file-integrity monitoring (scope=$scope)..."

  if ! sudo grep -q "^# khione: additions" /etc/aide.conf 2>/dev/null; then
    {
      echo
      echo "# khione: additions"
      echo "!/var/log"
      echo "!/proc"
      echo "!/sys"
      echo "!/run"
      echo "!/tmp"
      # etckeeper's own store, which grows with every change it notes. The files the changes
      # are in are watched themselves, and so are the scripts it runs (/etc/.git/hooks).
      echo "!/etc/.git/objects"
      echo "!/etc/.git/logs"
      if [[ "$scope" == "system-only" ]]; then
        echo "!/home"
        echo "!/var/lib/flatpak"
        echo "!/var/cache/pacman"
      fi
      local p
      for p in "${extra_watch[@]}"; do
        # A space in a path has to be escaped.
        echo "${p// /\\ } NORMAL"
      done
    } | sudo tee -a /etc/aide.conf >/dev/null
  fi

  # /boot is FAT, which makes up new inode numbers every time it's mounted, so with those
  # in the comparison every file on it counts as changed after every start.
  sudo sed -i 's|^/boot\s\+NORMAL$|/boot DATAONLY|' /etc/aide.conf

  # The package brings the daily check itself: `journalctl -u aidecheck`.
  switch_on aidecheck.timer
}

# The first picture of the system's files, which the daily check compares with. It's the last
# step of an install: whatever is installed after it counts as a change.
take_file_integrity_baseline() {
  if ! command -v aide &>/dev/null; then
    return 0
  fi
  echo "Building the initial AIDE database (can take a few minutes)..."
  sudo aide --init
  sudo mv -f /var/lib/aide/aide.db.new.gz /var/lib/aide/aide.db.gz
}

# ---------------------------------------------------------------------
# auditd: notes any program started out of a folder that anybody can write in,
# which is where the miners were, and every change to the folders in the list.
# The last rule, "-e 2", locks them: until the next restart not even root can
# change them.
# ---------------------------------------------------------------------
configure_auditd() {
  local -n extra_watch="$1"
  local folder
  if ! command -v auditctl &>/dev/null; then
    echo "audit not installed, skipping."
    return 0
  fi
  echo "Configuring auditd rules..."
  {
    echo "# khione: programs started from where anybody can put one"
    for folder in /tmp /var/tmp /dev/shm; do
      echo "-w $folder -p x -k khione_exec_from_tmp"
    done
    for folder in "${extra_watch[@]}"; do
      echo "-w $folder -p wa -k khione_watch_extra"
    done
  } | sudo tee /etc/audit/rules.d/99-khione.rules >/dev/null
  echo "-e 2" | sudo tee /etc/audit/rules.d/999-khione-finalize.rules >/dev/null
  switch_on auditd.service

  if in_chroot; then
    return 0   # the kernel here is the installer's
  fi
  if grep -q "^enabled 2" < <(sudo auditctl -s 2>/dev/null); then
    echo "The audit rules are locked until the next restart, and change then."
    return 0
  fi
  # auditctl stops at a rule that's there already, and takes a moment to forget them.
  sudo auditctl -D &>/dev/null || true
  sleep 1
  sudo augenrules --load >/dev/null || true
  if ! grep -q "^enabled 2" < <(sudo auditctl -s 2>/dev/null); then
    echo "WARNING: the audit rules didn't load. See: sudo augenrules --load"
  fi
}

# ---------------------------------------------------------------------
# Updates from Arch, daily, unless there's Arch news nobody has read: informant
# stops the update until somebody has. Nothing from the AUR goes in by itself,
# since nobody has checked it: see configure_aur_updates.
# ---------------------------------------------------------------------
configure_auto_updates() {
  echo "Setting up the daily news-gated auto-update timer..."
  if command -v informant &>/dev/null; then
    # informant counts every recent item as unread the first time it runs,
    # and more than one unread item stops an update. This system was just
    # installed from the newest packages, so none of that news is for it.
    updating || sudo informant read --all >/dev/null ||
      echo "WARNING: couldn't mark old Arch news as read, so updates wait until you run: sudo informant read"
  fi

  sudo tee /etc/systemd/system/khione-auto-update.service >/dev/null <<'EOF'
[Unit]
Description=Automatic pacman -Syu (official repos only, news-gated)
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
# Not while Khione itself is being updated, which starts with the same.
ExecCondition=/usr/bin/flock -n /run/khione-update.lock true
# informant's own check stops pacman, but takes a single piece of news for read
# as it does, so the next night's update would go ahead.
ExecCondition=/bin/bash -c 'if informant list --unread | grep -q "[0-9]: "; then echo "Arch has news nobody has read, so nothing was updated. To read it: sudo informant read"; exit 1; fi'
ExecStart=/usr/bin/pacman -Syu --noconfirm
EOF
  sudo tee /etc/systemd/system/khione-auto-update.timer >/dev/null <<'EOF'
[Unit]
Description=Daily automatic official-repo update

[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
EOF

  # Known holes in what's installed, whether or not there's an update for them yet.
  if command -v arch-audit &>/dev/null; then
    sudo install -Dm755 /dev/stdin /usr/local/bin/khione-arch-audit-check <<'EOF'
#!/bin/bash
set -euo pipefail
out="$(arch-audit --upgradable 2>/dev/null || true)"
if [[ -n "$out" ]]; then
  echo "$out" | systemd-cat -t khione-arch-audit -p warning
fi
EOF
    sudo tee /etc/systemd/system/khione-arch-audit-check.service >/dev/null <<'EOF'
[Unit]
Description=Check installed packages against the Arch Security Tracker

[Service]
Type=oneshot
ExecStart=/usr/local/bin/khione-arch-audit-check
EOF
    sudo tee /etc/systemd/system/khione-arch-audit-check.timer >/dev/null <<'EOF'
[Unit]
Description=Daily arch-audit CVE check

[Timer]
OnCalendar=daily
RandomizedDelaySec=30m
Persistent=true

[Install]
WantedBy=timers.target
EOF
    switch_on khione-arch-audit-check.timer
  fi

  systemctl_live daemon-reload
  switch_on khione-auto-update.timer
}

# ---------------------------------------------------------------------
# The AUR packages that matter most to keep current, as they face the network.
# khione-aur-check looks daily whether there are newer ones, and says so.
# khione-action-update-aur, the Security page's button, puts them in. Both read
# this: who builds, as makepkg won't run as root, and which ones to watch.
# ---------------------------------------------------------------------
configure_aur_updates() {
  local user="$1"
  shift
  if (( $# == 0 )); then
    echo "No AUR packages to watch for this mode, skipping."
    return 0
  fi
  echo "Noting which AUR packages to watch..."
  sudo install -d -m755 /etc/khione
  sudo tee /etc/khione/aur.conf >/dev/null <<EOF
# Read by khione-aur-check and khione-action-update-aur.
AUR_USER=$user
AUR_UPDATE_CHECKS=( $* )
EOF
}

# ---------------------------------------------------------------------
# Jellyfin systemd sandboxing, applied as a drop-in so package upgrades
# never reset it.
# - ReadWritePaths lists all four of Jellyfin's dirs. /etc/jellyfin is its
#   config dir (JELLYFIN_CONFIG_DIR in /etc/jellyfin/jellyfin.env) and it
#   writes there -- ProtectSystem=strict without it stops it starting.
# - DevicePolicy=closed + DeviceAllow instead of PrivateDevices=true:
#   PrivateDevices hides /dev/dri, which kills hardware transcoding (free
#   in Jellyfin). The render/video groups grant the device access itself.
# - ProtectHome=true: media must not live under /home. If yours does,
#   change it to ProtectHome=read-only.
# - Never MemoryDenyWriteExecute: Jellyfin is .NET, which JIT-compiles.
# - BindReadOnlyPaths gives Jellyfin the system's HarfBuzz in place of its
#   own old copy. When the font cache is out of date (after a fonts update,
#   say), FreeType loads the system's one into Jellyfin too, the two get
#   mixed, and Jellyfin crashes while drawing a library's picture.
# If Jellyfin won't start with this, take out one line at a time until it does.
# ---------------------------------------------------------------------
harden_jellyfin_service() {
  if ! systemctl list-unit-files jellyfin.service &>/dev/null; then
    echo "jellyfin.service not installed, skipping its sandboxing."
    return 0
  fi
  echo "Sandboxing jellyfin.service..."
  sudo install -d -m755 /etc/systemd/system/jellyfin.service.d
  sudo tee /etc/systemd/system/jellyfin.service.d/99-khione-hardening.conf >/dev/null <<'EOF'
[Service]
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
ProtectClock=true
ProtectHostname=true
LockPersonality=true
RestrictSUIDSGID=true
RestrictRealtime=true
RestrictNamespaces=true
DevicePolicy=closed
DeviceAllow=char-drm rw
SupplementaryGroups=render video
ReadWritePaths=/var/lib/jellyfin /var/cache/jellyfin /var/log/jellyfin /etc/jellyfin
BindReadOnlyPaths=-/usr/lib/libharfbuzz.so.0:/usr/lib/jellyfin/libHarfBuzzSharp.so
EOF
  systemctl_live daemon-reload
  systemctl_live restart jellyfin.service
  echo "Sandboxed. Check a real transcode once, and:"
  echo "  systemd-analyze security jellyfin"
}

# ---------------------------------------------------------------------
# Docker: containers can't gain rights or reach each other unless they share a
# network, and their logs stay small. Not rootless, nor with users of its own:
# Home Assistant's Zigbee stick is passed through to its container, and that
# would need trying with a real one.
# ---------------------------------------------------------------------
configure_docker_daemon_hardening() {
  if ! command -v docker &>/dev/null; then
    echo "docker not installed, skipping daemon hardening."
    return 0
  fi
  echo "Hardening the Docker daemon (no-new-privileges, ICC off, log limits)..."
  sudo install -d -m755 /etc/docker
  local conf=/etc/docker/daemon.json existing="" settings
  [[ -f "$conf" ]] && existing="$(cat "$conf")"
  if ! settings="$(python3 -c '
import json, sys
d = json.loads(sys.stdin.read().strip() or "{}")
d.setdefault("no-new-privileges", True)
d.setdefault("icc", False)
d.setdefault("log-driver", "json-file")
d.setdefault("log-opts", {})
d["log-opts"].setdefault("max-size", "10m")
d["log-opts"].setdefault("max-file", "3")
print(json.dumps(d, indent=2))
' <<<"$existing" 2>/dev/null)"; then
    echo "WARNING: There's a mistake in $conf, so it was left as it is. Docker may not start until it's put right."
    return 0
  fi
  echo "$settings" | sudo tee "$conf" >/dev/null
  systemctl_live restart docker.service
}

# ---------------------------------------------------------------------
# Left out on purpose:
#
# AppArmor. Its kernel parameters (apparmor=1 security=apparmor) kept the
# first Khione Server off the network at every start, on plain GRUB with
# linux-lts and no Secure Boot, until they were taken out at the console.
# Why was never found, and a server nobody can reach is worse than one
# without it. Anyone trying again: in a virtual machine first.
#
# A GRUB password. It locks the whole menu, so every normal start asks for
# it too, unless grub's own /etc/grub.d/10_linux is patched again after
# each of its updates. Without disk encryption, whoever is at the computer
# gets in with a USB stick anyway.
# ---------------------------------------------------------------------

# ---------------------------------------------------------------------
# What can't be done inside the installer, as it needs NetworkManager running.
# khione-post-boot-tasks.service does it at every start: it's quick if there's
# nothing to do, and a laptop may start on another network.
#
# For now that's having names looked up by Quad9 (9.9.9.9), a non-profit that
# doesn't answer for addresses known to be malicious. It would have stopped the
# miners, which looked theirs up. It's set on the network connection, since
# NetworkManager writes /etc/resolv.conf itself, and only if it isn't set yet,
# as that drops the network for a moment.
# ---------------------------------------------------------------------
configure_post_boot_tasks() {
  echo "Setting up khione's post-boot tasks (DNS threat blocking)..."
  sudo install -Dm755 /dev/stdin /usr/local/bin/khione-post-boot-tasks <<'EOF'
#!/bin/bash
set -uo pipefail

task_dns_threat_blocking() {
  command -v nmcli &>/dev/null || return 0
  local conn
  conn="$(nmcli -t -f UUID,TYPE con show --active | awk -F: '$2=="802-3-ethernet" || $2=="802-11-wireless" {print $1; exit}')"
  if [[ -z "$conn" ]]; then
    echo "khione-post-boot-tasks: no active wired/wireless connection found, skipping DNS threat blocking."
    return 0
  fi
  if [[ "$(nmcli -g ipv4.dns con show "$conn")" == "9.9.9.9,149.112.112.112" ]]; then
    echo "khione-post-boot-tasks: '$conn' already uses Quad9's filtered DNS."
    return 0
  fi
  echo "khione-post-boot-tasks: pointing '$conn' at Quad9's filtered DNS (9.9.9.9)..."
  nmcli con mod "$conn" ipv4.dns "9.9.9.9 149.112.112.112" ipv4.ignore-auto-dns yes
  nmcli con mod "$conn" ipv6.dns "2620:fe::fe 2620:fe::9" ipv6.ignore-auto-dns yes
  nmcli con up "$conn" >/dev/null
}

task_dns_threat_blocking
EOF
  sudo tee /etc/systemd/system/khione-post-boot-tasks.service >/dev/null <<'EOF'
[Unit]
Description=Run khione's post-boot tasks (DNS threat blocking, ...)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/khione-post-boot-tasks

[Install]
WantedBy=multi-user.target
EOF
  systemctl_live daemon-reload
  switch_on khione-post-boot-tasks.service
}
