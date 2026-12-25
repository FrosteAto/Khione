# Welcome to Khione Server

Setup has finished and services are configured.

To open this page again later, press `Alt + Space` to open KRunner and type **Khione Welcome**.

## Updates & Notices

- Added independent Kara package
- Added experimental theme switcher (Possibly defunct with KDE 6.7 theme update)
- Added KDE partition manager
- Added 7zip
- Added tools for NAS management: mdadm, samba, wsdd, cockpit, cockpit-file-sharing,smartmontools
- Added Home Assistant (containerised, port 8123) for smart-home control, now including the dashboard (weather, server stats, news) and the Meals rotation/weigh-in tracker
- Replaced Plex with Jellyfin (port 8096, LAN + VPN only) — free hardware transcoding, auto-updated from the official repos
- Jellyfin's web player is themed in Catppuccin Mocha with JetBrains Mono, to match Khione Desktop. It re-applies itself after every Jellyfin update
- Added the download apps (Sonarr, Radarr, Lidarr, Prowlarr, qBittorrent, Bazarr, Seerr), with downloads sent through ProtonVPN behind a kill switch. Run **Set Up Downloads** to start them
- The Docker apps, Immich included, now update every night at 04:00
- Added a start page (port 80, LAN + VPN only) that links to every service and shows which ones are up
- The download apps' pages are themed in Catppuccin Mocha too. The theme goes on again by itself after every update
- Torrent sites you add in Prowlarr now reach Sonarr, Radarr and Lidarr whenever they have something for them. Before, an app could turn a site down without telling you
- Lidarr now finds artists whose names aren't in Latin letters. It searches for their other spellings too (星街すいせい and Hoshimachi Suisei, for example), and understands how those uploads are named
- Lidarr can take an album from YouTube when none of your sites have it. It's off until you say yes in **Set Up Downloads**
- Music downloads that receive nothing for 6 hours are now replaced: Lidarr deletes the unfinished files, blocks that upload and searches for another

## Start page

Open `http://khione-svr.local` from any device at home, or `http://10.73.0.1` over the VPN. It links to everything on this page and needs no login. (Changed the server's name? Use that name with `.local` instead.)

Each service has a dot, checked every minute:

- **green:** it answers
- **red:** it doesn't. A service that has just started can take a minute to turn green
- **grey:** not known, because the last check is out of date

## Home Assistant

Home Assistant runs as a container. The very first start downloads its image, so give it a few minutes after boot, then open `http://<server-ip>:8123` and create your account (one time — it survives reinstalls if you keep `/var/lib/hass`).

- Zigbee: plug in the coordinator dongle, run `sudo systemctl restart home-assistant` so it picks up `/dev/zigbee` (a udev rule creates this automatically for the SONOFF ZBDongle-E and ZBDongle-P; for another dongle, add its line to `/etc/udev/rules.d/99-hass-zigbee.rules` first, as the notes in that file show), then enable the ZHA integration.
- To update HA: `sudo docker pull ghcr.io/home-assistant/home-assistant:stable && sudo systemctl restart home-assistant`

## Home Assistant dashboard

Seven custom pages live in the sidebar: **Weather**, **Home** (clothing
suggestion, RSS, server stats, disk/temp readouts, Jellyfin, Cockpit,
download apps and VPN status),
**Plants**, **Meals**, **Recipes**, **Security** (bans, AIDE/auditd status,
blocked-connection noise, update buttons), and **TODO** (post-it-style
cards). These are plain custom panels, not Lovelace dashboards — nothing
to install or configure for them beyond what the installer already did.

A handful of pieces can't be baked into the installer, but one KRunner
shortcut (Alt+Space, then type the name below) cuts most of the remaining
clicking down to one run:

1. **Run "Finish Home Assistant integrations" from KRunner.** It'll ask you
   to paste a long-lived access token — in HA, click your profile
   (bottom-left) → Security → Long-Lived Access Tokens → Create Token,
   paste it in. It then adds the Met.no, System Monitor, and Speedtest.net
   integrations for you. Two small things it can't reach (both under
   Settings → Entities, HA's entity-rename/enable is only a websocket
   call, not plain REST):
   - **Rename the new weather entity's Entity ID to `weather.home`** — it's
     added as something like `weather.forecast_home`, but the Weather panel
     and the clothing-recommendation sensor both expect the exact ID
     `weather.home`.
   - **Enable `sensor.system_monitor_processor_use` and
     `sensor.system_monitor_memory_usage`** (they're created disabled by
     default — gear icon → toggle "Enabled") — those exact entity IDs are
     what the Home panel expects.
2. **pyscript** (powers the Meals, Recipes, and TODO panels) — no shortcut
   for this one, it's a manual step inside HA's own UI: Settings →
   Marketplace → Discover → search "pyscript" → Install, then restart Home
   Assistant once more. Those panels will show "Entity not found"
   everywhere until this step is done.

   HA 2026.11 folded HACS into core as this built-in Marketplace — there's
   no separate HACS install or GitHub authorization step anymore. If
   you're on an older HA version, install [HACS](https://get.hacs.xyz)
   by hand first and get pyscript through that instead.
