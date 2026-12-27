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

<h2 align="center">Compatibility</h2>

Khione runs on ordinary 64-bit Intel and AMD PCs and laptops, old or new.

| | Desktop | Server | Node | ULW |
| --- | --- | --- | --- | --- |
| Recommended RAM | 8 GB | 6 GB | 4 GB | 2 GB |
| RAM usage when idle | 1.1 GB | 3.3 GB | 1 GB | 0.8 GB |
| Recommended minimum disk space | 64 GB | 64 GB | 32 GB | 16 GB |
| Disk usage upon install | 25 GB | 18.5 GB | 7.5 GB | 5 GB |

Every edition is tested with this much RAM or less, except that ULW gets 4 GB while it installs. More is better, especially for games, Blender or a Server with the download apps switched on. The Server's films, shows, music and photos need room of their own.

| | Works? | |
| --- | --- | --- |
| **AMD and Intel graphics** | Yes | Vulkan and hardware video decoding are set up for you |
| **NVIDIA graphics** | Partly | Gets the open-source nouveau driver, which is slower in games. Khione doesn't set up NVIDIA's own |
| **UEFI and older BIOS** | Yes | The USB starts on both |
| **Secure Boot** | No | Switch it off in the firmware settings before you start |
| **ARM** (Raspberry Pi, Apple M-series) | No | |
| **Virtual machines** | Yes | Every edition is tested in QEMU |
| **Wi-Fi** | Mostly | Some older Broadcom cards work in the installer, but need `broadcom-wl-dkms` afterwards, so have a network cable ready |
| **Windows games** | Mostly | Desktop runs them through Steam and Proton. Games whose anti-cheat shuts out Linux don't work |
| **Windows music plugins** | Mostly | Desktop adds them to Bitwig. See [Windows plugins in Bitwig](#windows-plugins-in-bitwig) |

The Server works with whatever you already have: its pages open in any browser, its shared folders show up on Windows, macOS and Linux, and phones reach it through WireGuard.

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
Est. Size  ~25 GB
Packages   91 (pacman)
```
Khione Desktop is a full daily-driver environment with programming, productivity, gaming, and creative tools already installed.

Where it all began. After one too many rounds of distro-hopping and reinstalling everything from scratch, I scripted my way to a distro with EVERYTHING I need pre-installed - not a 'bloat is the enemy' minimal setup, though it's still light and efficient.

**Gaming**

Steam, Wine, and Proton pre-installed, with the drivers for your AMD or Intel graphics already set up (NVIDIA cards get the open-source one). Nowadays, what more do you need?

**Development**

Python, PHP with Composer, Node.js with npm, Docker and Docker Compose, Git, and VS Code - ready from first boot, backed by make and cmake.

**Creative & Media**

Krita, Blender, Kdenlive, OBS Studio, Audacity, and Darktable cover illustration, 3D, video editing, streaming, and photo work. Feishin and Jellyfin Desktop play your music, films and shows from a Khione Server.

**Music Production**

Bitwig Studio is installed and ready. Windows-only plugins go in through a small window: drop an installer on it, and the plugin turns up in Bitwig. Hatsune Miku V4X & Piapro Studio have an installer of their own - sidestepping some of the most painful things to get working on Linux.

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
Est. Size  ~18.5 GB
Packages   57 (pacman)
```

Khione Server is, as the name implies, a server-focused edition. It is a lean profile tuned for long-running services, including Jellyfin and enough local tooling to debug directly on the machine. Using Arch Linux as a server is somewhat unconventional, but if you know what you're doing, it works just fine.

**Start Page**

Open `http://khione-svr.local` from any device at home, or `http://10.73.0.1` over the VPN, for one page that links to everything the server runs, with a green or red dot showing whether each service answers. It needs no login, and it runs separately from Home Assistant, so it's still there when something else isn't. LAN + VPN only.

**Media**

Jellyfin is installed and enabled from first boot, from the official repos, so it updates with the rest of the system. Point it at a library for films, shows and your own music, with free hardware transcoding. It's LAN + VPN only, and its web player is themed in Catppuccin Mocha to match Khione Desktop. One KRunner entry, Set Up Jellyfin Plugins, adds Trakt and MyAnimeList sync, Skip Intro buttons, and anime metadata from TheTVDB and AniList.

**Downloads**

Sonarr, Radarr and Lidarr find new episodes, films and albums, Prowlarr searches torrent sites for them, and qBittorrent downloads them. If your system drive is an SSD with 150 GB free and your media is on a hard drive, unfinished downloads stay on the SSD, because a hard drive is very slow at the small random writes torrents make. Finished ones are renamed and moved straight into your Jellyfin libraries, and Bazarr adds subtitles. A small Khione helper lets Lidarr find artists whose names aren't in Latin letters, such as Japanese ones. Others replace downloads that have stalled, and sort out the music Lidarr downloads but won't import: packed files, one long file per disc, or a different edition. If you switch it on, Lidarr can also take an album from YouTube when no site has it: each song is recognised by its sound before it's kept, and a better copy from a site replaces it later. YouTube often refuses VPN addresses, so this part uses your home connection. Seerr lets anyone with a Jellyfin account ask for a show or film. The apps run in Docker, and Gluetun sends qBittorrent and Prowlarr through ProtonVPN with port forwarding and acts as a kill switch: if the VPN drops, those two have no internet at all, so torrents never show your home address. One KRunner entry, Set Up Downloads, asks for a ProtonVPN WireGuard key (a paid plan, for its P2P servers) and one login, checks the VPN works, then wires every app together. The web pages are LAN + VPN only and themed in Catppuccin Mocha, and the dashboard shows each app and the VPN.

**Photos**

Immich runs containerised on :2283 (LAN and VPN only) as a self-hosted photo and video library, with its data kept outside the container so it survives reinstalls. It updates every night at 04:00 with the download apps, and the dashboard shows what changed or failed. Its dark look is in Catppuccin Mocha too.

**Off-site Backups**

A daily restic job ships /etc, Home Assistant, the Immich library, Jellyfin (its users, playlists and history), the download apps' settings, and your Samba shares off-site to rsync.net (put an empty `.nobackup` file in any folder to skip it, e.g. a big media share), keeping 7 daily, 4 weekly, and 6 monthly snapshots - a one-time launcher walks you through linking your account. etckeeper keeps a git history of /etc on top. Jellyfin's databases are saved as consistent copies in `/var/lib/khione-backup/jellyfin-db/`: to restore them, stop Jellyfin and copy them back into `/var/lib/jellyfin/data/`, removing any `-wal`/`-shm` files there.

**File Sharing**

Samba handles file sharing, with wsdd making the server show up properly in Windows' Network browser. Cockpit adds a web GUI for shares, disks, and RAID arrays, with smartmontools watching disk health. It's themed in Catppuccin Mocha as well, when your device uses a dark look.

**Dashboard & Smart Home**

Home Assistant runs containerised on :8123, both for smart-home control (with support for a Zigbee coordinator dongle) and as the dashboard itself: seven native custom panels - Weather, Home, Plants, Meals, Recipes, Security, and TODO - fed by small systemd-timer collector scripts, no separate dashboard server involved. Its data lives outside the container, so it survives reinstalls.

**Remote Access**

Enough local tooling for hands-on debugging - terminal, file manager, text editor - plus SSH open for standard remote access, with ufw locked to only the ports each service actually needs. A WireGuard VPN reaches all of it securely from outside the house: add a phone or laptop with a QR code, and a built-in dynamic DNS updater keeps it connecting when your home IP changes.

**Security Hardening**

Server Edition opts into a full hardening pass: a default-deny firewall scoped to LAN where it can be, fail2ban and CrowdSec watching for abuse, file-integrity and audit monitoring, locked-down SSH/PAM/sysctl defaults, a hardened Docker daemon, gated auto-updates that won't apply a security fix silently, and Quad9 DNS filtering for known-malicious domains. See the architecture diagram below for how it all fits together.

<br>

<p align="center">
  <img width="1920" height="1200" alt="Khione Server screenshot 2" src="./docs/images/Server.png" />
</p>

<br>

<h3 align="center">Server Architecture Overview</h3>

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
}, "flowchart": {"nodeSpacing": 6, "rankSpacing": 18, "wrappingWidth": 600, "padding": 8, "subGraphTitleMargin": {"top": 6, "bottom": 8}}}}%%
flowchart TD
    %% The kill switch comes first so that linkStyle 1,2 below can paint it red
    GLUETUN --- DRIVE
    GLUETUN == "the only way out" ==> TUNNEL
    GLUETUN -. "blocked" .-x OUT

    AWAY("<b>Your devices, away</b><br/>through the internet")
    ROUTER("<b>Home router</b><br/>forwards only 51820/udp")
    HOME("<b>Your devices, at home</b><br/>on the LAN")

    subgraph DOOR["<b>FRONT DOOR</b>"]
        direction TB
        WG("<b>WireGuard</b> :51820<br/>known devices only")
        UFW("<b>ufw</b><br/>LAN + VPN only")
        LOCK("<b>Docker lockdown</b><br/>same, for containers")
        CROWDSEC("<b>CrowdSec</b><br/>known attackers")
        F2B("<b>fail2ban</b><br/>failed logins")
    end

    START("<b>Start page</b> :80<br/>links to every page, with a live dot for each")

    subgraph ADMIN["<b>FILES + ADMIN</b>"]
        SAMBA("<b>Samba</b> :445<br/>shared folders")
        COCKPIT("<b>Cockpit</b> :9090<br/>disks, shares")
        SSH("<b>SSH</b> :22<br/>terminal")
        NAMES("<b>Avahi + wsdd</b><br/>find it by name")
    end

    subgraph SMART["<b>SMART HOME</b>"]
        HA("<b>Home Assistant</b> :8123<br/>Docker, Zigbee-ready")
        PANELS("<b>Khione Dashboard</b><br/>Weather, Home,<br/>Plants, Meals,<br/>Recipes, Security,<br/>TODO")
    end

    subgraph MEDIA["<b>MEDIA + PHOTOS</b>"]
        JELLYFIN("<b>Jellyfin</b> :8096<br/>films, TV, music")
        IMMICH("<b>Immich</b> :2283<br/>Docker, photos")
        IMMICHPARTS("<b>Immich's helpers</b><br/>Postgres, Valkey,<br/>machine learning")
    end

    subgraph APPS["<b>DOWNLOADS</b> (Docker)"]
        SEERR("<b>Seerr</b> :5055<br/>requests")
        SONARR("<b>Sonarr</b> :8989<br/>shows")
        RADARR("<b>Radarr</b> :7878<br/>films")
        LIDARR("<b>Lidarr</b> :8686<br/>music, plus a<br/>search helper")
        BAZARR("<b>Bazarr</b> :6767<br/>subtitles")
        YOUTUBE("<b>YouTube fallback</b><br/>for Lidarr, optional")
    end

    subgraph WATCH["<b>GUARDS</b>"]
        HARDEN("<b>Hardening</b><br/>sshd, PAM,<br/>sysctl, Docker,<br/>Jellyfin")
        AIDE("<b>AIDE</b><br/>changed files")
        AUDITD("<b>auditd</b><br/>odd programs")
        ARCHAUDIT("<b>arch-audit</b><br/>security holes")
        NETWATCH("<b>netwatch</b><br/>odd traffic out")
        NETNOISE("<b>netnoise</b><br/>blocked traffic")
        HEALTH("<b>smartd + temps</b><br/>disks, heat")
        HARDEN ~~~ AIDE
        AUDITD ~~~ ARCHAUDIT
        NETWATCH ~~~ NETNOISE
    end

    DRIVE[("<b>Media drive</b><br/>library, downloads")]

    subgraph GLUETUN["<b>GLUETUN KILL SWITCH</b>"]
        PROWLARR("<b>Prowlarr</b> :9696<br/>torrent sites")
        QBIT("<b>qBittorrent</b> :8090<br/>downloads")
        FLARE("<b>FlareSolverr</b><br/>Cloudflare checks")
    end

    subgraph UPKEEP["<b>UPKEEP</b>"]
        PACMAN("<b>System updates</b><br/>daily, news first")
        CONTAINERS("<b>Container updates</b><br/>nightly")
        ARRSITES("<b>khione-arr-sites</b><br/>adds missed sites")
        RESTIC("<b>restic</b><br/>daily backup")
        ETCKEEPER("<b>etckeeper</b><br/>history of /etc")
        DDNS("<b>khione-ddns</b><br/>tracks home IP")
        PACMAN ~~~ CONTAINERS
        RESTIC ~~~ ETCKEEPER
        DDNS ~~~ ARRSITES
    end

    subgraph OUT["<b>OUT VIA YOUR HOME CONNECTION</b>"]
        direction TB
        RSYNCNET("<b>rsync.net</b><br/>encrypted backups")
        DUCKDNS("<b>DuckDNS</b><br/>the VPN's name")
        QUAD9("<b>Quad9</b><br/>filtered DNS")
        CSAPI("<b>CrowdSec API</b><br/>blocklist")
        REST("<b>Everything else</b><br/>updates, artwork,<br/>YouTube")
    end

    subgraph TUNNEL["<b>OUT VIA PROTONVPN</b>"]
        PROTON("<b>ProtonVPN</b><br/>if it drops,<br/>no internet")
        SITES("<b>Torrent sites + peers</b><br/>never see your IP")
    end

    AWAY ==> ROUTER ==> DOOR
    HOME ==> DOOR
    DOOR ==> START
    START --> ADMIN & SMART & MEDIA & APPS
    SMART <-- "status + buttons" --> WATCH
    MEDIA --- DRIVE
    APPS --- DRIVE
    APPS --> GLUETUN
    ADMIN ~~~ WATCH ~~~ UPKEEP
    UPKEEP --> OUT

    classDef outside fill:#f5eed8,stroke:#704d2c,color:#704d2c,stroke-width:1px,stroke-dasharray: 4 3;
    classDef network fill:#d8f0f5,stroke:#40c4db,color:#1c5a66,stroke-width:1.5px;
    classDef guard fill:#e6defa,stroke:#5d4799,color:#3d2e63,stroke-width:1.5px;
    classDef service fill:#e1f0d2,stroke:#8bb862,color:#3c5424,stroke-width:1.5px;
    classDef upkeep fill:#f6e6b8,stroke:#c9a23d,color:#6b5420,stroke-width:1.5px;
    classDef vpn fill:#f9d9d4,stroke:#b8463a,color:#6e2219,stroke-width:2px;
    class AWAY,ROUTER,HOME,RSYNCNET,DUCKDNS,QUAD9,CSAPI,REST outside
    class WG,UFW,LOCK,CROWDSEC,F2B network
    class HARDEN,AIDE,AUDITD,ARCHAUDIT,NETWATCH,NETNOISE,HEALTH guard
    class START,SAMBA,COCKPIT,SSH,NAMES,HA,PANELS,JELLYFIN,IMMICH,IMMICHPARTS,SEERR,SONARR,RADARR,LIDARR,BAZARR,YOUTUBE,DRIVE service
    class PACMAN,CONTAINERS,ARRSITES,RESTIC,ETCKEEPER,DDNS upkeep
    class PROWLARR,QBIT,FLARE,PROTON,SITES vpn

    linkStyle 1 stroke:#b8463a,stroke-width:4px
    linkStyle 2 stroke:#b8463a,stroke-width:2px
    style DOOR fill:#f1fafc,stroke:#40c4db,color:#1c5a66
    style WATCH fill:#f6f3fd,stroke:#5d4799,color:#3d2e63
    style ADMIN fill:#f4faee,stroke:#8bb862,color:#3c5424
    style SMART fill:#f4faee,stroke:#8bb862,color:#3c5424
    style MEDIA fill:#f4faee,stroke:#8bb862,color:#3c5424
    style APPS fill:#f4faee,stroke:#8bb862,color:#3c5424
    style UPKEEP fill:#fdf8e8,stroke:#c9a23d,color:#6b5420
    style OUT fill:#fefae0,stroke:#704d2c,color:#704d2c
    style GLUETUN fill:#fdf1ef,stroke:#b8463a,color:#6e2219,stroke-width:3px
    style TUNNEL fill:#fdf1ef,stroke:#b8463a,color:#6e2219,stroke-width:3px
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
Est. Size  ~7.5 GB
Packages   38 (pacman)
```

Node is... minimal. Its entire job is to show the Server's dashboard on a dedicated screen - and it shares the same ufw firewall baseline as the other editions. It's theme is pretty cute though.

**First boot**

Boots into a plain KDE Plasma session. One manual, one-time step: open **Set Dashboard Page** and give it the Server's address (`http://khione-svr.local:8123`). From then on the dashboard opens by itself every time you sign in.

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
Est. Size  ~5 GB
Packages   52 (pacman)
```

ULW means Ultra-Lightweight. It uses Xfce instead of KDE Plasma, and otherwise comes as a pretty much blank slate.  Just the bare essentials like a file manager and browser.

**Featherweight**

Xfce, picom, and a short package list add up to a system that idles at under 1GB of RAM - plenty of headroom, or great for older systems.

**Still the Khione Treatment**

ULW still has a colour coded theme made to look as close to the KDE - based flavours as can be, keeping it both distinct and familiar.

<p align="center">
  <img width="1920" height="1080" alt="Khione ULW screenshot 2" src="./docs/images/ulw.png" />
</p>

---

<h2 align="center">Roadmap</h2>

1. Move the VPN address off DuckDNS and onto my own domain (e.g. with deSEC)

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

**Khione Welcome** opens the first time you sign in, with the first things to set up and a button for each. After that, press Alt + Space and open **Khione Hub**: every tool Khione adds to your edition, in one window.

---

<h2 align="center">Music Production Support</h2>

Linux and music production have historically not gotten along, especially in the PulseAudio days. DAW support isn't great and wine tends to fight back. Khione comes with Bitwig Studio, which runs natively on Linux, and takes care of the Windows-only plugins for you.

## Windows plugins in Bitwig

Open **Windows Plugins** from KRunner and drop a plugin's Windows installer on it. Its own installer opens, and when it's finished the plugin is there in Bitwig, even if Bitwig was already open. Zips and plain `.vst3`, `.clap` and `.dll` files work too.

Each plugin maker gets its own bottle in Bottles, so a broken installer or licence tool can't take the rest down with it, and removing a maker is one button. [yabridge](https://github.com/robbert-vdh/yabridge) connects the plugins to Bitwig. Khione builds a newer yabridge than the last release, which can hang in Bitwig, and moves to the next release by itself.

The [full guide](payload/editions/desktop/audio/music-production.md) covers how it fits together, removing plugins and what to do when something's wrong. On an installed system it's at `/usr/local/share/doc/khione/music-production.md`.

## Hatsune Miku in Bitwig

Open **Install Miku for Bitwig** from KRunner and choose the zip you got from SonicWire. It sets up the Japanese fonts and settings Crypton's installers need, then opens each installer in turn.

**Supported:**
- Piapro Studio VST
- Hatsune Miku V4X voicebank
- Hatsune Miku V4 English voicebank

> **Note:** Start her part at bar 2 or later. Piapro Studio needs a short run-up, so notes in the first two beats are silent.

Miku V6 and VOCALOID6 aren't included, because they don't work under Wine.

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

## Where are Khione's own tools?

All in **Khione Hub**. Press alt + space, type Khione and open it. Each tool is a button: setting up services, switching themes, adding Windows plugins, backing up and so on, depending on your edition.

## How do I update my programs?

Arch's own packages update by themselves every day. For everything else, press **Update Everything Now** in Khione Hub, or just type yay into the terminal. Very handy.

Once a week, Khione deletes the old downloads that updates leave behind, so they don't fill your disk.

## How do I get new programs?

Google "*program you need or problem to solve* Arch" and it will probably appear. If it's part of the main Arch repos you can do

```
sudo pacman -S *packageName*
```
and if it's part of the AUR you can do
```
yay -S *packageName*
```
to install it.

## Can I try it, or test a change, without a spare computer?

On an Arch or Khione PC, yes. This opens the **Khione Test Lab**, and adds it to KRunner:

```
python3 tools/test-lab.py
```

It shows the four editions side by side. Press Build to make an edition's ISO and install it in a virtual machine, click its picture to use it, and press Test to have every feature tried out for you. Each edition takes about 10 to 45 minutes to build and up to 30 GB of disk space. **Remove All** cleans everything up again.

To check a change in a few minutes, without virtual machines, run the quick tests. They install all four editions into a folder that pretends to be a computer, and use every window and dashboard page without a screen:

```
python3 -m unittest discover -s tools/tests
```

GitHub runs the same ones for every pull request and every change to main, and asks once a week whether everything Khione downloads is still there.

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
