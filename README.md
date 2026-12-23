<p align="center">
  <img width="400" height="389" alt="Screenshot_20260112_200906" src="./docs/images/KhioneLogov2.png" />
</p>

Khione is an Arch-based Linux distribution built to get a fully configured machine running with as little manual setup as possible. It is written to my exacting specifications, and mirrors what I use on the day to day, so I can immediately set up a new device with almost zero effort.

There are four editions to choose:

- Desktop Edition
- Server Edition
- Node Edition
- Ultra-Lightweight Edition

---

<p align="center">
  <img width="420" height="150" alt="Screenshot_20260112_200906" src="./docs/images/KhioneLogov2Desktop.png" />
</p>

```
frosteato@khione-desktop ~ $ fastfetch

OS         Khione Desktop
Role       Gaming + dev + creative
DE         KDE Plasma
Terminal   kitty
Est. Size  ~16.7 GB
Packages   92 (pacman)
```
Khione Desktop is a full daily-driver environment with programming, productivity, gaming, and creative tools already installed.

Where it all began. After one too many rounds of distro-hopping and reinstalling everything from scratch, I scripted my way to a distro with EVERYTHING I need pre-installed - not a 'bloat is the enemy' minimal setup, though it's still light and efficient.

**Gaming**

Steam, Wine, and Proton pre-installed, AMD drivers ready to go. Nowadays, what more do you need?

**Development**

Python, PHP with Composer, Node.js with npm, Docker and Docker Compose, Git, and VS Code - ready from first boot, backed by make and cmake.

**Creative & Media**

Krita, Blender, Kdenlive, OBS Studio, Audacity, and Darktable cover illustration, 3D, video editing, streaming, and photo work. Feishin and Jellyfin Desktop play your music, films and shows from a Khione Server.

**Music Production**

A dedicated setup script configures a Wine prefix specifically for FL Studio and Hatsune Miku V4X & Piapro Studio - sidestepping one of the most painful things to get working on Linux.

**Desktop Polish**

KDE Plasma, heavily customised with multiple themes and preset widgets - with Steam, Discord, Feishin and Jellyfin themed in Catppuccin Mocha to match - plus printing and scanning via CUPS and SANE, and Wacom tablet drivers out of the box.

<p align="center">
  <img width="3440" height="1440" alt="Khione Desktop screenshot 2" src="./docs/images/Desktop.png" />
</p>

---

<p align="center">
  <img width="375" height="150" alt="Screenshot_20260112_200906" src="./docs/images/KhioneLogov2Server.png" />
</p>

```
frosteato@khione-server ~ $ fastfetch

OS         Khione Server
Role       Self-hosted services
DE         KDE Plasma
Terminal   kitty
Est. Size  ~6.2 GB
Packages   57 (pacman)
```

Khione Server is, as the name implies, a server-focused edition. It is a lean profile tuned for long-running services, including Jellyfin and enough local tooling to debug directly on the machine. Using Arch Linux as a server is somewhat unconventional, but if you know what you're doing, it works just fine.

**Start Page**

Open `http://khione-svr.local` from any device at home, or `http://10.73.0.1` over the VPN, for one page that links to everything the server runs, with a green or red dot showing whether each service answers. It needs no login, and it runs separately from Home Assistant, so it's still there when something else isn't. LAN + VPN only.

**Media**

Jellyfin is installed and enabled from first boot, from the official repos, so it updates with the rest of the system. Point it at a library for films, shows and your own music, with free hardware transcoding. It's LAN + VPN only, and its web player is themed in Catppuccin Mocha to match Khione Desktop. One KRunner entry, Set Up Jellyfin Plugins, adds Trakt and MyAnimeList sync, Skip Intro buttons, and anime metadata from TheTVDB and AniList.

**Downloads**

Sonarr, Radarr and Lidarr find new episodes, films and albums, Prowlarr searches torrent sites for them, and qBittorrent downloads them. Finished downloads are renamed and moved straight into your Jellyfin libraries, and Bazarr adds subtitles. Seerr lets anyone with a Jellyfin account ask for a show or film. They run in Docker behind Gluetun, which sends qBittorrent and Prowlarr through ProtonVPN with port forwarding and acts as a kill switch: if the VPN drops, they have no internet at all, so your home address never shows. One KRunner entry, Set Up Downloads, asks for a ProtonVPN WireGuard key (a paid plan, for its P2P servers) and one login, checks the VPN works, then wires every app together. The web pages are LAN + VPN only and themed in Catppuccin Mocha (qBittorrent keeps its own look for now), and the dashboard shows each app and the VPN.

