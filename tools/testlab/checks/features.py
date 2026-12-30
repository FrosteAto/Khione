"""Using the features that aren't only the Server's."""
import hashlib
import json
import re
import time

from .. import PASSWORD, USER
from ..installs import file_at
from ..machine import quoted
from . import Wrong, check, wrong_if
from .desktop import PLASMA, close, in_desktop, opens, start, windows

HOME = f"/home/{USER}"
# They need an account or a big download before they show a window.
# HP's scan app only says that there's no scanner, in a box without a title, which windows() can't see.
# Bluetooth's settings need an adapter.
NEEDS_MORE = {"steam", "unityhub", "protonvpn-app", "proton.vpn.app.gtk", "yad-settings", "hp-uiscan", "blueman-adapters",
              "octopi-notifier"}  # only an icon in the tray


@check("Sound plays", "features")
def sound(m):
    m.ok("head -c 200000 /dev/zero >/tmp/khione-quiet.raw")
    code, said = in_desktop(m, "pactl list short sinks | grep -v auto_null | grep -q . && "
                               "timeout 20 pw-cat -p --raw --rate 48000 --channels 2 /tmp/khione-quiet.raw")
    if code:
        raise Wrong(said[-200:] or "There's no sound output")


@check("Report a Problem says what's wrong, and not whose computer it is", "features")
def report(m):
    # Something to find, with everything in it that has to stay out.
    private = [USER, m.text("cat /etc/hostname"), "10.0.2.15", m.text("cat /sys/class/net/e*/address").splitlines()[0]]
    m.ok(f"systemd-cat -t khione-test -p err echo {quoted(' '.join(['it broke for', *private]))}; journalctl --sync")
    code, said = in_desktop(m, "khione-report --plain")
    if code or not said.startswith("== Khione ==\n" + m.edition):
        raise Wrong(said[-300:])
    if "khione-test: it broke for" not in said:
        raise Wrong("The error isn't in it")
    wrong_if([each for each in private if re.search(rf"\b{re.escape(each)}\b", said, re.I)], "It gives away")
    return f"{len(said):,} characters"


@check("The screen locks, and the password unlocks it", "features", only=PLASMA)
def lock(m):
    def locked():
        return "true" in m.as_user("busctl --user call org.freedesktop.ScreenSaver /ScreenSaver "
                                   "org.freedesktop.ScreenSaver GetActive")[1]

    def wait(state, seconds=20):
        until = time.monotonic() + seconds
        while locked() != state and time.monotonic() < until:
            time.sleep(1)
        return locked() == state
    m.ok("loginctl lock-sessions")
    if not wait(True):
        raise Wrong("It didn't lock")
    time.sleep(3)
    m.control(("send-key", {"keys": [{"type": "qcode", "data": "shift"}]}))  # brings up the password box
    time.sleep(1)
    m.type(PASSWORD)
    if wait(False, 10):
        return ""
    # Plasma ignores Enter until the password box has faded in all the way. A person would press it again.
    m.control(("send-key", {"keys": [{"type": "qcode", "data": "ret"}]}))
    if wait(False):
        return "at the second Enter"
    m.run("loginctl unlock-sessions")
    raise Wrong("The password didn't unlock it")


@check("Every theme can be put on, and the edition's own put back", "features", only=PLASMA)
def themes(m):
    profiles = json.loads(file_at(m.commit, "payload/common/theme-switcher/theme-profiles.json"))["profiles"]
    for theme in sorted(profiles, key=lambda theme: theme["id"] == m.edition):
        code, said = in_desktop(m, f"khione-theme-switcher --apply-id {theme['id']}", 180)
        if code:
            raise Wrong(f"{theme['name']}: {said[-300:]}")
        time.sleep(5)
        colours = m.as_user("kreadconfig6 --file kdeglobals --group General --key ColorScheme")[1]
        if colours != theme["colorScheme"]:
            raise Wrong(f"{theme['name']} has the colours of {colours}")
        wallpaper = m.lines(f"grep '^Image=' {HOME}/.config/plasma-org.kde.plasma.desktop-appletsrc")
        if not any(theme["wallpaper"] in line for line in wallpaper):
            raise Wrong(f"{theme['name']} has another wallpaper: {', '.join(wallpaper)}")
        if m.as_user("systemctl --user is-active plasma-plasmashell.service")[0]:
            raise Wrong(f"The panels were gone after putting on {theme['name']}")
    return f"{len(profiles)} themes"


