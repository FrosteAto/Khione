## Your dashboard

Open **Set Dashboard Page** from KRunner (`Alt + Space`) and give it the address to show. Firefox opens it every time you sign in. Open it again to change the page, or to turn it off.

If the page is on your Khione Server, use the server's address, like `http://khione-svr.local:8123` for Home Assistant.

## Updates

Arch's packages update by themselves every day. Updates wait only when Arch has news you should read first. To read it and update right away, press **Update Everything Now** on the first page, or do it in a terminal:

```bash
sudo informant read
yay
```

The installer's logs are in `/var/log/khione/` and `/var/log/archinstall/install.log`.

## What's new

- **Khione Hub** has every tool Khione adds in one window. Press `Alt + Space` and type **Khione**.
- **Set Dashboard Page** can turn the page off again, and try it out before you save it.
- The theme switcher has a window, with a picture of each theme.
