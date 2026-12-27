#!/bin/bash
set -euo pipefail

# Security hardening pass added 2026-11-16 after a Plex Media Server RCE
# chain ("Plex2Shell", CVE-2026-96652/96654/96655/96656, plus a related
# token-leaking path traversal CVE-2026-96651) let two independent,
# self-healing cryptomining campaigns run undetected for ~3 weeks on the
# server edition. Every function here maps to a specific gap that incident
# exposed, researched against current (2026) practice rather than guessed.
# Package installation stays in mode.sh's OFFICIAL_PACKAGES/AUR_PACKAGES --
# these functions only configure/enable, assuming install_official_packages/
# install_aur_packages already ran (matching install.sh's existing phase
# order: install everything, then configure_*).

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
  if [[ -s "$authorized_keys" ]]; then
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
  } | sudo tee /etc/ssh/sshd_config.d/99-khione-hardening.conf >/dev/null

  # sshd -t needs host keys, and a fresh install has none until sshd first starts.
  sudo ssh-keygen -A >/dev/null
  if sudo sshd -t; then
    sudo systemctl reload sshd 2>/dev/null || systemctl_live restart sshd
  else
    echo "WARNING: sshd -t rejected the new config -- reverting, nothing changed."
    sudo rm -f /etc/ssh/sshd_config.d/99-khione-hardening.conf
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

# khione: lock out local/console logins after repeated failures -- SSH is
# already key-only + fail2ban/CrowdSec, but physical/console auth had no
# equivalent brute-force throttle at all before this.
deny = 5
unlock_time = 900
even_deny_root
EOF
  fi
  # Arch's system-auth/password-auth setup varies by whether pambase is in
  # use; faillock.conf alone is inert unless pam_faillock is actually
  # wired into the auth stack. pambase (Arch's default) includes it via
  # /etc/pam.d/system-auth as of pambase 20230328 -- confirm it's present
  # rather than silently configuring a file nothing reads.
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

  # "cockpit" isn't a jail fail2ban ships a definition for at all (no
  # filter, no default backend/journalmatch) -- unlike sshd, which
  # inherits sensible defaults from fail2ban's own jail.conf. This
  # filter was built and verified against this server's real journal
  # (not guessed): cockpit auth goes through PAM, and both failure
  # shapes actually seen live are covered -- unknown user, and wrong
  # password for a real user (which adds a trailing " user=<name>").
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
  sudo systemctl enable fail2ban.service
  systemctl_live restart fail2ban.service
}