@check("Put the Rei Wallpaper Back does", "features", only=("ulw",))
def rei(m):
    images = "xfconf-query -c xfce4-desktop -lv | grep last-image"
    in_desktop(m, "for p in $(xfconf-query -c xfce4-desktop -l | grep last-image); do "
                  "xfconf-query -c xfce4-desktop -p $p -s /usr/share/backgrounds/xfce/other.png; done")
    in_desktop(m, "rei-wallpaper --everywhere")
    found = in_desktop(m, images)[1].splitlines()
    screen = in_desktop(m, "xrandr --query | awk '/ connected/ {print $1}'")[1].split()[0]
    here = [line for line in found if f"monitor{screen}/" in line]
    wrong_if([line for line in here if "rei-wallpaper.jpg" not in line] or ([] if here else ["any"]), "Not back")
    return f"{len(here)} workspaces"


@check("The dashboard page opens after signing in", "features", "restart", only=("node",))
def dashboard(m):
    if not m.run(f"test -e {HOME}/.config/khione/dashboard-url")[0]:
        until = time.monotonic() + 40
        while not any("Khione test page" in title for title in windows(m)):
            if time.monotonic() > until:
                raise Wrong(f"Open windows: {', '.join(windows(m)) or 'none'}")
            time.sleep(2)
        return "it did"
    page = f"{HOME}/.cache/khione-test-page.html"
    m.as_user(f"mkdir -p {HOME}/.config/khione; echo '<title>Khione test page</title>' >{page}; "
              f"echo file://{page} >{HOME}/.config/khione/dashboard-url")
    return "set for the restart"


@check("Every app opens", "features")
def every_app(m):
    wanted = m.settings["OFFICIAL_PACKAGES"] + m.settings["AUR_PACKAGES"]
    entries = m.lines(f"""
      pacman -Qlq {' '.join(wanted)} 2>/dev/null | grep '^/usr/share/applications/[^/]*\\.desktop$' | sort -u |
        while read -r file; do
          grep -qiE '^(NoDisplay|Hidden|Terminal)=true' "$file" || basename "$file" .desktop
        done""")
    entries = [entry for entry in entries if entry not in NEEDS_MORE]
    m.run("pacman -Sy --noconfirm vulkan-swrast", 300)  # instead of the graphics card some apps insist on
    # After starting an app, gtk-launch calls it over D-Bus, and that can start File Roller a second time, as
    # a service without a window. Xfce's own launcher doesn't.
    launch = "exo-open /usr/share/applications/{}.desktop" if m.edition == "ulw" else "gtk-launch {}"
    problems, slow = [], []
    for entry in entries:
        for tries in (1, 2):
            try:
                opens(m, launch.format(entry), 60)
                break
            except Wrong as found:
                (slow if tries == 1 else problems).append(f"{entry}: {found}" if tries == 2 else entry)
            finally:
                m.run(f"pkill -KILL -u {USER} -f '^/tmp/.mount'")
    if problems:
        raise Wrong(" | ".join(problems))
    return f"{len(entries)} apps" + (f", but only at the second try: {', '.join(slow)}" if slow else "")