**Photos**

Immich runs containerised on :2283 (LAN and VPN only) as a self-hosted photo and video library, with its data kept outside the container so it survives reinstalls. It updates every night at 04:00 with the download apps, and the dashboard shows what changed or failed.

**Off-site Backups**

A daily restic job ships /etc, Home Assistant, the Immich library, Jellyfin (its users, playlists and history), the download apps' settings, and your Samba shares off-site to rsync.net (put an empty `.nobackup` file in any folder to skip it, e.g. a big media share), keeping 7 daily, 4 weekly, and 6 monthly snapshots - a one-time launcher walks you through linking your account. etckeeper keeps a git history of /etc on top. Jellyfin's databases are saved as consistent copies in `/var/lib/khione-backup/jellyfin-db/`: to restore them, stop Jellyfin and copy them back into `/var/lib/jellyfin/data/`, removing any `-wal`/`-shm` files there.

**File Sharing**

Samba handles file sharing, with wsdd making the server show up properly in Windows' Network browser. Cockpit adds a web GUI for shares, disks, and RAID arrays, with smartmontools watching disk health.

**Dashboard & Smart Home**

Home Assistant runs containerised on :8123, both for smart-home control (with support for a Zigbee coordinator dongle) and as the dashboard itself: seven native custom panels - Weather, Home, Plants, Meals, Recipes, Security, and TODO - fed by small systemd-timer collector scripts, no separate dashboard server involved. Its data lives outside the container, so it survives reinstalls.

**Remote Access**

Enough local tooling for hands-on debugging - terminal, file manager, text editor - plus SSH open for standard remote access, with ufw locked to only the ports each service actually needs. A WireGuard VPN reaches all of it securely from outside the house: add a phone or laptop with a QR code, and a built-in dynamic DNS updater keeps it connecting when your home IP changes.

**Security Hardening**

Server Edition opts into a full hardening pass: a default-deny firewall scoped to LAN where it can be, fail2ban and CrowdSec watching for abuse, file-integrity and audit monitoring, locked-down SSH/PAM/sysctl defaults, a hardened Docker daemon, gated auto-updates that won't apply a security fix silently, and Quad9 DNS filtering for known-malicious domains. See the architecture charts below for how it all fits together.

<br>

<p align="center">
  <img width="1920" height="1200" alt="Khione Server screenshot 2" src="./docs/images/Server.png" />
</p>

<br>

<h3 align="center">Server Architecture Overview</h3>

**Getting in, and what's there**

Everything reaches the server through the same front door. Numbers are ports.

