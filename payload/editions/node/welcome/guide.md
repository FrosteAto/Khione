## Your dashboard

Open **Set Dashboard Page** from KRunner (`Alt + Space`) and give it the address to show. Firefox opens it every time you sign in. Open it again to change the page, or to turn it off.

If the page is on your Khione Server, use the server's address, like `http://khione-svr.local:8123` for Home Assistant.

## Updates

**Khione itself:** you get a notification when there's a new version. **Khione Updates**, in Khione Hub, shows what's new and installs it. If the computer goes off halfway, open it again and it picks up where it stopped.

- Settings you've changed stay yours. If Khione has a newer version of one, the window names it and shows what's different.
- Khione's own programs and services are replaced. To change a service and keep it that way, use `sudo systemctl edit` and its name.
- **Undo the Update** puts Khione's files back as they were. Arch's packages stay new.
- To get new versions while they're still being tried, put `channel=early` in `/etc/khione/updates.conf`.

**Arch's packages** update by themselves every day. Updates wait only when Arch has news you should read first. To read it and update right away, press **Update Everything Now** on the first page, or do it in a terminal:

```bash
sudo informant read
yay
```

If something stopped working after Arch's last update, **Undo Arch's Update** in Khione Hub puts those packages back as they were. Arch's updates then wait a week.

The installer's logs are in `/var/log/khione/` and `/var/log/archinstall/install.log`.

## What's new

- **Khione Updates** brings new versions of Khione, so you don't have to install it again.
- **Khione Hub** has every tool Khione adds in one window. Press `Alt + Space` and type **Khione**.
- **Set Dashboard Page** can turn the page off again, and try it out before you save it.
- The theme switcher has a window, with a picture of each theme.
