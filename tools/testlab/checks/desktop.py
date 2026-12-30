"""Signed in: the desktop is complete and every Khione window opens."""
import json
import time
from collections import Counter

from ..machine import AS_USER, quoted
from . import Wrong, check, wrong_if

PLASMA = ("desktop", "server", "node")
SIGNED_IN = ("desktop", "restart")


def in_desktop(m, command, timeout=60):
    """Runs a command the way the desktop's own panel would."""
    return m.run(f"""
      pid=$(pgrep -u tester -o 'plasmashell|xfce4-panel') || exit 1
      mapfile -d '' -t settings </proc/$pid/environ
      exec runuser -u tester -- env -i "${{settings[@]}}" bash -c {quoted(command)}""", timeout)


def windows(m):
    """The titles of the open windows."""
    if m.edition in PLASMA:
        code, found = m.as_user("busctl --user --json=short call org.kde.KWin /WindowsRunner org.kde.krunner1 Match s ''")
        if code:
            raise Wrong(f"KWin doesn't answer: {found[-200:]}")
        # The ones that start with something else are desktops, and a window can be in there twice.
        return list({entry[0]: entry[1] for entry in json.loads(found)["data"][0] if entry[0].startswith("0_")}.values())
    return in_desktop(m, """
      for id in $(xprop -root _NET_CLIENT_LIST | sed 's/.*# //; s/,//g'); do
        xprop -id "$id" -notype _NET_WM_WINDOW_TYPE | grep -q 'DESKTOP\\|DOCK' || xprop -id "$id" -notype _NET_WM_NAME | cut -d'"' -f2
      done""")[1].splitlines()


def app_scopes(m):
    return set(m.as_user("systemctl --user list-units --type=scope --plain --no-legend | awk '{print $1}'")[1].split())


def start(m, command):
    """Starts something. Returns what close() needs."""
    scopes = app_scopes(m)
    m.as_user("rm -f /tmp/khione-opened; systemctl --user reset-failed khione-opened.scope 2>/dev/null; true")
    in_desktop(m, f"setsid systemd-run --user --scope --collect --unit=khione-opened -- {command} "
                  ">/tmp/khione-opened 2>&1 </dev/null &")
    return scopes


def close(m, scopes):
    """All of it at once: asked to stop, an Electron app sees its helpers go first and calls that a crash.
    Some move their main program to a scope of its own, so that one goes before the helpers."""
    own = " ".join(quoted(scope) for scope in app_scopes(m) - scopes - {"khione-opened.scope"})
    m.as_user(f"systemctl --user kill -s KILL {own} khione-opened.scope")


def opens(m, command, seconds=25, alone=False, named=""):
    """Starts something, waits for its window, closes it again. Returns the window's title.
    alone: a second window beside it is wrong. Some apps have a splash screen, Khione's own don't.
    named: waits until this is in the title. Some apps add the file's name a moment later."""
    def added():
        return list((Counter(windows(m)) - Counter(before)).elements())

    before, scopes = windows(m), start(m, command)
    until, new = time.monotonic() + seconds, []
    while not any(named in title for title in new) and time.monotonic() < until:
        time.sleep(1)
        new = added() or new
    time.sleep(4 if alone else 1)
    if alone:
        new = added() or new
    said = m.text("cat /tmp/khione-opened")
    close(m, scopes)
    if "Traceback" in said:
        raise Wrong(f"It crashed: {said.splitlines()[-1]}")
    if not new:
        raise Wrong(f"No window came up in {seconds} seconds. It said: {said[-300:] or 'nothing'}")
    until = time.monotonic() + 10
    while set(new) & set(windows(m)) - set(before) and time.monotonic() < until:
        time.sleep(0.5)
    if alone and len(new) > 1:
        raise Wrong(f"{len(new)} windows came up: {', '.join(new)}")
    return next((title for title in new if named in title), new[0])


@check("Signing in gets you a desktop", "desktop")
def signs_in(m):
    return f"after {m.signed_in_after:.0f} seconds"


@check("Khione Welcome opens by itself the first time", "desktop", new=True)
def welcome(m):
    until = time.monotonic() + 40
    while not any("Welcome to Khione" in title for title in windows(m)):
        if time.monotonic() > until:
            raise Wrong(f"Open windows: {', '.join(windows(m)) or 'none'}")
        time.sleep(2)
    m.run("pkill -u tester -f khione-welcome")


@check("It doesn't the second time", "restart")
def no_welcome(m):
    if any("Welcome to Khione" in title for title in windows(m)):
        raise Wrong("It opened again")