```mermaid
%%{init: {"theme": "base", "fontFamily": "Helvetica Neue, Helvetica, Arial, sans-serif", "themeVariables": {
  "fontFamily": "Helvetica Neue, Helvetica, Arial, sans-serif",
  "fontSize": "14px",
  "primaryColor": "#f5eed8",
  "primaryTextColor": "#283618",
  "primaryBorderColor": "#8bb862",
  "lineColor": "#8a9a5b",
  "titleColor": "#283618",
  "edgeLabelBackground": "#f5eed8"
}, "flowchart": {"nodeSpacing": 16, "rankSpacing": 30, "wrappingWidth": 600, "padding": 10, "subGraphTitleMargin": {"top": 6, "bottom": 10}}}}%%
flowchart TD
    AWAY("<b>Away from home</b><br/>your own phones + laptops")
    ROUTER("<b>Home router</b><br/>forwards only 51820/udp")
    HOME("<b>At home</b><br/>anything on your network")

    subgraph DOOR["<b>FRONT DOOR</b>"]
        direction TB
        WG("<b>WireGuard</b> :51820<br/>known devices only,<br/>then same as home")
        UFW("<b>ufw</b><br/>closed by default,<br/>home + VPN only")
        LOCK("<b>Docker lockdown</b><br/>same for containers,<br/>which skip ufw")
        CROWDSEC("<b>CrowdSec</b><br/>drops known<br/>attackers")
        F2B("<b>fail2ban</b><br/>bans failed SSH +<br/>Cockpit logins")
    end

    START("<b>Start page</b> :80<br/>links to every page below, with a live dot showing whether each one answers")

    subgraph MEDIA["<b>WATCH, LISTEN + PHOTOS</b>"]
        direction TB
        JELLYFIN("<b>Jellyfin</b> :8096<br/>films, shows and music")
        IMMICH("<b>Immich</b> :2283<br/>photos + phone backup")
        IMMICHPARTS("<b>Immich's helpers</b><br/>machine learning, Postgres, Valkey")
    end

    subgraph DOWNLOADS["<b>DOWNLOADS</b>"]
        direction TB
        SEERR("<b>Seerr</b> :5055<br/>requests")
        SONARR("<b>Sonarr</b> :8989<br/>shows")
        RADARR("<b>Radarr</b> :7878<br/>films")
        LIDARR("<b>Lidarr</b> :8686<br/>music")
        BAZARR("<b>Bazarr</b> :6767<br/>subtitles")
        PROWLARR("<b>Prowlarr</b> :9696<br/>torrent sites")
        QBIT("<b>qBittorrent</b> :8090<br/>torrents")
        FLARE("<b>FlareSolverr</b><br/>Cloudflare checks")
        GLUETUN("<b>Gluetun</b><br/>ProtonVPN kill switch")
        SEERR ~~~ PROWLARR
        SONARR ~~~ QBIT
        RADARR ~~~ FLARE
        LIDARR ~~~ GLUETUN
        BAZARR ~~~ GLUETUN
    end

    subgraph SMART["<b>SMART HOME</b>"]
        direction TB
        HA("<b>Home Assistant</b> :8123<br/>smart home, Zigbee-ready")
        PANELS("<b>Khione Dashboard</b>, inside it<br/>Weather, Home, Plants, Meals,<br/>Recipes, Security, TODO")
        COLLECTORS("<b>9 small collectors</b><br/>feed it news, health,<br/>updates and security")
    end

    subgraph ADMIN["<b>FILES + ADMIN</b>"]
        direction TB
        SAMBA("<b>Samba</b> :445<br/>shared folders")
        NAMES("<b>Avahi + wsdd</b><br/>find it by name")
        COCKPIT("<b>Cockpit</b> :9090<br/>disks, RAID, shares")
        SSH("<b>SSH</b> :22<br/>rate-limited")
    end

    AWAY ==> ROUTER ==> DOOR
    HOME ==> DOOR
    DOOR ==> START === MEDIA === DOWNLOADS === SMART === ADMIN

    classDef outside fill:#f5eed8,stroke:#704d2c,color:#704d2c,stroke-width:1px,stroke-dasharray: 4 3;
    classDef network fill:#d8f0f5,stroke:#40c4db,color:#1c5a66,stroke-width:1.5px;
    classDef service fill:#e1f0d2,stroke:#8bb862,color:#3c5424,stroke-width:1.5px;
    class AWAY,ROUTER,HOME outside
    class WG,UFW,LOCK,CROWDSEC,F2B network
    class START,JELLYFIN,IMMICH,IMMICHPARTS,SEERR,SONARR,RADARR,LIDARR,BAZARR,PROWLARR,QBIT,FLARE,GLUETUN,HA,PANELS,COLLECTORS,SAMBA,NAMES,COCKPIT,SSH service
    style DOOR fill:#f1fafc,stroke:#40c4db,color:#1c5a66,rx:10,ry:10
    style MEDIA fill:#f4faee,stroke:#8bb862,color:#3c5424,rx:10,ry:10
    style DOWNLOADS fill:#f4faee,stroke:#8bb862,color:#3c5424,rx:10,ry:10
    style SMART fill:#f4faee,stroke:#8bb862,color:#3c5424,rx:10,ry:10
    style ADMIN fill:#f4faee,stroke:#8bb862,color:#3c5424,rx:10,ry:10
```

**From asking for something to watching it**

