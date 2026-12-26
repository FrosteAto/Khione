## Making music

**Bitwig Studio** is installed and ready to make music. To add a Windows VST plugin to it:

1. Press `Alt + Space`, type **Windows Plugins** and open it.
2. Drop the plugin's Windows installer on the window, and go through the installer that opens.

Bitwig finds the plugin by itself, even while it's open.

For **Hatsune Miku V4X** and Piapro Studio, open **Install Miku for Bitwig** instead and choose the zip you got from SonicWire.

The full guide is at `/usr/local/share/doc/khione/music-production.md`.

## Your Khione Server

Music, films and shows stream from the Jellyfin server on your Khione Server.

- **Music: Feishin.** Open it, choose **Jellyfin**, and enter `http://<server-ip>:8096` with your Jellyfin username and password. Then open **Settings → General → Theme** and pick **Khione Mocha** to match the rest of the desktop.
- **Films and shows: Jellyfin Desktop.** Open it and enter the same server address. It's already themed: it shows the server's own Khione Mocha theme.

Away from home, connect the VPN first and use `http://10.73.0.1:8096` instead. Both apps are pinned to the taskbar.

## Themes

**Khione Theme Switcher**, in KRunner, changes the whole desktop at once: colours, wallpaper, cursor and icons.

Discord, Steam and Jellyfin Desktop apply Catppuccin Mocha on their own. To change it:

- **Feishin:** pick **Khione Mocha** (or any other theme) in **Settings →
  General → Theme**.
- **Steam:** open the **Steam** menu → **Millennium** to pick a different
  theme. If a big Steam update ever brings back its default blue, re-run
  `python3 -I ~/.local/share/Steam/millennium/themes/khione-mocha/generate.py client`
  and restart Steam.

## Updates

Arch's packages update by themselves every day. Updates wait only when Arch has news you should read first. Apps from the AUR (Discord, Bitwig, Visual Studio Code and a few more) update only when you ask, so press **Update Everything Now** on the first page every week or two, or do it in a terminal:

```bash
sudo informant read
yay
```

The installer's logs are in `/var/log/khione/` and `/var/log/archinstall/install.log`.

## What's new

- **Khione Hub** has every tool Khione adds in one window. Press `Alt + Space` and type **Khione**.
- This window is new, and the theme switcher has one too, with a picture of each theme.
- Bitwig Studio is installed by default, and **Windows Plugins** adds your Windows VSTs to it.
- Feishin (music) replaced Spotify, and Jellyfin Desktop (films and shows) replaced Plex.
- Steam and Discord match the rest of the desktop from their first launch, and stay that way after updates.