3. **Optional: add your local news.** Home shows UK and Arch Linux headlines. Most local
   papers have an RSS feed too; put its address in one file and it joins them:

   ```bash
   sudo mkdir -p /etc/khione
   echo "https://your-paper.example/rss" | sudo tee /etc/khione/local-news
   ```

## Jellyfin (films, shows and music)

Open `http://<server-ip>:8096` and follow the setup wizard once: create your admin account, then add libraries.

Jellyfin runs as its own `jellyfin` user and can only read folders in the `media` group. For each library folder (for example a Samba share you made in Cockpit), run once:

```bash
sudo chgrp -R media /mnt/media
sudo chmod -R g+rX /mnt/media
sudo find /mnt/media -type d -exec chmod g+s {} +
```

Replace `/mnt/media` with your folder. Keep media out of `/home`: Jellyfin's sandbox can't see it.

Drives formatted exFAT or NTFS have no Unix groups, so skip the commands above for them. Mounted from `/etc/fstab` with default options, they're readable by every user, which is all Jellyfin needs. A drive mounted by clicking it in a file manager often isn't.

Once your libraries are in, add Khione's plugins: Trakt and MyAnimeList sync, Skip Intro buttons, and anime metadata. Run **"Set Up Jellyfin Plugins"** from KRunner and answer its questions. It takes about 10 minutes, most of it creating a MyAnimeList API app. Running it again is safe: it skips whatever is already done.

