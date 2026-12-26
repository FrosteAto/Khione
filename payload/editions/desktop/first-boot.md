# Welcome to Khione Desktop

Setup has finished successfully.

To open this page again later, press `Alt + Space` to open KRunner and type **Khione Welcome**.

## Updates & Notices

- Bitwig Studio is now installed by default, and Windows VST plugins have their own window: open **Windows Plugins** from KRunner. See "Music Workflow" below
- Replaced Spotify with Feishin (music) and Plex with Jellyfin Desktop (films and shows), both streaming from your Khione Server. See "Connect to your Khione Server" below
- Discord (BetterDiscord) now auto-applies the Catppuccin Mocha theme by default, and reapplies itself after Discord's own updates — no manual setup needed
- Discord now restarts itself automatically the first time a theme applies, so it shows up without you needing to reopen it
- Steam is now themed through Millennium instead of AdwSteamGtk: a flat Catppuccin Mocha theme (mauve accent, JetBrains Mono) covering the library, friends list, store and community pages, applied from the very first launch
- Fixed a build failure in the Kara pager and several stale package names that could block installation

## Music Workflow

**Bitwig Studio** is installed and ready to make music. To add a Windows VST plugin to it:

1. Press `Alt + Space`, type **Windows Plugins** and open it.
2. Drop the plugin's Windows installer on the window, and go through the installer that opens.
3. In Bitwig, open **Settings → Locations** and press **Rescan**.

For **Hatsune Miku V4X** and Piapro Studio, open **Install Miku for Bitwig** instead and choose the zip you got from SonicWire. For **FL Studio**, open **Set Up FL Studio + Miku**.

The full guide is at `/usr/local/share/doc/khione/music-production.md`.

## Quick start

You may want to complete the following steps:

### Connect to your Khione Server (music, films and shows)

Music, films and shows stream from the Jellyfin server on your Khione Server.

- **Music: Feishin.** Open it, choose **Jellyfin**, and enter `http://<server-ip>:8096` with your Jellyfin username and password. Then open **Settings → General → Theme** and pick **Khione Mocha** to match the rest of the desktop.
- **Films and shows: Jellyfin Desktop.** Open it and enter the same server address. It's already themed: it shows the server's own Khione Mocha theme.

Away from home, connect the VPN first and use `http://10.73.0.1:8096` instead. Both apps are pinned to the taskbar.

### Optional: tweak your theming

Discord, Steam and Jellyfin Desktop apply Catppuccin Mocha on their own —
nothing to set up. If you want to change it:

- **Feishin:** pick **Khione Mocha** (or any other theme) in **Settings →
  General → Theme**.
- **Steam:** open the **Steam** menu → **Millennium** to pick a different
  theme. If a big Steam update ever brings back its default blue, re-run
  `python3 -I ~/.local/share/Steam/millennium/themes/khione-mocha/generate.py client`
  and restart Steam.

### Update your packages

- Press `Ctrl + Alt + T` to open the terminal.
- Run updates with:

```bash
yay
```

- Review installation logs if needed:

```bash
ls -1 /var/log/khione/
cat /var/log/archinstall/install.log
```

Enjoy!
