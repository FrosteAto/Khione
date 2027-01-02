## Server start page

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

Seven pages live in the sidebar: **Weather**, **Home** (what to wear, news, how the server and its services are doing), **Plants**, **Meals**, **Recipes**, **Security** (bans, changed files, blocked connections, update buttons) and **TODO**. They're installed already, but need two things from you:

1. **Open Set Up Home Assistant from KRunner.** It adds the weather, processor, memory and internet speed, and ends with two settings to change in Home Assistant itself.
2. **Install pyscript,** which Meals, Recipes and TODO run on. In Home Assistant: Settings → Marketplace → Discover → search "pyscript" → Install, then restart Home Assistant. Until then those pages say "Entity not found".

**Optional: your local news.** Home shows UK and Arch Linux headlines. Most local papers have an RSS feed too. Put its address in one file and it joins them:

```bash
sudo mkdir -p /etc/khione
echo "https://your-paper.example/rss" | sudo tee /etc/khione/local-news
```

## Films, shows and music

Open `http://<server-ip>:8096` and follow the setup wizard once: create your admin account, then add libraries.

Jellyfin runs as its own `jellyfin` user and can only read folders in the `media` group. For each library folder (for example a Samba share you made in Cockpit), run once:

```bash
sudo chgrp -R media /mnt/media
sudo chmod -R g+rX /mnt/media
sudo find /mnt/media -type d -exec chmod g+s {} +
```

Replace `/mnt/media` with your folder. Keep media out of `/home`: Jellyfin's sandbox can't see it.

Drives formatted exFAT or NTFS have no Unix groups, so skip the commands above for them. Mounted from `/etc/fstab` with default options, they're readable by every user, which is all Jellyfin needs. A drive mounted by clicking it in a file manager often isn't.

Once your libraries are in, add Khione's plugins: Trakt and MyAnimeList sync, Skip Intro buttons, and anime metadata. Open **Set Up Jellyfin Plugins** from KRunner and answer its questions. It takes about 10 minutes, most of it creating a MyAnimeList API app. Running it again is safe: it skips whatever is already done.