@check("No part of the desktop was left out or failed", *SIGNED_IN)
def session(m):
    log = m.as_user("journalctl --user -b --no-pager -o cat | grep 'deleted to break ordering cycle' | grep /start")[1]
    wrong_if({line.split("Job ")[1].split("/")[0] for line in log.splitlines()}, "Left out by a loop at sign-in")
    wrong_if((line.split()[0] for line in m.as_user("systemctl --user --failed --no-legend --plain")[1].splitlines()),
             "Failed")
    wanted = {"kwin_wayland", "plasmashell", "polkit-kde-auth", "org_kde_powerde", "kded6"} if m.edition in PLASMA else {
        "xfce4-session", "xfce4-panel", "xfwm4", "xfdesktop", "polkit-gnome-au", "picom", "nm-applet"}
    wanted |= {"pipewire", "pipewire-pulse", "wireplumber"}
    wrong_if(sorted(wanted - set(m.lines("ps -u tester -o comm="))), "Not running")


@check("No program has crashed", *SIGNED_IN)
def crashes(m):
    crashed = m.lines("coredumpctl -r info --no-pager 2>/dev/null | sed -n 's/^ *Command Line: //p'")
    # Audacity tries each plug-in in a program of its own, "--host", so that a bad one can only bring that down.
    wrong_if({line[:100] for line in crashed if not line.startswith("/usr/bin/audacity --host")}, "Crashed")


@check("Every widget and effect loaded", *SIGNED_IN, only=PLASMA)
def widgets(m):
    log = m.as_user("journalctl --user -b --no-pager -o cat")[1].splitlines()
    signs = ("is not installed", "Error loading QML", "error loading qml", "Cannot assign to non-existent",
             "Could not find requested component", "Package does not exist")
    wrong_if({line.strip()[:160] for line in log if any(sign in line for sign in signs)}, "Plasma says")
    enabled = m.as_user("kreadconfig6 --file kwinrc --group Plugins --key kwin4_effect_shapecornersEnabled; true")[1]
    loaded = m.as_user("busctl --user get-property org.kde.KWin /Effects org.kde.kwin.Effects loadedEffects")[1]
    if m.edition == "desktop":
        wrong_if([effect for effect in ("better_blur_dx", "kwin4_effect_shapecorners") if f'"{effect}"' not in loaded],
                 "Effects missing")
        script = m.as_user("busctl --user call org.kde.KWin /Scripting org.kde.kwin.Scripting isScriptLoaded s krohnkite")[1]
        if "true" not in script and m.as_user(
                "kreadconfig6 --file kwinrc --group Plugins --key krohnkiteEnabled")[1] == "true":
            raise Wrong("Krohnkite is switched on but didn't load")
    return "rounded corners on" if enabled == "true" else ""


@check("Khione Hub opens", "desktop")
def hub(m):
    return opens(m, "gtk-launch khione-hub")


@check("Every tool in Khione Hub opens", "desktop")
def hub_tools(m):
    problems, opened, titles = [], 0, {}
    for tool in m.tools:
        name = tool if isinstance(tool, str) else tool["label"]
        try:
            if isinstance(tool, str):
                title = opens(m, f"gtk-launch {tool}", alone=True)
                if title in titles:
                    raise Wrong(f"It opens the same window as {titles[title]}: {title}")
                titles[title] = tool
            elif "open" in tool:
                target = tool["open"]
                if m.run(f"curl -fsS -m 10 -o /dev/null {target}" if "://" in target else f"test -s {target}")[0]:
                    raise Wrong(f"{target} isn't there")
            elif "run" in tool:
                if in_desktop(m, f"command -v {tool['run'][0]}")[0]:
                    raise Wrong(f"{tool['run'][0]} isn't there")
            elif tool["job"][0] == "systemctl":
                manager = "systemctl --user" if "--user" in tool["job"] else "systemctl"
                if m.run(f"{AS_USER if '--user' in tool['job'] else ''}{manager} cat {tool['job'][-1]}")[0]:
                    raise Wrong(f"{tool['job'][-1]} isn't there")
            elif in_desktop(m, f"command -v {tool['job'][0]}")[0]:
                raise Wrong(f"{tool['job'][0]} isn't there")
            opened += 1
        except Wrong as found:
            problems.append(f"{name}: {found}")
    if problems:
        raise Wrong(" | ".join(problems))
    return f"{opened} tools"


@check("The file manager, terminal and browser open", "desktop")
def basics(m):
    files = "thunar" if m.edition == "ulw" else "org.kde.dolphin"
    return ", ".join(opens(m, f"gtk-launch {app}", 60) for app in (files, "kitty", "firefox"))