```mermaid
%%{init: {"theme": "base", "fontFamily": "Helvetica Neue, Helvetica, Arial, sans-serif", "themeVariables": {
  "fontFamily": "Helvetica Neue, Helvetica, Arial, sans-serif",
  "fontSize": "14px",
  "primaryColor": "#f5eed8",
  "primaryTextColor": "#283618",
  "primaryBorderColor": "#8bb862",
  "lineColor": "#8a9a5b",
  "titleColor": "#283618",
  "edgeLabelBackground": "#f5eed8"
}, "flowchart": {"nodeSpacing": 16, "rankSpacing": 30, "wrappingWidth": 600, "padding": 10, "subGraphTitleMargin": {"top": 6, "bottom": 10}}}}%%
flowchart TD
    subgraph ASK["<b>1. ASK FOR IT</b>"]
        direction TB
        SEERR("<b>Seerr</b><br/>anyone with a Jellyfin login<br/>asks for a show or film")
        YOU("<b>You</b><br/>add a show, film or artist<br/>in the app itself")
    end

    subgraph FIND["<b>2. LOOK OUT FOR IT</b>"]
        direction TB
        SONARR("<b>Sonarr</b><br/>shows")
        RADARR("<b>Radarr</b><br/>films")
        LIDARR("<b>Lidarr</b><br/>music")
    end

    subgraph FETCH["<b>3. FETCH IT, BEHIND GLUETUN'S KILL SWITCH</b>"]
        direction TB
        PROWLARR("<b>Prowlarr</b><br/>searches torrent sites")
        FLARE("<b>FlareSolverr</b><br/>handles Cloudflare checks")
        QBIT("<b>qBittorrent</b><br/>downloads, then stops sharing")
    end

    subgraph FILE["<b>4. FILE IT, ON THE MEDIA DRIVE</b>"]
        direction TB
        MOVE("<b>Sonarr, Radarr, Lidarr</b><br/>rename it and move it<br/>into your library")
        BAZARR("<b>Bazarr</b><br/>adds English subtitles")
    end

    JELLYFIN("<b>5. WATCH IT IN JELLYFIN</b><br/>on a TV, phone or laptop, at home or over the VPN")
    PROTON("<b>ProtonVPN</b><br/>the only way out: if it drops,<br/>these three have no internet")
    SITES("<b>Torrent sites + peers</b><br/>never see your home address")
    TRACK("<b>Trakt + MyAnimeList</b><br/>note what you watched, if you link them")

    ASK ==> FIND ==> FETCH ==> FILE ==> JELLYFIN
    FETCH <--> PROTON <--> SITES
    JELLYFIN -.-> TRACK

    classDef outside fill:#f5eed8,stroke:#704d2c,color:#704d2c,stroke-width:1px,stroke-dasharray: 4 3;
    classDef network fill:#d8f0f5,stroke:#40c4db,color:#1c5a66,stroke-width:1.5px;
    classDef service fill:#e1f0d2,stroke:#8bb862,color:#3c5424,stroke-width:1.5px;
    class YOU,PROTON,SITES,TRACK outside
    class PROWLARR,FLARE,QBIT network
    class SEERR,SONARR,RADARR,LIDARR,MOVE,BAZARR,JELLYFIN service
    style FETCH fill:#f1fafc,stroke:#40c4db,color:#1c5a66,rx:10,ry:10
    style ASK fill:#f4faee,stroke:#8bb862,color:#3c5424,rx:10,ry:10
    style FIND fill:#f4faee,stroke:#8bb862,color:#3c5424,rx:10,ry:10
    style FILE fill:#f4faee,stroke:#8bb862,color:#3c5424,rx:10,ry:10
```

**Keeping it safe, current and backed up**

