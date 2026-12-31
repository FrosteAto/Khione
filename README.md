<p align="center">
  <img width="400" height="389" alt="Screenshot_20260112_200906" src="./docs/images/KhioneLogov2.png" />
</p>

Khione is an Arch-based Linux distribution built to get a fully configured machine running with as little manual setup as possible. It is written to my exacting specifications, and mirrors what I use on the day to day, so I can immediately set up a new device with almost zero effort.

There are four editions to choose:

- **Desktop:** everything for daily use, from games and code to art and music
- **Server:** your own films, music, photos, files and smart home
- **Node:** a screen that always shows the Server's dashboard
- **Ultra-Lightweight (ULW):** just the basics, great for older PCs

---

<h2 align="center">Compatibility</h2>

Khione runs on ordinary 64-bit Intel and AMD PCs and laptops, old or new.

| | Desktop | Server | Node | ULW |
| --- | --- | --- | --- | --- |
| Minimum recommended RAM | 8 GB | 6 GB | 4 GB | 2 GB |
| RAM usage when idle | 1.1 GB | 3.3 GB | 1 GB | 0.8 GB |
| Recommended minimum disk space | 64 GB | 64 GB | 32 GB | 16 GB |
| Disk usage upon install | 25 GB | 18.5 GB | 7.5 GB | 5 GB |

The Server needs extra room for your films, shows, music and photos.

