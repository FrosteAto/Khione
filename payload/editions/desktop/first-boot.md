# Welcome to Khione Desktop

Setup has finished successfully.

## Updates & Notices

- Spotify (Spicetify Marketplace + startup-page), Discord (BetterDiscord), and Steam (AdwSteamGtk) now auto-apply the Catppuccin Mocha theme by default, and reapply themselves after each app's own updates — no manual setup needed for any of the three
- Spotify and Discord now restart themselves automatically the first time a theme applies, so it shows up without you needing to reopen either app
- Fixed a build failure in the Kara pager and several stale package names that could block installation

## Music Workflow

You can now easily produce music on Khione! Simply download the relevant windows installlers, place them in the correct folder, and watch as it automatically creates a new wine prefix with perfect compatibility for `FL Studio`, `Piapro Studio` and `Hatsune Miku V4X`!

Messing around has never been easier.

## Quick start

You may want to complete the following steps:

### Optional: tweak your theming

Spotify, Discord, and Steam all apply Catppuccin Mocha on their own —
nothing to set up. If you want to change it:

- **Spotify:** open Spicetify Marketplace from Spotify's menu any time to
  browse other themes/extensions. To have Spotify open to a specific view
  (e.g. Library) on launch, click your profile picture and choose
  **"Set startup page"**.
- **Steam:** press `Alt + Space`, search for **AdwSteamGtk**, and run it to
  pick a different color.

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