```mermaid
%%{init: {"theme": "base", "fontFamily": "Helvetica Neue, Helvetica, Arial, sans-serif", "themeVariables": {
  "fontFamily": "Helvetica Neue, Helvetica, Arial, sans-serif",
  "fontSize": "14px",
  "primaryColor": "#f5eed8",
  "primaryTextColor": "#283618",
  "primaryBorderColor": "#8bb862",
  "lineColor": "#8a9a5b",
  "titleColor": "#283618",
  "edgeLabelBackground": "#f5eed8"
}, "flowchart": {"nodeSpacing": 16, "rankSpacing": 30, "wrappingWidth": 600, "padding": 10, "subGraphTitleMargin": {"top": 6, "bottom": 10}}}}%%
flowchart TD
    subgraph LOCKED["<b>LOCKED DOWN</b>"]
        direction TB
        SSHD("<b>sshd</b><br/>no root, 3 tries,<br/>keys once set up")
        PAM("<b>pam_faillock</b><br/>5 failed logins =<br/>15 min lockout")
        SYSCTL("<b>sysctl</b><br/>kernel<br/>hardening")
        DOCKERD("<b>Docker daemon</b><br/>no new privileges,<br/>log limits")
        SANDBOX("<b>Jellyfin sandbox</b><br/>writes only to<br/>its own folders")
    end

    subgraph WATCHED["<b>WATCHED</b>"]
        direction TB
        AIDE("<b>AIDE</b><br/>changed system<br/>files, daily")
        AUDITD("<b>auditd</b><br/>programs in temp folders,<br/>Jellyfin plugins")
        ARCHAUDIT("<b>arch-audit</b><br/>known security<br/>holes, daily")
        NETWATCH("<b>khione-netwatch</b><br/>odd outgoing<br/>connections")
        NETNOISE("<b>khione-netnoise</b><br/>blocked attempts<br/>to get in")
        HEALTH("<b>Disks + temps</b><br/>space, SMART<br/>health, heat")
        APPS("<b>khione-downloads</b><br/>the download apps<br/>and their VPN")
        BANS("<b>khione-security</b><br/>are the guards up,<br/>and who's banned")
        AIDE ~~~ NETNOISE
        AUDITD ~~~ HEALTH
        ARCHAUDIT ~~~ APPS
        NETWATCH ~~~ BANS
    end

    DASH("<b>Khione Dashboard</b><br/>Home and Security pages, with buttons to update,<br/>accept file changes or shut down in an emergency")

    subgraph UPKEEP["<b>KEPT CURRENT + BACKED UP</b>"]
        direction TB
        PACMAN("<b>System updates</b><br/>daily, held until<br/>Arch News is read")
        CONTAINERS("<b>Container updates</b><br/>nightly: Immich +<br/>download apps")
        AUR("<b>CrowdSec updates</b><br/>checked daily,<br/>applied by you")
        DDNS("<b>khione-ddns</b><br/>home address,<br/>every 5 minutes")
        ARRSITES("<b>khione-arr-sites</b><br/>re-adds torrent sites<br/>the apps refused")
        RESTIC("<b>restic</b><br/>daily: /etc, Home Assistant, Immich, Jellyfin,<br/>download apps' settings, shared folders")
        ETCKEEPER("<b>etckeeper</b><br/>a history of every<br/>change to /etc")
        PACMAN & CONTAINERS ~~~ RESTIC
        AUR ~~~ ETCKEEPER
        DDNS ~~~ ARRSITES
    end

    subgraph OUT["<b>OUTSIDE SERVICES</b>"]
        direction TB
        RSYNCNET("<b>rsync.net</b><br/>holds the encrypted<br/>backups")
        DUCKDNS("<b>DuckDNS</b><br/>the VPN's name, so<br/>devices find home")
        QUAD9("<b>Quad9 DNS</b><br/>blocks malicious<br/>domains")
        CSAPI("<b>CrowdSec API</b><br/>shared blocklist,<br/>pull-only")
    end

    LOCKED -- "if something still gets through" --> WATCHED
    WATCHED -- "every result goes to" --> DASH
    DASH <-- "buttons + results" --> UPKEEP
    UPKEEP -- "with help from" --> OUT

    classDef locked fill:#e6defa,stroke:#5d4799,color:#3d2e63,stroke-width:1.5px;
    classDef network fill:#d8f0f5,stroke:#40c4db,color:#1c5a66,stroke-width:1.5px;
    classDef service fill:#e1f0d2,stroke:#8bb862,color:#3c5424,stroke-width:1.5px;
    classDef upkeep fill:#f6e6b8,stroke:#c9a23d,color:#6b5420,stroke-width:1.5px;
    classDef outside fill:#f5eed8,stroke:#704d2c,color:#704d2c,stroke-width:1px,stroke-dasharray: 4 3;
    class SSHD,PAM,SYSCTL,DOCKERD,SANDBOX locked
    class AIDE,AUDITD,ARCHAUDIT,NETWATCH,NETNOISE,HEALTH,APPS,BANS network
    class DASH service
    class PACMAN,AUR,CONTAINERS,ARRSITES,DDNS,RESTIC,ETCKEEPER upkeep
    class RSYNCNET,DUCKDNS,QUAD9,CSAPI outside
    style LOCKED fill:#f6f3fd,stroke:#5d4799,color:#3d2e63,rx:10,ry:10
    style WATCHED fill:#f1fafc,stroke:#40c4db,color:#1c5a66,rx:10,ry:10
    style UPKEEP fill:#fdf8e8,stroke:#c9a23d,color:#6b5420,rx:10,ry:10
    style OUT fill:#fefae0,stroke:#704d2c,color:#704d2c,rx:10,ry:10
```