| | Works? | |
| --- | --- | --- |
| **AMD and Intel graphics** | Yes | Drivers are set up for you |
| **NVIDIA graphics** | Partly | Open-source nouveau driver only, which is slower in games |
| **UEFI and older BIOS** | Yes | |
| **Secure Boot** | No | Switch it off before you start |
| **ARM** (Raspberry Pi, Apple M-series) | No | |
| **Virtual machines** | Yes | |
| **Wi-Fi** | Mostly | Some older Broadcom cards need a network cable first, then `broadcom-wl-dkms` |
| **Windows games** | Mostly | Not the ones whose anti-cheat shuts out Linux |
| **Windows music plugins** | Mostly | See [Windows plugins in Bitwig](#windows-plugins-in-bitwig) |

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
Packages   102 (pacman)
```

Where it all began. After one too many rounds of distro-hopping and reinstalling everything from scratch, I scripted my way to a distro with EVERYTHING I need pre-installed - not a 'bloat is the enemy' minimal setup, though it's still light and efficient.

- **Gaming:** Steam, Wine and Proton. Nowadays, what more do you need?
- **Development:** Python, PHP, Node.js, Docker, Git and VS Code
- **Creative:** Krita, Blender, Kdenlive, OBS Studio, Audacity and Darktable
- **Media:** Feishin and Jellyfin Desktop, for what's on your Khione Server
- **Music production:** Bitwig Studio, with [Windows plugins and Hatsune Miku](#windows-plugins-in-bitwig), or [FL Studio](#fl-studio)
- **Looks:** KDE Plasma with several themes. Steam, Discord, Feishin and Jellyfin match in Catppuccin Mocha
- **Hardware:** printers, scanners and Wacom tablets work out of the box
- **Backups:** your files go to your Khione Server every day, encrypted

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
Packages   59 (pacman)
```

Using Arch Linux as a server is somewhat unconventional, but if you know what you're doing, it works just fine.

| | |
| --- | --- |
| **Start page** | Links to everything, and shows what's up: `http://khione-svr.local` |
| **Media** | Jellyfin for films, shows and music |
| **Photos** | Immich, for photos and videos |
| **Files** | Samba shares, with Cockpit to manage them and your disks |
| **Dashboard** | Home Assistant, with pages for weather, plants, meals, security and more |
| **Remote access** | WireGuard: scan a QR code to add your phone |
| **Backups** | restic, encrypted, to rsync.net every night, and a tool that puts things back |
| **Security** | ufw, fail2ban, CrowdSec, AIDE, auditd and Quad9 DNS |

Only your home network and your VPN can open its pages.

**Downloads**

1. **Ask** for something in Seerr.
2. **Sonarr** (shows), **Radarr** (films) and **Lidarr** (music) find it on the torrent sites you add to Prowlarr.
3. **qBittorrent** downloads it, only ever through ProtonVPN. If the VPN drops, so does its internet.
4. **Jellyfin** has it, renamed and with subtitles from Bazarr.

You need a paid ProtonVPN plan. **Set Up Downloads** in KRunner connects everything.

The [Server guide](payload/editions/server/welcome/guide.md) has the details on all of this.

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

> AppArmor is off on purpose: it broke boot on this GRUB + `linux-lts` setup.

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
Packages   39 (pacman)
```

Node is... minimal. Its entire job is to show the Server's dashboard on a dedicated screen. Its theme is pretty cute though.

- **Setup:** open **Set Dashboard Page** once and enter `http://khione-svr.local:8123`. After that it opens by itself when you sign in
- **Always on:** it never sleeps while plugged in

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
Packages   59 (pacman)
```

Xfce instead of KDE Plasma, a file manager, a browser, and otherwise pretty much a blank slate.

- **Featherweight:** idles at under 1 GB of RAM
- **Ready to connect:** Bluetooth and printers work out of the box
- **Still the Khione treatment:** a colour-coded theme as close to the KDE editions as can be

<p align="center">
  <img width="1920" height="1080" alt="Khione ULW screenshot 2" src="./docs/images/ulw.png" />
</p>

---

<h2 align="center">Roadmap</h2>

1. Move the VPN address off DuckDNS and onto my own domain (e.g. with deSEC)
2. Make it clearer in Khione Updates that an update is still going, and not stuck

---

<h2 align="center">Installation Guide</h2>

You need a USB stick and a working internet connection.

1. **Download** `Khione.iso` from the [Releases page](https://github.com/FrosteAto/Khione/releases). It has every edition.
2. **Write it to the USB** with USBImager, Balena Etcher or Rufus.
3. **Start the computer from the USB.** The installer opens by itself.
4. **Answer its questions:** your edition, where you are, your keyboard, which disk, your name and a password.
5. **Wait** while Khione is downloaded and installed.
6. **Restart** and take out the USB.

**Khione Welcome** opens the first time you sign in and shows you what to set up. After that, press Alt + Space and open **Khione Hub** for every tool Khione adds.

<details>
<summary>Commands, and what to do if something goes wrong</summary>

Check your download:

```bash
sha256sum <your-iso-file>.iso
```

Write the USB from a Linux terminal, which erases what's on it:

```bash
sudo dd if=<your-iso-file>.iso of=/dev/<usb-device> bs=4M status=progress oflag=sync
```

**There's a Khione on the computer already, and it's broken.** Choose **Reinstall and keep my files**. The home folders, passwords and Wi-Fi stay, and the programs you added yourself are listed in `~/.local/share/khione`.

**The installer's windows don't come up.** Choose **Install Khione (text mode)** in the USB's start menu.

**It stopped with an error.** Press Ctrl + Alt + F2 on the USB and sign in as `root`, without a password. The installed Khione has logs of its own.

```bash
less /root/.cache/calamares/session.log   # on the USB
ls -1 /var/log/khione/                    # on the installed Khione
```

</details>

---

<h2 align="center">Music Production Support</h2>

Linux and music production have historically not gotten along, especially in the PulseAudio days. Khione comes with Bitwig Studio, which runs natively, and takes care of the Windows-only plugins for you.

## Windows plugins in Bitwig

1. Open **Windows Plugins** from KRunner.
2. Drop the plugin's Windows installer on it. Zips and plain `.vst3`, `.clap` and `.dll` files work too.
3. Click through the plugin's own installer. The plugin then shows up in Bitwig.

The [full guide](payload/editions/desktop/audio/music-production.md) covers removing plugins, fixing problems and how [yabridge](https://github.com/robbert-vdh/yabridge) makes it work.

## Hatsune Miku in Bitwig

Open **Install Miku for Bitwig** from KRunner and choose the zip you got from SonicWire.

- **Works:** Piapro Studio VST, Hatsune Miku V4X and V4 English
- **Doesn't:** Miku V6 and VOCALOID6, because of Wine

> **Note:** Start her part at bar 2 or later. Notes in the first two beats are silent.

## FL Studio

Download FL Studio's Windows installer from [image-line.com](https://www.image-line.com/fl-studio/download), then open **Install FL Studio** from KRunner and choose it. It runs on Arch's own Wine, so there's no version to pick or keep up to date.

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

Press Alt + Space and type a program's name.

## Where are Khione's own tools?

All in **Khione Hub**. Press Alt + Space, type Khione and open it.

## How do I update?

- **Khione:** you get a notification when there's a new version. Press **Update Now** in Khione Updates. Your own settings stay, and you can undo it.
- **Arch's packages** update by themselves every day. If one breaks something, press **Undo Arch's Update** in Khione Hub.
- **Everything else:** press **Update Everything Now** in Khione Hub, or just type yay into the terminal. Very handy.

Still on 3.4.0 or 3.4.1? Paste this into a terminal, once:

```
sudo bash -c "$(curl -fsSL https://github.com/FrosteAto/Khione/releases/latest/download/get-khione-updates.sh)"
```

## How do I get new programs?

On Khione Desktop, open **Octopi**. It searches Arch and the AUR, and installs what you pick.

Or Google "*program you need or problem to solve* Arch" and it will probably appear. If it's part of the main Arch repos you can do

```
sudo pacman -S *packageName*
```
and if it's part of the AUR you can do
```
yay -S *packageName*
```
to install it.

## Something's broken. Where do I say so?

Open **Report a Problem** in Khione Hub. It writes down what helps to find the cause, without your names, addresses and passwords, and opens the page to post it on. Read it before you do.

## Can I try it, or test a change, without a spare computer?

On an Arch or Khione PC, yes. **Khione Test Lab** builds the four editions in virtual machines, for you to click around in or test automatically:

```
python3 tools/test-lab.py
```

A build takes 10 to 45 minutes and up to 30 GB of disk space.

The quick tests take a few minutes and no virtual machines. GitHub runs them on every change too:

```
python3 -m unittest discover -s tools/tests
```

---

<h2 align="center">Credit where credit is due</h2>

## Arch Linux

Obviously, this is built on top of Arch Linux. Thank you for every maintainer for their hard work!

`https://archlinux.org/`

## Calamares

The installer's windows are theirs. Thank you!

`https://calamares.codeberg.page/`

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
