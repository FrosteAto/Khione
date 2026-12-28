# Music production on Khione

Khione comes with **Bitwig Studio**, which runs on Linux by itself. If you'd rather use **FL Studio**, there's [a button for that](#fl-studio). Many plugins (VSTs) are only made for Windows. The **Windows Plugins** window installs those and connects them to Bitwig.

## Add a Windows plugin

1. Download the plugin's Windows installer (64-bit, if there's a choice).
2. Press `Alt + Space`, type **Windows Plugins** and open it.
3. Drop the installer on the window, or press **Add Plugin…** and choose it. Zips and plain `.vst3`, `.clap` and `.dll` files work too.
4. Check the maker's name it suggests, and press **OK**.
5. The plugin's own installer opens. Go through it, and keep the folders it suggests.

That's all: Bitwig finds the plugin by itself, even while it's open.

The first plugin takes a few minutes longer, because Khione downloads the Wine it needs.

If a Linux version of the plugin exists, use that instead: it needs none of this.

## Hatsune Miku

You need the Hatsune Miku V4X Bundle for Windows from SonicWire. Leave it as the zip you downloaded.

1. Open **Install Miku for Bitwig** from KRunner and choose the zip.
2. Four installers open one after the other. Go through each one, and keep the folders they suggest.
3. In Bitwig, add **Piapro Studio VSTi** to an instrument track.

It needs about 17 GB of free space while it installs, and keeps 11 GB of it. Miku V6 and VOCALOID6 don't work under Wine.

**Her notes stay in Piapro Studio.** Write them in its window. Bitwig's own timeline stays empty, and pressing play in Bitwig plays both together.

**Start her at bar 2 or later.** Piapro Studio needs a short run-up before it can sing, so anything in the first two beats is silent.

## FL Studio

1. Download the Windows installer from image-line.com/fl-studio/download. It's about 1 GB, and you don't need an account for it.
2. Open **Install FL Studio** from Khione Hub or KRunner and choose the file.
3. Go through FL Studio's own installer, and keep the folders it suggests. It takes about ten minutes, and 4 GB.

After that, **FL Studio** is in the menu like any other program. It's a trial until you press **Unlock FL Studio** in it and sign in to your Image-Line account. In a trial you can save a song, but not open it again until you've unlocked it.

- **Your songs** are in `Documents/Image-Line`.
- **A newer version:** download its installer and do the same again. Your settings and songs stay.
- **Wine looks after itself.** FL Studio runs on Arch's own Wine, which comes with Arch's updates. If FL Studio stops working right after one, **Undo Arch's Update** in Khione Hub puts the old one back.
- **Adding a plugin to it:** add it in Windows Plugins and choose **FL Studio** as its maker. In FL Studio, open Options, then Manage plugins, and press **Find installed plugins**. A plugin you added for Bitwig isn't in FL Studio by itself.
- **Removing it:** choose **FL Studio** in Windows Plugins and press **Remove…**. Your songs stay.

## How it fits together

This is about the plugins for Bitwig. FL Studio has a Wine of its own.

- **Each maker gets its own bottle**, a small separate Windows made by the Bottles app and named `vst-<maker>`. A broken installer or licence tool can only break its own maker's plugins.
- **yabridge** makes a Linux copy of each plugin where Bitwig looks: `~/.vst/yabridge`, `~/.vst3/yabridge` and `~/.clap/yabridge`.
- **Each plugin runs on its own bottle's Wine.** For these bottles that's version 9.21, which Khione has been tested with. Don't change it in Bottles.
- **DXVK is on** in these bottles. Without it, many plugins make sound but their windows stay frozen.

Some makers have an app that downloads their plugins, such as Native Access. Add that app like a plugin. To open it again later, start it from the Bottles app, then press **Reconnect** in Windows Plugins.

## Remove a plugin

- **Everything from one maker:** choose the maker in Windows Plugins and press **Remove…**. This deletes its bottle, with any presets and licences in it.
- **One plugin:** open the maker's bottle in the Bottles app and use its uninstaller. Then press **Reconnect** in Windows Plugins.

## When something's wrong

- **The plugin isn't in Bitwig.** Check that it's listed in Windows Plugins, then start Bitwig again. If it isn't listed, press **Reconnect**. If it still isn't, its installer put it in an unusual folder or it's a 32-bit plugin, which doesn't work here.
- **The installer is closed and the window is still waiting.** Something it started is still running. Press **I've Finished Installing**.
- **The plugin's window is frozen but its sound works.** DXVK is off in that bottle. Add any plugin to the same maker again and Khione turns it on.
- **A fan spins up while a plugin's window is open.** DXVK keeps part of the processor busy while a plugin's window is on screen. Close the window when you don't need it.
- **Everything else.** Close Bitwig and start it from a terminal with `bitwig-studio` to see what the plugin says.

## The same from a terminal

```bash
khione-vst install surge ~/Downloads/surge-xt-setup.exe   # maker, then file
khione-vst list
khione-vst sync                                           # the Reconnect button
khione-vst remove surge
khione-vst-miku ~/Downloads/miku.zip
khione-fl-studio ~/Downloads/flstudio_win64.exe          # without a file, it opens FL Studio
```