> Not pictured: AppArmor was evaluated and deliberately left disabled - it broke boot on this specific GRUB + `linux-lts` setup, with no Secure Boot involved. The root cause wasn't pinned down, so it stays off rather than risk round two.

---

<p align="center">
  <img width="340" height="150" alt="Screenshot_20260112_200906" src="./docs/images/KhioneLogov2Node.png" />
</p>

```
frosteato@khione-node ~ $ fastfetch

OS         Khione Node
Role       Always-on kiosk
DE         KDE Plasma
Terminal   kitty
Est. Size  ~5.6 GB
Packages   38 (pacman)
```

Node is... minimal. Its entire job is to show the Server's dashboard on a dedicated screen - and it shares the same ufw firewall baseline as the other editions. It's theme is pretty cute though.

**First boot**

Boots into a plain KDE Plasma session. One manual, one-time step: open Firefox and point it at the Server's dashboard (`http://<server-ip>:8123`), then set it as the homepage or pin the tab so it's there on every login.

**Always On**

Sleep, suspend, and hibernate are all disabled while plugged in, so it stays reachable as an always-on appliance.

<br>

<p align="center">
  <img width="1920" height="1200" alt="Khione Node screenshot 2" src="./docs/images/Node.png" />
</p>

---

<p align="center">
  <img width="332" height="150" alt="Screenshot_20260112_200906" src="./docs/images/KhioneLogov2ULW.png" />
</p>

```
frosteato@khione-ulw ~ $ fastfetch

OS         Khione ULW
Role       Ultra-Lightweight, build-it-yourself
DE         Xfce
Terminal   kitty
Est. Size  ~3.7 GB
Packages   51 (pacman)
```

ULW means Ultra-Lightweight. It uses Xfce instead of KDE Plasma, and otherwise comes as a pretty much blank slate.  Just the bare essentials like a file manager and browser.

**Featherweight**

Xfce, picom, and a bare 47-package base add up to a system that idles at under 1GB of RAM - plenty of headroom, or great for older systems.

**Still the Khione Treatment**

ULW still has a colour coded theme made to look as close to the KDE - based flavours as can be, keeping it both distinct and familiar.

<p align="center">
  <img width="1920" height="1080" alt="Khione ULW screenshot 2" src="./docs/images/ulw.png" />
</p>

---

<h2 align="center">Roadmap</h2>

1. Music production revamp: Bitwig Studio by default, with Bottles as an easy VST manager: one bottle per plugin suite (Miku is one of them), and the FL Studio installer moved into its own bottle
2. Move the VPN address off DuckDNS and onto my own domain (e.g. with deSEC)

---

<h2 align="center">Installation Guide</h2>

The Khione install flow is mostly automated, while keeping the key Archinstall choices in your hands.

## Before you begin

- Use a stable internet connection during install.
- Decide which ISO you want:
  - Desktop Edition: full daily-driver setup.
  - Server Edition: lightweight setup with server defaults.
  - Node Edition: minimal setup with just the base system and Firefox.
  - Ultra-Lightweight Edition: bare-bones Xfce setup, build-it-yourself.
 
## Step 1: Download the ISO

Download the Desktop, Server, Node, or Ultra-Lightweight ISO from the Releases page.

Optional but recommended checksum verification:

```bash
sha256sum <your-iso-file>.iso
```

## Step 2: Write the ISO to a USB

Use USBImager, Balena Etcher, or Rufus.

If you are on Linux and want to use `dd`:

```bash
sudo dd if=<your-iso-file>.iso of=/dev/<usb-device> bs=4M status=progress oflag=sync
```