For hardware transcoding, open your profile icon → **Dashboard** → **Playback** → **Transcoding** (it's the admin Dashboard, not your own Settings → Playback; direct link: `http://<server-ip>:8096/web/#/dashboard/playback/transcoding`). Set **Hardware acceleration** to **Video Acceleration API (VAAPI)**, the VA-API device to `/dev/dri/renderD128`, tick the codecs under **Enable hardware decoding for**, and save. Khione installs the VA-API driver for your Intel or AMD GPU.

Jellyfin can't write into your media folders (its sandbox keeps them read-only), so leave "Save artwork into media folders" off in each library's settings.

The Khione Mocha theme is already applied. Keep **Settings → Display → Theme** on **Dark**: the theme is built on top of it. To add your own CSS, go to Dashboard → General → Custom CSS and put it *after* the `/* khione-theme:end */` line; anything between the khione-theme markers is replaced on the next update. The admin Dashboard itself keeps Jellyfin's default look, because Jellyfin 12 doesn't load custom CSS there.

Away from home, connect the VPN first. Jellyfin is LAN + VPN only, at `http://10.73.0.1:8096` over the tunnel.

## Downloads

Sonarr (shows), Radarr (films) and Lidarr (music) look out for what you add, Prowlarr searches torrent sites for it, and qBittorrent downloads it. Finished downloads are renamed and moved into your Jellyfin library folders, and Bazarr adds English subtitles. If your system drive is an SSD with 150 GB free and your media is on a hard drive, unfinished downloads stay on the SSD, which is much faster. Seerr lets anyone with a Jellyfin account ask for a show or film.

qBittorrent and Prowlarr reach the internet only through ProtonVPN. If the VPN drops, they stop until it's back, and your home address never shows. The Home dashboard shows the apps and the VPN: the VPN tile is green only when the tunnel is up and hides your address.

The apps stay off until you set them up. You need a paid ProtonVPN plan (for its P2P servers and port forwarding), and Jellyfin with its Shows, Films and Music libraries added. Then open **Set Up Downloads** from KRunner. It takes about 10 minutes, most of it downloading the apps, and asks for:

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

### Downloads that stall

Some torrents stop for good, because nobody has the rest of the files any more. Khione then has Sonarr, Radarr or Lidarr delete the download with its unfinished files, block that upload and search for another. It does so after 6 hours without receiving anything, or after 2 if nothing has arrived at all, and replaces up to 10 every half hour.

- **What doesn't count towards the time:** being queued, paused or without the VPN.
- **What it leaves alone:** complete downloads, everything in your library, and torrents you added yourself.
- **To see what it replaced:** `journalctl -u khione-stalled-downloads`. Blocked uploads are in the app under Activity → Blocklist, and you can remove one there to allow it again.
- **To switch it off:** `sudo systemctl disable --now khione-stalled-downloads.timer`

### Music that Lidarr won't import

Lidarr turns down a whole album when it isn't laid out the way it expects, and leaves it under Activity → Queue. Every half hour, Khione compares those with every edition of the album by title, length and track number, and has Lidarr import what fits.

- **What it can sort out:** another edition than expected, extra words in the titles, zip, rar and 7z files, one long file per disc with a cue sheet, and albums with a few songs missing.
- **If it isn't the album after all:** it blocks that upload, and Lidarr searches for another.
- **What it leaves alone:** songs you already have, unless yours are lossy and the new ones aren't. The downloads themselves stay as they are, and are deleted afterwards only if Lidarr is set to do that (Settings → Download Clients).
- **To see what it did:** `journalctl -u khione-failed-imports`. What it couldn't sort out stays in Lidarr's queue for you to import by hand.
- **To switch it off:** `sudo systemctl disable --now khione-failed-imports.timer`

### Music from YouTube

Off unless you say yes in Set Up Downloads, and only for "any quality" music, since YouTube has nothing lossless. Lidarr then has one more place to look, called **YouTube (last resort)**. It isn't in Prowlarr, because it only knows the albums Lidarr is missing.

- **When it's used:** Lidarr takes the YouTube version of an album only if a search finds nothing on your sites. Any copy from a site replaces it later.
- **Which songs it keeps:** it looks in YouTube Music's own catalogue first, for the right artist, title and length. Failing that, it searches everyone's videos: the artist's own channel first, then other people's uploads that name the artist in the title, then those that do in the description, then the rest. The first one whose sound is the artist's song (AcoustID knows it) is kept, so covers, remakes and other artists' songs of the same name are turned away. If AcoustID recognises none of them, the best one that names the artist is kept, if it's as long to within 5 seconds and doesn't say it's a cover or a concert. A cover that doesn't say so can get in that way: if a song sounds wrong, delete it in Lidarr.
- **Albums YouTube has only part of:** Lidarr refuses these, so Khione adds the songs that were found. It checks every 10 minutes, and waits its turn if Lidarr has a lot to import. The album still shows as missing the rest.
- **Speed:** one song at a time, about 60 an hour, so that YouTube doesn't block you. Wanted → Search All can line up days of work.
- **Your connection:** it uses your home connection, not the VPN, because YouTube often refuses VPN addresses. You only download, so no strangers see your address as they would with a torrent. YouTube's terms don't allow downloading, so whether to use it is up to you.

**Songs Lidarr has no album for** can come from YouTube too, from a list you make: `/var/lib/khione-youtube-songs/songs.json`. Give it a music folder that Jellyfin reads and Lidarr doesn't, and each song's YouTube ID (the part after `v=` in its address):

```json
{"folder": "/path/to/other-music",
 "songs": [{"video": "dQw4w9WgXcQ", "artist": "Rick Astley", "album": "Whenever You Need Somebody", "title": "Never Gonna Give You Up"}]}
```

Khione fetches one every 6 minutes. **YouTube songs**, on the start page, shows what it's fetching, what's waiting and what it couldn't get. Like the rest of that page it needs no login, so anybody on your home network can see it.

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

## Access from anywhere

The VPN is already running. To use it from outside your home:

1. On your router, give this server a fixed IP and forward **UDP port 51820** to it. Nothing else needs forwarding.
2. Open **Add VPN Device** from KRunner, once per phone or laptop. The first run also asks for an address: use a free [DuckDNS](https://www.duckdns.org) name, so your devices can still find home when your IP changes.
3. Connect with Wi-Fi off, then open `http://10.73.0.1:8123`.

Over the VPN the server is always `10.73.0.1`, with the same services as at home. Only traffic to the server uses the tunnel.

Lost a device? Delete its `[Peer]` block from `/etc/wireguard/wg0.conf`, then run `sudo systemctl restart wg-quick@wg0`.

## Off-site backup

Every night this server can send an encrypted copy of its settings, photos, Home Assistant, Jellyfin's database and your file shares to rsync.net, a paid service. Open **Set Up Off-Site Backup** from KRunner to connect it. Keep the password it shows at the end somewhere safe that isn't this server: without it, nobody can open the backups.

To leave a folder out, such as a big film collection, put an empty file called `.nobackup` in it.

Computers with Khione Desktop can back themselves up to this server, in `.local/share/khione-backups` in your home folder. Those go off-site too if you say so on that computer.

It keeps the last 7 days, 4 weeks and 6 months.

### Putting something back

Open **Restore From Backup** in Khione Hub. Choose the day, then what to put back: photos, Home Assistant, Jellyfin, the download apps, file sharing, the VPN, or the files in a shared folder. It can also open the backups as folders, to copy out a single file.

- Nothing is deleted. What was there is kept, and the last page says where it is.
- Of photos and shared files, only the missing ones come back. To get an older version of a file, look through the backups.
- Albums, faces and names are in Immich's own database. The last page says how to put that back in Immich.

**After a new install:** open **Set Up Off-Site Backup** with the same rsync.net account, and give it your backup password when it asks. Then open **Restore From Backup**.

## Updates

**Khione itself:** you get a notification when there's a new version. **Khione Updates**, in Khione Hub, shows what's new and installs it. The dashboard's **Home** and **Security** pages say so too. If the computer goes off halfway, open it again and it picks up where it stopped.

- Settings you've changed stay yours. If Khione has a newer version of one, the window names it and shows what's different.
- Khione's own programs and services are replaced. To change a service and keep it that way, use `sudo systemctl edit` and its name.
- What changed starts again, so Home Assistant or the download apps may be away for a minute. The server itself doesn't restart.
- **Undo the Update** puts Khione's files back as they were. Arch's packages stay new.
- The next morning, **AIDE** on the dashboard's Security page lists every file the update replaced. If that's all it lists, accept it there.
- To get new versions while they're still being tried, put `channel=early` in `/etc/khione/updates.conf`.

**Arch's packages** update by themselves every day, unless Arch has news you should read first. To read it and update right away, press **Update Everything Now** in Khione Hub. **Home Assistant** updates when you ask, and Immich and the download apps every night.

If something stopped working after Arch's last update, **Undo Arch's Update** in Khione Hub puts those packages back as they were. Arch's updates then wait a week.

A new kernel only starts working when the server restarts. The dashboard says so when there is one, and it can wait until it suits you.

## If something's wrong

- The start page shows which services are running, and Home Assistant's Security page shows what needs a look.
- **Report a Problem**, in Khione Hub, writes down what somebody needs to help you, and opens the page for it.
- Every setup tool can be opened again to change an answer. If one fails, its **Details** button shows what happened.
- The installer's logs are in `/var/log/khione/` and `/var/log/archinstall/install.log`.

## What's new

- **Khione Updates** brings new versions of Khione, so you don't have to install it again.
- **Khione Hub** has every tool Khione adds in one window, and can run the nightly jobs right away. Press `Alt + Space` and type **Khione**.
- The setup tools have proper windows now, and still work in a terminal over SSH.
- Off-site backup can reach rsync.net again. Before, it never connected.
- Lidarr can take an album from YouTube when none of your sites have it, if you say yes in **Set Up Downloads**.
- Music downloads that receive nothing for 6 hours are replaced with another copy.
- Lidarr finds artists whose names aren't in Latin letters, by searching for their other spellings too.
- A start page links to every service and shows which are running.
- The download apps (Sonarr, Radarr, Lidarr, Prowlarr, qBittorrent, Bazarr and Seerr) run behind a ProtonVPN kill switch.
- Jellyfin replaced Plex, themed to match the rest of Khione.