For hardware transcoding, open your profile icon → **Dashboard** → **Playback** → **Transcoding** (it's the admin Dashboard, not your own Settings → Playback; direct link: `http://<server-ip>:8096/web/#/dashboard/playback/transcoding`). Set **Hardware acceleration** to **Video Acceleration API (VAAPI)**, the VA-API device to `/dev/dri/renderD128`, tick the codecs under **Enable hardware decoding for**, and save. Khione installs the VA-API driver for your Intel or AMD GPU.

Jellyfin can't write into your media folders (its sandbox keeps them read-only), so leave "Save artwork into media folders" off in each library's settings.

The Khione Mocha theme is already applied. Keep **Settings → Display → Theme** on **Dark**: the theme is built on top of it. To add your own CSS, go to Dashboard → General → Custom CSS and put it *after* the `/* khione-theme:end */` line; anything between the khione-theme markers is replaced on the next update. The admin Dashboard itself keeps Jellyfin's default look, because Jellyfin 12 doesn't load custom CSS there.

Away from home, connect the VPN first. Jellyfin is LAN + VPN only, at `http://10.73.0.1:8096` over the tunnel.

## Downloads (Sonarr, Radarr, Lidarr)

Sonarr (shows), Radarr (films) and Lidarr (music) look out for what you add, Prowlarr searches torrent sites for it, and qBittorrent downloads it. Finished downloads are renamed and moved into your Jellyfin library folders, and Bazarr adds English subtitles. If your system drive is an SSD with 150 GB free and your media is on a hard drive, unfinished downloads stay on the SSD, which is much faster. Seerr lets anyone with a Jellyfin account ask for a show or film.

qBittorrent and Prowlarr reach the internet only through ProtonVPN. If the VPN drops, they stop until it's back, and your home address never shows. The Home dashboard shows the apps and the VPN: the VPN tile is green only when the tunnel is up and hides your address.

The apps stay off until you set them up. You need a paid ProtonVPN plan (for its P2P servers and port forwarding), and Jellyfin with its Shows, Films and Music libraries added. Then run **"Set Up Downloads"** from KRunner. It takes about 10 minutes, most of it downloading the apps, and asks for:

- your Jellyfin admin sign-in
- which Jellyfin folder Sonarr, Radarr and Lidarr each fill. Downloads go to a `downloads` folder on the same drive, so finished ones move into the library at once
- a WireGuard key for the server, made on ProtonVPN's site: it tells you how (GNU/Linux, NAT-PMP (Port Forwarding) on, a P2P server)
- the countries to connect through (Netherlands, unless you name others)
- one username and password for every app's page
- Lidarr's music quality: lossless only, or anything now and lossless when it turns up
- what Lidarr looks for from each artist: everything they've done, or only the albums you have plus new releases
- whether Lidarr may use YouTube when your sites have nothing (see **Music from YouTube** below). This needs a free AcoustID key
- optionally, an OpenSubtitles.com account, for more subtitles

It checks that the VPN works and hides your address before it sets up anything else, and stops if it doesn't. Running it again is safe: it offers your earlier answers and changes only what you change.

Then:

1. **Add torrent sites in Prowlarr:** Indexers → Add Indexer. Public sites need no account. Give a site behind Cloudflare the `flaresolverr` tag. Each site goes to Sonarr, Radarr and Lidarr by itself, wherever it has their kind of thing. That can take 10 minutes, because the apps turn down a site whose newest uploads don't suit them, and Khione adds it for you.
2. **Optional: show Sonarr and Radarr what you already have,** so they don't download it again: Series → Library Import in Sonarr, and Movies → Library Import in Radarr. Lidarr adds the artists in your music folder by itself, which can take a few hours on a big library. Set Up Downloads asks whether it should look for everything those artists have done, or only the albums you already have plus new releases. If you pick everything, it downloads albums as they turn up on your sites. To search for all of them at once, use Wanted → Search All in Lidarr.

If Sonarr, Radarr or Lidarr can't find something, search for it in Prowlarr yourself (Search in its menu) and press the download button on a result. It goes to qBittorrent, and the right app imports it, or asks you what it is under Activity → Queue.

### Music downloads that stall

Some torrents stop for good, because nobody has the rest of the files any more. If a music download receives nothing for 6 hours, Khione has Lidarr delete it with its unfinished files, block that upload and search for another. It replaces up to 10 every half hour.

- **What doesn't count towards the 6 hours:** time spent queued, paused or without the VPN.
- **What it leaves alone:** complete downloads, everything in your library, and torrents you added yourself.
- **To see what it replaced:** `journalctl -u khione-stalled-music`. Blocked uploads are in Lidarr under Activity → Blocklist, and you can remove one there to allow it again.
- **To switch it off:** `sudo systemctl disable --now khione-stalled-music.timer`

### Music from YouTube

Off unless you say yes in Set Up Downloads, and only for "any quality" music, since YouTube has nothing lossless. Lidarr then has one more place to look, called **YouTube (last resort)**. It isn't in Prowlarr, because it only knows the albums Lidarr is missing.

- **When it's used:** Lidarr takes the YouTube version of an album only if a search finds nothing on your sites. Any copy from a site replaces it later.
- **Which songs it keeps:** it looks in YouTube Music's own catalogue first, for the right artist, title and length. Failing that, it searches everyone's videos and recognises each song by its sound (AcoustID), so covers and remakes are turned away. A song AcoustID doesn't know is kept only from the artist's own channel.
- **Albums YouTube has only part of:** Lidarr refuses these, so Khione adds the songs that were found. It checks every 10 minutes, and waits its turn if Lidarr has a lot to import. The album still shows as missing the rest.
- **Speed:** one song at a time, a few minutes an album, so that YouTube doesn't block you. Wanted → Search All can line up days of work.
- **Your connection:** it uses your home connection, not the VPN, because YouTube often refuses VPN addresses. You only download, so no strangers see your address as they would with a torrent. YouTube's terms don't allow downloading, so whether to use it is up to you.

To pick a YouTube version yourself, open an album in Lidarr and use Interactive Search. To switch it all off, run Set Up Downloads again and say no.

### Pages

From home or over the VPN (`10.73.0.1`):

| App | Address | For |
| --- | --- | --- |
| Seerr | `http://<server-ip>:5055` | asking for shows and films (sign in with Jellyfin) |
| Sonarr | `http://<server-ip>:8989` | shows |
| Radarr | `http://<server-ip>:7878` | films |
| Lidarr | `http://<server-ip>:8686` | music |
| Prowlarr | `http://<server-ip>:9696` | torrent sites |
| qBittorrent | `http://<server-ip>:8090` | downloads in progress |
| Bazarr | `http://<server-ip>:6767` | subtitles |

To give qBittorrent its own look back, untick **Tools → Options → WebUI → Use alternative WebUI**. It also keeps its own look in languages other than English.

A torrent whose file names use a character your drive can't store (exFAT refuses `:` and `?`, for example) shows an error in qBittorrent: remove it and pick another release.

## Access from anywhere (WireGuard VPN)

The VPN is already running. To use it from outside your home:

1. On your router, give this server a fixed IP and forward **UDP port 51820** to it. Nothing else needs forwarding.
2. Run **"Add VPN Device"** from KRunner, once per phone or laptop. The first run also asks for an address: use a free [DuckDNS](https://www.duckdns.org) name, so your devices can still find home when your IP changes.
3. Connect with Wi-Fi off, then open `http://10.73.0.1:8123`.

Over the VPN the server is always `10.73.0.1`, with the same services as at home. Only traffic to the server uses the tunnel.

Lost a device? Delete its `[Peer]` block from `/etc/wireguard/wg0.conf`, then run `sudo systemctl restart wg-quick@wg0`.

## Recommended checks

- Verify key services:

```bash
systemctl status jellyfin
systemctl status ufw
```

- Review installation logs if needed:

```bash
ls -1 /var/log/khione/
cat /var/log/archinstall/install.log
```

You're good to go.
