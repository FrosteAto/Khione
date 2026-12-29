## Making music

**Bitwig Studio** is installed and ready to make music. To add a Windows VST plugin to it:

1. Press `Alt + Space`, type **Windows Plugins** and open it.
2. Drop the plugin's Windows installer on the window, and go through the installer that opens.

Bitwig finds the plugin by itself, even while it's open.

For **Hatsune Miku V4X** and Piapro Studio, open **Install Miku for Bitwig** instead and choose the zip you got from SonicWire.

For **FL Studio**, download its Windows installer from image-line.com, then open **Install FL Studio** and choose it.

The full guide is at `/usr/local/share/doc/khione/music-production.md`.

## Your Khione Server

Music, films and shows stream from the Jellyfin server on your Khione Server.

- **Music: Feishin.** Open it, choose **Jellyfin**, and enter `http://<server-ip>:8096` with your Jellyfin username and password. It's already in Khione Mocha, like the rest of the desktop.
- **Films and shows: Jellyfin Desktop.** Open it and enter the same server address. It's already themed: it shows the server's own Khione Mocha theme.

Away from home, connect the VPN first and use `http://10.73.0.1:8096` instead. Both apps are pinned to the taskbar.

## New programs

**Octopi**, in Khione Hub, finds, installs and removes programs. The bar at the top searches Arch. Press the green alien next to it to search the AUR instead. You don't need it for updates: see **Updates** below.

## Your phone

**KDE Connect** links a phone on your Wi-Fi: files, notifications, the clipboard and music controls. Install KDE Connect on the phone, then open **System Settings → KDE Connect** here and pair them.

## Backups

**Back Up This PC**, in Khione Hub, sends your home folder to your Khione Server every day, encrypted. It keeps the last 7 days, 4 weeks and 6 months.

- Keep the password it shows somewhere safe that isn't this PC. Without it, nobody can open the backup, you included.
- **Open My Backups** shows your files as they were on each day, as ordinary folders. Copy back what you need.
- Games from Steam and caches are left out, as they can be downloaded again. To leave out another folder, put an empty file called `.nobackup` in it.
- If the Server is off or you're away, it tries again every hour. You get a notification if that lasts longer than a week.

After a new install, open **Back Up This PC** again and give it the password from before. Your old backups are then there again.

## Themes

**Khione Theme Switcher**, in KRunner, changes the whole desktop at once: colours, wallpaper, cursor and icons.

Discord, Steam and Jellyfin Desktop apply Catppuccin Mocha on their own. To change it:

- **Feishin:** starts in **Khione Mocha**. Pick any other theme in **Settings →
  General → Theme**; yours is kept.
- **Steam:** open the **Steam** menu → **Millennium** to pick a different
  theme. If a big Steam update ever brings back its default blue, re-run
  `python3 -I ~/.local/share/Steam/millennium/themes/khione-mocha/generate.py client`
  and restart Steam.

## Updates

**Khione itself:** you get a notification when there's a new version. **Khione Updates**, in Khione Hub, shows what's new and installs it. If the computer goes off halfway, open it again and it picks up where it stopped.

- Settings you've changed stay yours. If Khione has a newer version of one, the window names it and shows what's different.
- Khione's own programs and services are replaced. To change a service and keep it that way, use `sudo systemctl edit` and its name.
- **Undo the Update** puts Khione's files back as they were. Arch's packages stay new: they have their own undo, below.
- To get new versions while they're still being tried, put `channel=early` in `/etc/khione/updates.conf`.

**Arch's packages** update by themselves every day. Updates wait only when Arch has news you should read first. Apps from the AUR (Discord, Bitwig, Visual Studio Code and a few more) update only when you ask, so press **Update Everything Now** on the first page every week or two, or do it in a terminal:

```bash
sudo informant read
yay
```

If something stopped working after Arch's last update, **Undo Arch's Update** in Khione Hub puts those packages back as they were. Arch's updates then wait a week.

If a new kernel doesn't start, there's a spare one: choose **Advanced options** in the start menu, and then the line with **linux-lts**.

The installer's logs are in `/var/log/khione/` and `/var/log/archinstall/install.log`.

## What's new

- **Khione Updates** brings new versions of Khione, so you don't have to install it again.
- **Khione Hub** has every tool Khione adds in one window. Press `Alt + Space` and type **Khione**.
- This window is new, and the theme switcher has one too, with a picture of each theme.
- Bitwig Studio is installed by default, and **Windows Plugins** adds your Windows VSTs to it.
- Feishin (music) replaced Spotify, and Jellyfin Desktop (films and shows) replaced Plex.
- Steam and Discord match the rest of the desktop from their first launch, and stay that way after updates.