@check("FL Studio's newest version installs, opens and can be removed", "features", only=("desktop",))
def fl_studio(m):
    """With today's Wine, too: nothing in Khione says which version of either it should be."""
    file, song = f"{HOME}/Downloads/flstudio.exe", f"{HOME}/Documents/Image-Line/song.flp"
    code, said = m.as_user(f"curl -fsSLo {file} https://support.image-line.com/redirect/flstudio_win_installer", 1800)
    if code:
        raise Wrong(f"Its installer couldn't be downloaded: {said[-200:]}")
    code, said = in_desktop(m, f"khione-fl-studio {file} /S 2>&1", 1800)
    if code or "WARNING" in said:
        raise Wrong(said[-300:])

    def shown():
        """Also the windows that aren't in the taskbar, such as its complaints."""
        return [title for title in in_desktop(m, """
          for id in $(xprop -root _NET_CLIENT_LIST | sed 's/.*# //; s/,//g'); do
            xprop -id "$id" -notype WM_CLASS | grep -qi fl64.exe && xprop -id "$id" -notype _NET_WM_NAME | cut -sd'"' -f2
          done""")[1].splitlines() if title]
    scopes, until = start(m, "gtk-launch khione-fl-studio"), time.monotonic() + 120
    while not any(title.startswith("Welcome to FL Studio") for title in shown()) and time.monotonic() < until:
        time.sleep(2)
    time.sleep(10)
    titles = shown()
    m.screenshot("fl-studio.png")
    close(m, scopes)
    if not any(title.startswith("Welcome to FL Studio") for title in titles):
        raise Wrong(f"It didn't get as far as its welcome window. Its windows: {', '.join(titles) or 'none'}. See fl-studio.png")
    wrong_if([title for title in titles if not re.match(r"(Welcome to )?FL Studio", title)], "It opened with more than its own two windows")
    m.as_user(f"touch {song}")
    code, said = in_desktop(m, "khione-vst remove 'FL Studio' --yes")
    left = m.lines(f"ls -d {HOME}/.local/share/khione/fl-studio {HOME}/.local/share/applications/khione-fl-studio.desktop 2>/dev/null; pgrep -af '[.]exe'")
    if code or left:
        raise Wrong(f"It wasn't removed: {said[-200:]} {', '.join(left)}")
    if m.run(f"test -e {song}")[0]:
        raise Wrong("Removing it took the songs too")
    m.as_user(f"rm -rf {file} {HOME}/Documents/Image-Line")


@check("Krita has its own brushes, and Khione's", "features", only=("desktop",))
def krita(m):
    there = m.lines(f"cd {HOME}/.local/share/krita && ls; ls paintoppresets")
    wrong_if([name for name in ("KRITA_RESOURCE_VERSION", "Krita_4_Default_Resources.bundle",
                                "b)_Basic-2_Opacity_Copy.kpp") if name not in there], "Not there after opening it")


# What a double click on a file should open. The window's title has it, and the file's name.
OPENS_IN = {"desktop": {"txt": "Visual Studio Code", "md": "Visual Studio Code", "json": "Visual Studio Code",
                        "pdf": "Okular", "png": "Gwenview", "mp4": "mpv"},
            "ulw": {"txt": "Geany", "png": "Image Viewer"}}


@check("Files open in the right app, and Dolphin shows what's in them", "features", only=("desktop", "ulw"))
def files(m):
    folder, plasma = f"{HOME}/Documents/khione-test", m.edition in PLASMA
    # ULW has nothing to make a picture with, so it's an icon.
    code, said = m.as_user(f"""set -e; mkdir -p {folder}; cd {folder}
      echo '# Khione' | tee page.txt page.md >/dev/null; echo '{{}}' >page.json
      cp "$(find /usr/share/icons /usr/share/pixmaps -type f -name '*.png' -size +2k | head -1)" page.png
      {"ffmpeg -loglevel error -y -f lavfi -i testsrc=duration=5:size=640x360 page.mp4" if plasma else ":"}
      {"echo '%!PS /Helvetica findfont 72 scalefont setfont 72 400 moveto (Khione) show showpage' | ps2pdf - page.pdf" if plasma else ":"}""")
    if code:
        raise Wrong(f"The files for it couldn't be made: {said[-300:]}")
    problems = []
    for kind, app in OPENS_IN[m.edition].items():
        try:
            title = opens(m, f"{'kde-open' if plasma else 'exo-open'} {folder}/page.{kind}", 60, named=f"page.{kind}")
            # An app that can't open the file has a window too, but not with the file's name on it.
            if app not in title or f"page.{kind}" not in title:
                problems.append(f"{kind}: {title}")
        except Wrong as found:
            problems.append(f"{kind}: {found}")
    if plasma:
        scopes = start(m, f"dolphin {folder}")
        for kind in "mp4", "pdf":
            picture = hashlib.md5(f"file://{folder}/page.{kind}".encode()).hexdigest()
            if m.run(f"timeout 30 bash -c 'until ls {HOME}/.cache/thumbnails/*/{picture}.png; do sleep 1; done'", 60)[0]:
                problems.append(f"Dolphin shows no picture of the {kind}")
        close(m, scopes)
    m.as_user(f"rm -r {folder}")
    if problems:
        raise Wrong(" | ".join(problems))
    return f"{len(OPENS_IN[m.edition])} kinds"


@check("Something can be printed", "features", only=("desktop", "ulw"))
def printing(m):
    said = m.as_user("lpstat -r")[1]
    if "scheduler is running" not in said:
        raise Wrong(said)