# ---------------------------------------------------------------------
# CrowdSec + the nftables firewall bouncer. Runs natively (not Docker) --
# the firewall bouncer needs direct iptables/nftables access, which a
# container doesn't have cleanly. Coexists with fail2ban rather than
# replacing it: CrowdSec has no Samba/Cockpit collection at all, so
# fail2ban stays the only thing covering those. `cscli capi register`
# only connects to CrowdSec's Central API to pull the free community
# blocklist -- confirmed (CrowdSec's own docs) this is separate from
# `cscli console enroll`, the hosted-dashboard step that defaults to
# *sharing* your own alerts, which is why only that one stays manual.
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
  sudo systemctl enable crowdsec.service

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
    sudo systemctl enable crowdsec-firewall-bouncer.service
    systemctl_live restart crowdsec-firewall-bouncer.service
  fi

  # Community blocklist. shortcut: `cscli capi register` alone enables
  # signal SHARING by default too (confirmed live -- `cscli capi status`
  # showed "Sharing signals is enabled" right after registering, with
  # no console enroll involved at all; this contradicts what research
  # had concluded, which turned out to only be true for console.yaml's
  # per-category flags, not the top-level online_client.sharing switch).
  # Explicitly disabling both layers below is what actually gets
  # consume-only -- registering and stopping there does not.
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
# AIDE file-integrity monitoring. scope="full" (server): monitors
# everything except genuinely high-churn, non-security paths. scope=
# "system-only" (desktop/ulw): also excludes /home, Steam, and Flatpak
# trees, which would otherwise flood the daily report with legitimate
# churn and train the user to ignore it -- that's a real effectiveness
# problem, not just friction, so the exclusion earns its place here.
# extra_watch_array (optional, server only): paths to make sure are
# NOT excluded even if they'd otherwise fall under a broad exclusion --
# e.g. Jellyfin's plugins dir, the counterpart of the Plex Codecs/Plug-ins
# dirs that were the planting ground for the incident that started this.
# Pass an empty array name if none.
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
        # aide.conf uses backslash as its escape char for literal spaces
        # in a path -- confirmed live: an unescaped space in a watched
        # path (Plex's old "Plex Media Server" dir) broke the parser
        # ("unexpected character: '/'").
        echo "${p// /\\ } NORMAL"
      done
    } | sudo tee -a /etc/aide.conf >/dev/null
  fi

  # /boot is FAT, which makes up new inode numbers every time it's mounted, so with those
  # in the comparison every file on it counts as changed after every start.
  sudo sed -i 's|^/boot\s\+NORMAL$|/boot DATAONLY|' /etc/aide.conf

  # The AUR aide package ships its own aidecheck.service/.timer (daily
  # 05:00, logs to /var/log/aide.log + `journalctl -abu aidecheck`) --
  # reusing it instead of rolling a duplicate unit.
  sudo systemctl enable aidecheck.timer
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
# auditd: watch exec() from world-writable temp dirs -- exactly the
# pattern both cryptominer campaigns in the incident used. extra_watch
# (optional): additional paths to watch writes to, e.g. Jellyfin's plugins
# dir -- the incident's payload was planted in its Plex counterpart, the
# Codecs dir.
# ---------------------------------------------------------------------
configure_auditd() {
  local -n extra_watch="$1"
  if ! command -v auditctl &>/dev/null; then
    echo "audit not installed, skipping."
    return 0
  fi
  echo "Configuring auditd rules..."
  {
    echo "# khione: catch the pattern this project's Nov 2026 incident used --"
    echo "# payloads executed straight out of world-writable temp directories."
    echo "-w /tmp -p x -k khione_exec_from_tmp"
    echo "-w /var/tmp -p x -k khione_exec_from_tmp"
    echo "-w /dev/shm -p x -k khione_exec_from_tmp"
  } | sudo tee /etc/audit/rules.d/99-khione.rules >/dev/null

  sudo systemctl enable auditd.service
  # shortcut: auditd's own unit refuses manual restart by design (its
  # audit-trail philosophy discourages casual restarts), confirmed live
  # -- `systemctl restart auditd.service` errors with "may be requested
  # by dependency only". augenrules --load applies rule changes without
  # restarting the daemon, but it also errors on "Rule exists" if a rule
  # it's about to add is already live, so clear the live table first for
  # a clean, truly idempotent reload regardless of what ran before.
  sudo auditctl -D &>/dev/null || true
  sleep 1
  # shortcut: augenrules --load exits 1 ("Rule exists") on a visible but
  # inconsistent fraction of runs straight after -D -- confirmed live,
  # looks like the kernel hasn't finished processing the delete by the
  # time this fires (auditctl/augenrules are separate processes talking
  # over netlink, nothing here guarantees ordering). The sleep above
  # narrows the window; tolerating the exit code and checking real state
  # afterward closes it, since "already loaded" is the correct outcome
  # either way, not a failure to surface.
  sudo augenrules --load || true
  if ! grep -q "khione_exec_from_tmp" < <(sudo auditctl -l); then
    echo "WARNING: auditd rules did not load -- check with: sudo auditctl -l"
  fi

  # extra_watch paths go through a separate script + oneshot service,
  # not the rules.d file above: confirmed live that auditctl's rules-FILE
  # parser is plain whitespace-tokenized with no quoting support at all
  # (neither bare nor double-quoted survives it), so a path containing a
  # space -- e.g. the "Plex Media Server" directories this was first hit
  # with -- silently
  # corrupts the whole rule load. Passing the same path as a real argv
  # argument to auditctl directly (shell-quoted, not file-parsed) works
  # correctly; this script+service just makes that persist across boots.
  if ((${#extra_watch[@]})); then
    sudo install -Dm755 /dev/stdin /usr/local/bin/khione-audit-extra-watch <<'EOF'
#!/bin/bash
set -euo pipefail
EOF
    local p
    for p in "${extra_watch[@]}"; do
      # "|| true": re-running this (e.g. a reconfigure) hits "Rule
      # exists" on anything already loaded -- harmless, not a real error.
      printf 'auditctl -w %q -p wa -k khione_watch_extra || true\n' "$p" | sudo tee -a /usr/local/bin/khione-audit-extra-watch >/dev/null
    done
    sudo tee /etc/systemd/system/khione-audit-extra-watch.service >/dev/null <<'EOF'
[Unit]
Description=Apply khione's space-path auditd watches (can't go through rules.d)
After=auditd.service
Requires=auditd.service
# Must finish arming these BEFORE audit-rules.service loads the "-e 2"
# immutable finalize rule below -- once that's live, a plain `auditctl
# -w` call like this one fails with "Operation not permitted" until the
# next reboot, same as any other live rule change.
Before=audit-rules.service

[Service]
Type=oneshot
RemainAfterExit=true
ExecStart=/usr/local/bin/khione-audit-extra-watch

[Install]
WantedBy=multi-user.target
EOF
    systemctl_live daemon-reload
    sudo systemctl enable khione-audit-extra-watch.service
    sudo /usr/local/bin/khione-audit-extra-watch
  fi

  # Immutable audit config -- "-e 2" as the LAST rule loaded makes the
  # running ruleset tamper-proof until the next reboot (confirmed live:
  # once active, even `auditctl -D` as root fails with "Operation not
  # permitted"). This is the standard CIS Benchmark recommendation
  # ("ensure the audit configuration is immutable"); confirmed live that
  # audit-rules.service genuinely runs augenrules --load automatically
  # on every boot (pulled in by auditd.service's Wants=, despite showing
  # "disabled" in `systemctl list-unit-files` -- that only reflects it
  # having no WantedBy symlink of its own), so this file alone is enough
  # for it to survive reboots with no extra enablement.
  # "999-" sorts after "99-khione.rules" alphabetically, so this loads
  # last, which is what makes it the final word for that boot.
  echo "-e 2" | sudo tee /etc/audit/rules.d/999-khione-finalize.rules >/dev/null
  # shortcut: once immutable, re-running this function (e.g. re-running
  # the installer later to tweak something unrelated) can no longer
  # reload rules live -- checked first so that case gets a clear message
  # instead of a confusing failure from the commands above.
  if grep -q "^enabled 2" < <(sudo auditctl -s 2>/dev/null); then
    echo "Audit ruleset is already immutable (that takes a reboot to"
    echo "change) -- rules.d files are current and will apply fresh on"
    echo "the next boot."
  else
    sudo augenrules --load || true
    if grep -q "^enabled 2" < <(sudo auditctl -s 2>/dev/null); then
      echo "Audit ruleset is now immutable until the next reboot."
    else
      echo "WARNING: expected the audit ruleset to be immutable now --"
      echo "check with: sudo auditctl -s"
    fi
  fi
}

# ---------------------------------------------------------------------
# Updates: daily official-repo pacman timer, gated by informant so a
# transaction aborts (rather than silently applying) when there's unread
# Arch News relevant to it -- Arch's own wiki names this exact combo.
# (arch-manwarn would narrow that gate to keyword-matched news instead of
# blocking on every post, which matters more for an unattended timer --
# dropped for now, its AUR build fails on this system: an openssl-sys/
# Rust-crate version mismatch upstream, confirmed live, not fixable from
# here.) AUR packages are never auto-applied here (unreviewed source,
# shouldn't update unattended) -- see configure_aur_update_check for
# their notify-only counterpart.
# ---------------------------------------------------------------------
configure_auto_updates() {
  echo "Setting up the daily news-gated auto-update timer..."
  if command -v informant &>/dev/null; then
    sudo install -d -m755 /etc/pacman.d/hooks
    sudo tee /etc/pacman.d/hooks/informant.hook >/dev/null <<'EOF'
[Trigger]
Operation = Upgrade
Type = Package
Target = *

[Action]
Description = Checking Arch Linux News for relevant updates...
When = PreTransaction
Exec = /usr/bin/informant check
Depends = informant
EOF
    # informant counts every recent item as unread the first time it runs,
    # and more than one unread item stops an update. This system was just
    # installed from the newest packages, so none of that news is for it.
    sudo informant read --all >/dev/null ||
      echo "WARNING: couldn't mark old Arch news as read, so updates wait until you run: sudo informant read"
  fi

  sudo tee /etc/systemd/system/khione-auto-update.service >/dev/null <<'EOF'
[Unit]
Description=Automatic pacman -Syu (official repos only, news-gated)
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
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

  # arch-audit: CVE-specific signal, distinct from "updates exist" --
  # names which currently-INSTALLED packages have a known vulnerability,
  # regardless of whether a fix has shipped yet (the main auto-update
  # timer above only ever sees the "fix shipped" case).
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
    sudo systemctl enable khione-arch-audit-check.timer
  fi

  systemctl_live daemon-reload
  sudo systemctl enable khione-auto-update.timer
}

# ---------------------------------------------------------------------
# Action-bridge script for the Security dashboard's "Apply AUR updates"
# button. Generated (not a static collectors/ file) for the same
# reason configure_aur_update_check's per-package script is: yay/
# makepkg refuse to run as root, and this script's own .service unit
# runs as root by default, so $user has to be baked in at install time.
#
# Rebuilt 2026-11-27 after the original version was removed (see git
# history: "remove the AUR-update auto-apply button and its sudo
# hole") for granting $user permanent passwordless sudo on raw pacman
# -- that meant any code execution as $user became instant, unprompted
# root, exactly the foothold the Plex2Shell incident this hardening
# pass responds to. This version grants $user NO new privileges at
# all: the script is already root (its .service has no User=), so it
# drops to $user only to download and build, then installs the result
# itself as root. What a build needs that isn't here, it installs itself
# too, from Arch's own packages only, and takes away again afterwards --
# not with makepkg --syncdeps, which would need $user to have sudo.
#
# Arch's own updates go in first: what a build needs has to match what
# is installed, and Arch doesn't support updating only some of it.
# ---------------------------------------------------------------------
configure_aur_update_action() {
  local user="$1"
  if ! command -v yay &>/dev/null; then
    echo "yay not installed, skipping the AUR-update action script."
    return 0
  fi
  echo "Setting up the AUR-update action script..."
  sudo install -Dm755 /dev/stdin /usr/local/bin/khione-action-update-aur <<EOF
#!/bin/bash
set -uo pipefail
source /usr/local/bin/khione-action-common.sh

trigger=/var/lib/hass/triggers/update-aur.trigger
out=/var/lib/hass/snapshots/khione_actions.json
consume_trigger "\$trigger" || exit 0

started="\$(date +%s)"
logfile="\$(mktemp)"
any_failed=false

brought=()

# A line of pacman's own record of an installed package.
record() {
  local name ver
  read -r name ver < <(pacman -Q "\$1" 2>/dev/null) || return 0
  sed -n "/^%\$2%\\\$/{n;p;q}" "/var/lib/pacman/local/\$name-\$ver/desc" 2>/dev/null
}

# The AUR names its git repos after the pkgbase, not the package: split
# packages share one, e.g. crowdsec-firewall-bouncer-nftables is built from
# crowdsec-firewall-bouncer.git alongside its -iptables sibling (cloning
# by package name gets an empty repo). So this builds a pkgbase, and
# installs only the packages it produced that are already installed here --
# never a sibling, which may conflict.
update_base() {
  local base="\$1" dir="\$2" before f name needs=() missing=() files=() names=()
  failed() {
    echo "\$base: \$1"
    tail -n 10 "\$dir/log"
    return 1
  }
  sudo -u $user git clone -q --depth=1 "https://aur.archlinux.org/\$base.git" "\$dir/src" > "\$dir/log" 2>&1 ||
    { failed "download FAILED"; return; }

  mapfile -t needs < <(sudo -u $user cat "\$dir/src/.SRCINFO" | build_needs)
  if ((\${#needs[@]})); then
    mapfile -t missing < <(pacman -T -- "\${needs[@]}")
  fi
  if ((\${#missing[@]})); then
    before="\$(pacman -Qq)"
    pacman -S --asdeps --needed --noconfirm -- "\${missing[@]}" > "\$dir/log" 2>&1 ||
      { failed "what it takes to build it couldn't be added"; return; }
    mapfile -t -O "\${#brought[@]}" brought < <(pacman -Qq | grep -vxFf <(echo "\$before"))
  fi

  sudo -u $user bash -c 'cd "\$1" && makepkg --noconfirm' _ "\$dir/src" > "\$dir/log" 2>&1 ||
    { failed "build FAILED"; return; }
  for f in "\$dir"/src/*.pkg.tar.zst; do
    [[ -e "\$f" ]] || continue
    name="\$(pacman -Qqp "\$f" 2>/dev/null)" || continue
    if pacman -Qq "\$name" &>/dev/null; then
      files+=("\$f")
      names+=("\$name")
    fi
  done
  if ((\${#files[@]} == 0)); then
    echo "\$base: build produced no package that is installed here"
    return 1
  fi
  pacman -U --noconfirm "\${files[@]}" > "\$dir/log" 2>&1 ||
    { failed "built OK but install FAILED"; return; }
  echo "\$base: updated \${names[*]}"
}

# A package that came from Arch, which has since dropped it, looks like one
# from the AUR if somebody has put one of the same name there. Swapping it
# for theirs isn't an update. pacman knows: it checked where Arch's came
# from, and has nothing to check for one built here.
bases=()
dropped=()
while read -r pkg _; do
  [[ -n "\$pkg" ]] || continue
  if [[ "\$(record "\$pkg" VALIDATION)" =~ ^(none)?\$ ]]; then
    base="\$(record "\$pkg" BASE)"
    bases+=("\${base:-\$pkg}")
  else
    dropped+=("\$pkg")
  fi
done < <(sudo -u $user yay -Qua 2>/dev/null)

if ((\${#dropped[@]})); then
  echo "Left alone: \${dropped[*]}. Arch made these and has stopped, and the AUR's are somebody else's. If you don't use them, they can be removed." >> "\$logfile"
fi
if ((\${#bases[@]} == 0)); then
  echo "The AUR has nothing to update." >> "\$logfile"
elif ! said="\$(official_updates)"; then
  any_failed=true
  { echo "\$said"; echo "Arch's own updates go first, and they didn't go in, so nothing from the AUR was updated."; } >> "\$logfile"
else
  mapfile -t bases < <(printf '%s\\n' "\${bases[@]}" | sort -u)
  for base in "\${bases[@]}"; do
    workdir="\$(mktemp -d)"
    chown $user:$user "\$workdir"
    update_base "\$base" "\$workdir" >> "\$logfile" || any_failed=true
    rm -rf "\$workdir"
  done
fi

# -u leaves what the new versions turned out to use.
if ((\${#brought[@]})); then
  pacman -Rnu --noconfirm -- "\${brought[@]}" &>/dev/null
fi

# So the page counts what's waiting now, not what was this morning.
for check in /usr/local/bin/khione-aur-check-* /usr/local/bin/khione-patching; do
  if [[ -x "\$check" ]]; then "\$check"; fi
done

finished="\$(date +%s)"
log="\$(cat "\$logfile")"
rm -f "\$logfile"
if [[ "\$any_failed" == true ]]; then success=false; else success=true; fi

mkdir -p "\$(dirname "\$out")"
python3 - "update_aur" "\$started" "\$finished" "\$success" "\$log" <<'PYEOF' > "\$out.tmp"
import json, sys
action, started, finished, success, output = sys.argv[1:6]
print(json.dumps({
    "action": action,
    "started_at": int(started),
    "finished_at": int(finished),
    "success": success == "true",
    "output_tail": output[-2000:],
}))
PYEOF
mv "\$out.tmp" "\$out"
EOF

  sudo tee /etc/systemd/system/khione-action-update-aur.path >/dev/null <<'EOF'
[Unit]
Description=Watch for the AUR-update action trigger from the Security dashboard

[Path]
PathExists=/var/lib/hass/triggers/update-aur.trigger

[Install]
WantedBy=multi-user.target
EOF
  sudo tee /etc/systemd/system/khione-action-update-aur.service >/dev/null <<'EOF'
[Unit]
Description=Run the AUR-update action triggered from the Security dashboard

[Service]
Type=oneshot
ExecStart=/usr/local/bin/khione-action-update-aur
EOF
  systemctl_live daemon-reload
}

# ---------------------------------------------------------------------
# Notify-only AUR update check -- generic, reusable per-package. The
# official-repo auto-update timer above never touches AUR packages
# (CrowdSec and its bouncer on Server now; when this was written it was
# plex-media-server, the literal entry point for the incident), so without
# this, "stay current" silently stops applying to exactly the internet-
# facing software that matters most.
# ---------------------------------------------------------------------
configure_aur_update_check() {
  local user="$1" package="$2" label="${3:-$2}"
  if ! command -v yay &>/dev/null; then
    echo "yay not installed, skipping AUR update check for $package."
    return 0
  fi
  echo "Setting up a notify-only AUR update check for $label..."
  local script="/usr/local/bin/khione-aur-check-$package"
  sudo install -Dm755 /dev/stdin "$script" <<EOF
#!/bin/bash
set -euo pipefail
update="\$(sudo -u $user yay -Qua 2>/dev/null | grep "^$package " || true)"
if [[ -n "\$update" ]]; then
  echo "$label AUR update available (never auto-applied): \$update" | systemd-cat -t khione-aur-check -p warning
fi
# Persisted for the dashboard (journal entries above aren't readable
# from there) -- written every run so "no update" also overwrites a
# stale "update available" from the last check.
out="/var/lib/hass/snapshots/aur-$package.json"
mkdir -p "\$(dirname "\$out")"
if [[ -n "\$update" ]]; then
  detail="\$(echo "\$update" | sed 's/\\\\/\\\\\\\\/g; s/"/\\\\"/g')"
  printf '{"package": "$package", "update_available": true, "detail": "%s"}' "\$detail" > "\$out.tmp"
else
  printf '{"package": "$package", "update_available": false, "detail": null}' > "\$out.tmp"
fi
mv "\$out.tmp" "\$out"
EOF
  local svc="khione-aur-check-$package"
  sudo tee "/etc/systemd/system/$svc.service" >/dev/null <<EOF
[Unit]
Description=Notify-only AUR update check for $label

[Service]
Type=oneshot
ExecStart=$script
EOF
  sudo tee "/etc/systemd/system/$svc.timer" >/dev/null <<EOF
[Unit]
Description=Daily AUR update check for $label

[Timer]
OnCalendar=daily
RandomizedDelaySec=20m
Persistent=true

[Install]
WantedBy=timers.target
EOF
  systemctl_live daemon-reload
  sudo systemctl enable "$svc.timer"
}

# ---------------------------------------------------------------------
# Jellyfin systemd sandboxing, applied as a drop-in so package upgrades
# never reset it. Same baseline as the sandbox Plex had here, adapted:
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
# If Jellyfin fails to start with this, bisect it the way Plex's sandbox
# was: drop one directive at a time, restart, check, until it runs.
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
# Docker daemon hardening, scoped to what's safe without hardware testing.
# Rootless Docker / userns-remap would add real containment for the
# Home Assistant container, but this host has a real Zigbee USB dongle
# passed through to it -- per research, that needs a dedicated hardware
# test window, not a blind change here, so it's deliberately left out.
# ---------------------------------------------------------------------
configure_docker_daemon_hardening() {
  if ! command -v docker &>/dev/null; then
    echo "docker not installed, skipping daemon hardening."
    return 0
  fi
  echo "Hardening the Docker daemon (no-new-privileges, ICC off, log limits)..."
  sudo install -d -m755 /etc/docker
  local conf=/etc/docker/daemon.json
  local existing="{}"
  [[ -f "$conf" ]] && existing="$(cat "$conf")"
  echo "$existing" | python3 -c '
import json, sys
d = json.load(sys.stdin)
d["no-new-privileges"] = True
d["icc"] = False
d.setdefault("log-driver", "json-file")
d.setdefault("log-opts", {})
d["log-opts"].setdefault("max-size", "10m")
d["log-opts"].setdefault("max-file", "3")
print(json.dumps(d, indent=2))
' | sudo tee "$conf" >/dev/null
  systemctl_live restart docker.service
}

# ---------------------------------------------------------------------
# AppArmor. DISABLED -- confirmed live this breaks boot entirely on this
# host (plain GRUB + linux-lts, Secure Boot off). Research's documented
# risk pattern was specifically systemd-boot+UKI+Secure Boot, which this
# host doesn't use, so the kernel param was applied as "safe" -- it
# wasn't. The box dropped off the network after the next real reboot,
# reproducibly (a second reboot didn't fix it, since it's a config
# problem, not a transient one), and recovery needed physical/console
# access to edit the GRUB boot entry and strip apparmor=1
# security=apparmor for a one-time boot. The exact root cause on this
# kernel wasn't chased down -- aa-status showed the apparmor kernel
# module as loaded beforehand, so it's not simply "unsupported kernel",
# but whatever it is, it's real and reproducible on this exact setup.
# Not worth re-attempting without a non-production box to actually debug
# it on, same reasoning as the Plex sandboxing bisection, but with a
# much worse failure mode (whole-box network loss vs. one service
# crashing) -- so left off rather than re-bisected.
configure_apparmor() {
  echo "AppArmor is deliberately disabled -- see the comment above this"
  echo "function. Confirmed live: it broke boot entirely on this host."
  return 0
}

# There used to be a configure_bootloader_password() here (GRUB superuser
# password, via password_pbkdf2). Removed 2026-11-28, confirmed live: GRUB's
# superuser mechanism restricts the WHOLE menu once a password is set, not
# just editing entries/recovery mode as this function's own comment assumed
# -- every normal boot ends up asking for it too, unless every auto-
# generated menuentry is flagged --unrestricted, which means hand-patching
# the grub package's own /etc/grub.d/10_linux (overwritten on the next grub
# update, silently undoing the fix). With no full-disk encryption on any
# edition, physical/console access already bypasses a GRUB password trivially
# (live-USB chroot), so the security value was always marginal -- not worth
# the choice between permanent every-boot friction or an ongoing patch
# against a package-owned file.

# ---------------------------------------------------------------------
# Post-boot tasks: a shared landing spot for anything that needs things
# the chroot install never has, most commonly a live NetworkManager
# D-Bus connection. Runs every boot via khione-post-boot-tasks.service;
# each task below is responsible for its own idempotency so repeat runs
# stay a safe no-op. Add future work that can't run inside the chroot
# install as another task_* function + a call to it at the bottom of
# the generated script -- no new unit needed.
#
# Today's only task: DNS threat blocking via Quad9 (9.9.9.9) -- a
# nonprofit, security-focused public resolver that blocks known-
# malicious domains using IBM X-Force threat intel, updated
# continuously on their end, nothing to sync or maintain here. This is
# the layer that would have actually caught the mining pools from this
# project's Nov 2026 incident (gulf.moneroocean.stream,
# pool.hashvault.pro) -- they're named domains, not bare IPs. Real
# limit: malware connecting straight to a raw IP skips DNS entirely and
# isn't touched by this. Overrides the active connection's DNS via
# NetworkManager (every edition in this repo enables
# NetworkManager.service, confirmed by grep across all mode.sh files)
# rather than editing /etc/resolv.conf directly, which NetworkManager
# would just overwrite on the next reconnect/reboot. Finds the real
# uplink connection by device type so it never touches loopback or
# Docker's bridge.
#
# Deferred to this service rather than run from install.sh directly:
# nmcli needs a LIVE NetworkManager reachable over D-Bus, not just the
# enabled-but-not-running state every other chroot-safe step in this
# file relies on. Confirmed live: this was a hard install blocker on
# EVERY edition -- "Error: Could not create NMClient object: Could not
# connect: No such file or directory" from the old
# `conn="$(nmcli ...)"` line, then `set -e` killed the whole installer
# on that failed command substitution before the old empty-$conn guard
# ever ran. Re-running on every boot (not just once) is deliberate: it
# self-heals if anything ever resets these settings, and covers a laptop
# that starts up on another network. It waits for network-online, since
# before that there's no active connection to find, and only reconnects
# when the DNS isn't set yet, so later boots don't drop the network.
# ---------------------------------------------------------------------
configure_post_boot_tasks() {
  echo "Setting up khione's post-boot tasks (DNS threat blocking)..."
  sudo install -Dm755 /dev/stdin /usr/local/bin/khione-post-boot-tasks <<'EOF'
#!/bin/bash
set -uo pipefail

task_dns_threat_blocking() {
  command -v nmcli &>/dev/null || return 0
  local conn
  conn="$(nmcli -t -f NAME,TYPE con show --active | awk -F: '$2=="802-3-ethernet" || $2=="802-11-wireless" {print $1; exit}')"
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
  sudo systemctl enable khione-post-boot-tasks.service
}