## Step 3: Boot from the USB

- Boot the target machine from the USB.
- Select the Khione install option in the boot menu.
- The installer launcher should auto-start on tty1.

If it does not auto-start, run it manually:

```bash
/root/start-install.sh
```

## Step 4: Complete Archinstall base configuration

In Archinstall, configure the basics:

- Mirror region
- Disk layout and mount points
- User account(s) and passwords
- Timezone and locale

Then let Archinstall complete the base system installation.

## Step 5: Let Khione finish setup

After Archinstall finishes, Khione continues automatically and applies packages, services, and system configuration.

Install output is logged to:

```bash
/var/log/khione/install-<timestamp>.log
```

## Step 6: Reboot into Khione

Once setup fully completes:

- Reboot
- Remove the USB when prompted
- Log into your new system

## Step 7: Quick post-install checks

- Confirm networking is up
- Run updates

```bash
yay
```

For troubleshooting logs:

```bash
cat /var/log/archinstall/install.log
ls -1 /var/log/khione/
```

## Step 8: Success!

Khione is now installed and ready to use, tweak, and build on.

---

<h2 align="center">Music Production Support</h2>

Linux and music production have historically not gotten along, especially in the PulseAudio days. DAW support isn't great and wine tends to fight back. Khione includes a dedicated setup script that handles the fiddly bits for you.

## FL Studio + Hatsune Miku

`fl-miku-setup` creates a dedicated Wine prefix pre-configured for FL Studio and the Crypton Piapro Studio voicebank suite, including Japanese locale and font setup so the installers actually render correctly.

**Supported:**
- FL Studio 25
- Piapro Studio VST
- Hatsune Miku V4X voicebank
- Hatsune Miku V4 English voicebank

> **Note:** Hatsune Miku V6 / Vocaloid 6 is currently broken on Linux under Wine and, whilst optionally included, will not properly work.

## Setup

Download your installers and put them in the right place:

- The script will download FL Studio automatically.
- Place your SonicWire Miku V4X zip anywhere inside `~/Installers/Audio/MikuV4X/`.

Then search for `FL Miku Setup` in KRunner, or run it from a terminal:

```bash
fl-miku-setup
```

It will walk you through everything interactively. You can re-run it at any time to install individual components, regenerate launchers, or activate voicebank licences.

## After setup

The following entries will appear in KRunner:

- `FL Studio` — launch the DAW
- `FL Miku Wine Config` — open winecfg for the fl-miku prefix
- `Kill FL Miku Wine` — stop the Wine server

---

<h2 align="center">FAQ</h2>


## Why not use a headless server?

- No modern hardware has a meaningful loss from having something like plasma running in the background
  - Miku :)
- Sometimes it's easier to debug on-device and this is running on a spare laptop
  - Miku :D
- I can still SSH in
  - Miku :3
- I wanted an excuse to rice Arch again
  - Miku :0
- I have a staggering skill issue

## How do I use my programs?

Pressing alt + space will open KRunner, which you can use to type in any program name or category and it will appear.

## How do I update my programs?

Just type yay into the terminal, it will find and update everything for you. Very handy.

## How do I get new programs?

Google "*program you need or problem to solve* Arch" and and it will probably appear. If it's part of the main Arch repos you can do 

```
sudo pacman -S *packageName*
```
and if it's part of the AUR you can do
```
yay -S *packageName*
```
to install it.

---

<h2 align="center">Credit where credit is due</h2>

## Arch Linux

Obviously, this is built on top of Arch Linux. Thank you for every maintainer for their hard work!

`https://archlinux.org/`

## Archinstall

My scripts and changes are stapled onto & around Archinstall. Without their incredible work this wouldn't be possible. Thanks!

`https://archinstall.archlinux.page/`

## Wallpapers

- Ina: https://www.pixiv.net/en/artworks/103938068
- Miku: https://www.pixiv.net/en/artworks/73597952
- K-On!: https://www.kyotoanimation.co.jp/en/ Promo Image
- Rei: https://steamcommunity.com/sharedfiles/filedetails/?id=3305590289 (modified)

---

<h2 align="center">AI Usage Disclaimer</h2>

Generative AI may or may not be used for the creation of this project. All releases are still also manually tested.