@check("Feishin is in Khione Mocha without anyone choosing it", "features", only=("desktop",))
def feishin(m):
    said = m.as_user("journalctl --user -u khione-feishin-theme.service -o cat --no-pager")[1]
    if "Khione Mocha is on" not in said:
        raise Wrong(said[-300:] or "It wasn't chosen at the first sign-in")
    # The theme colours Feishin's parts by their names, which a new Feishin may have changed.
    gone = m.as_user(r"""names() { grep -ohaE 'fs-[a-z-]+-module-[a-z-]+' "$1" | sort -u; }
        comm -23 <(names ~/.config/feishin/Themes/khione-mocha.css) <(names /usr/lib/feishin/app.asar)""")[1].split()
    if gone:
        raise Wrong(f"Feishin has no {', '.join(gone)} any more, which khione-mocha.css colours")

    def mauve():
        """How many pixels have Mocha's main colour, or nearly: windows are very slightly see-through."""
        _, _, pixels = m.picture()
        matches = -1
        for channel, wanted in enumerate(bytes.fromhex("f7a6cb")):  # blue first
            near = bytes(abs(value - wanted) <= 4 for value in range(256))
            matches &= int.from_bytes(bytes(pixels[channel::4]).translate(near))
        return matches.bit_count()
    m.control(("send-key", {"keys": [{"type": "qcode", "data": "ctrl"}]}))  # the screen dims when nobody's there
    time.sleep(2)
    before, scopes = mauve(), start(m, "feishin")
    until = time.monotonic() + 60
    while mauve() < before + 2000 and time.monotonic() < until:  # a button
        time.sleep(2)
    after = mauve()
    m.screenshot("feishin.png")
    close(m, scopes)
    if after < before + 2000:
        raise Wrong("Its buttons aren't Mocha's mauve. See feishin.png")


@check("Discord sets itself up, comes back with BetterDiscord, and stays", "features", only=("desktop",))
def discord(m):
    m.as_user("rm -rf ~/.config/discord $XDG_RUNTIME_DIR/khione-discord-restarted")
    in_desktop(m, "setsid systemd-run --user --scope --collect --unit=khione-discord -- gtk-launch discord "
                  ">/dev/null 2>&1 </dev/null &")
    until = time.monotonic() + 120
    while m.as_user("journalctl --user -b -u betterdiscord-guard.service | grep -q 'Discord relaunched'")[0]:
        if time.monotonic() > until:
            raise Wrong("BetterDiscord's guard didn't restart it within 2 minutes")
        time.sleep(3)
    time.sleep(50)  # its launcher looks for a freeze after 30 seconds, and mustn't find one
    inside = "injected: yes" in m.as_user("betterdiscordctl status")[1]
    now = windows(m)
    m.as_user("pkill -KILL -f /.config/discord/; pkill -KILL -x firefox")  # it opens a page there too
    if not any(title.endswith("Discord") for title in now):
        raise Wrong(f"It isn't there. Open windows: {', '.join(now) or 'none'}")
    if not inside:
        raise Wrong("BetterDiscord isn't in it")


@check("The nightly update works", "features")
def update(m):
    m.run("systemctl start khione-auto-update.service", 1500)
    if m.text("systemctl show khione-auto-update.service -p Result --value") != "success":
        raise Wrong(m.text("journalctl -u khione-auto-update.service -b -n 5 -o cat --no-pager"))
    wrong_if((line.split()[0] for line in m.lines("pacman -Qu")), "Still old")


@check("The password works on a text console", "features")
def console(m):
    def press(*keys):
        m.control(("send-key", {"keys": [{"type": "qcode", "data": key} for key in keys]}))
    before = m.text("fgconsole")
    press("ctrl", "alt", "f3")
    time.sleep(3)
    m.type(USER)
    time.sleep(1.5)
    m.type(PASSWORD)
    sessions = f"loginctl list-sessions --no-legend | grep -w {USER} | grep -w tty3 | awk '{{print $1}}'"
    until = time.monotonic() + 20
    while not (session := m.text(sessions)) and time.monotonic() < until:
        time.sleep(0.5)
    m.run(f"loginctl terminate-session {session}; faillock --user {USER} --reset; chvt {before}")
    if not session:
        raise Wrong(m.text("journalctl -b -t login --no-pager -o cat | grep FAILED | tail -1") or "Nothing came of it")
