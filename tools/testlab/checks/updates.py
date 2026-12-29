"""Khione Updates: an older install that somebody is using gets the last commit as an update.

All the other checks run after it, as if it had just been installed.
"""
import json
import time

from .. import PASSWORD, USER
from ..machine import AS_USER, quoted
from ..updates import LATER
from . import Wrong, check, wrong_if
from .desktop import opens

HOME = f"/home/{USER}"
SETTINGS = "/etc/khione/updates.conf"
AUTOSTART = f"{HOME}/.config/autostart/khione-welcome.desktop"
PROGRAM = "/usr/local/bin/khione-welcome"
# Two settings Khione brings, one it doesn't, and a document.
THEIRS = [f"{HOME}/.config/kitty/kitty.conf", "/etc/greetd/config.toml", "/etc/sysctl.d/98-mine.conf", f"{HOME}/Documents/letter.txt"]
# Types what somebody at a terminal would. sudo throws away whatever was typed before it asks.
TERMINAL = f"""
  folder="$(mktemp -d)" && mkfifo "$folder/keys" || exit
  script -qec {{line}} /dev/null <"$folder/keys" >"$folder/said" 2>&1 & going=$!
  exec 4>"$folder/keys"
  sleep 4; echo {PASSWORD} >&4; sleep 2; echo y >&4
  wait $going; code=$?
  tail -c 1500 "$folder/said"; exit $code
"""


def status(m):
    return json.loads(m.text("cat /var/lib/khione/update.json") or "{}")


def version(m):
    return m.text("sed -n 's/^VERSION=//p' /etc/khione/release 2>/dev/null")


def in_terminal(m, line, wanted):
    """Has them run a line that needs sudo, and looks at how the update went."""
    began = time.monotonic()
    code, said = m.as_user(TERMINAL.format(line=quoted(line)), 3600)
    now = status(m)
    if code or now.get("state") != wanted:
        m.save(f"cat {now.get('log') or '/dev/null'}", "update.log")
        raise Wrong(f"{now.get('why') or said[-600:]} (all of it: {m.folder}/update.log)")
    return round(time.monotonic() - began)


def from_release_page(m):
    return f'KHIONE_SITE={m.site.address} bash -c "$(curl -fsSL {m.site.address}/latest/download/get-khione-updates.sh)"'


def update(m):
    """The way that's right for the version it has: the line on the release page, or its own."""
    if version(m) and not m.run("test -x /usr/local/bin/khione-update")[0]:
        m.write("/usr/local/lib/khione/update-keys/test-lab.pub", m.site.key)
        m.write(SETTINGS, f"address={m.site.address}/now/{{version}}\n")
        took = in_terminal(m, "sudo khione-update apply", "done")
    else:
        took = in_terminal(m, f"sudo {from_release_page(m)}", "done")
        m.write(SETTINGS, f"address={m.site.address}/now/{{version}}\n")
    m.new = version(m)
    return took


def sums(m):
    return m.text(f"sha256sum {' '.join(THEIRS)}; stat -c '%U %a %n' {' '.join(THEIRS)}")


def still_theirs(m):
    if sums(m) != m.theirs:
        raise Wrong(f"It was:\n{m.theirs}\nand now it's:\n{sums(m)}")
    if m.run(f"test -e {AUTOSTART}")[0] == 0:
        raise Wrong(f"{AUTOSTART} was taken away, and came back")


@check("An update installs while somebody is using the computer", "update")
def installs(m):
    m.ok(f"""pkill -u {USER} -f khione-welcome; sleep 1; rm {AUTOSTART}
      runuser -u {USER} -- bash -c 'echo "# mine" >>{THEIRS[0]}; echo Dear all, >{THEIRS[3]}'
      echo "# mine" >>{THEIRS[1]}; echo "vm.swappiness = 10" >{THEIRS[2]}; echo "# mine" >>{PROGRAM}""")
    m.theirs, m.started = sums(m), m.text("systemctl show -p ActiveEnterTimestampMonotonic greetd; pgrep -u tester -o 'plasmashell|xfce4-panel'")
    before = version(m) or "one from before 4.0"
    took = update(m)
    return f"from {before} to {m.new}, in {took // 60} min {took % 60} s"


@check("What somebody changed or took away stays that way", "update")
def stays(m):
    still_theirs(m)
    now = status(m)
    if [each["path"] for each in now["replaced"]] != [PROGRAM]:
        raise Wrong(f"It says it replaced {now['replaced'] or 'nothing'}")
    if "# mine" not in m.text(f"tail -1 '{now['replaced'][0]['yours']}'"):
        raise Wrong("Their version of a replaced program isn't where it says")
    wrong_if(now["notes"], "It mentions")
    return f"{len(now['kept'])} settings have a newer version"


@check("Everything still runs, without a restart", "update")
def still_runs(m):
    if m.text("systemctl show -p ActiveEnterTimestampMonotonic greetd; pgrep -u tester -o 'plasmashell|xfce4-panel'") != m.started:
        raise Wrong("The desktop or the sign-in screen started again")
    failed = m.lines(f"systemctl --failed --no-legend --plain; {AS_USER} systemctl --user --failed --no-legend --plain")
    wrong_if((line.split()[0] for line in failed), "Failed")
    old = m.lines("systemctl show '*.service' '*.timer' '*.path' -p Id,NeedDaemonReload | awk -v RS= '/Reload=yes/ {print $1}'")
    wrong_if(old, "Changed, but systemd doesn't know")
    return " and ".join(status(m)["restart"])


@check("Khione Updates opens, also from its notification", "update")
def window(m):
    title = opens(m, "gtk-launch khione-updates")
    opens(m, "systemd-run --user --quiet --collect /usr/local/bin/khione-updates")
    m.run(f"pkill -u {USER} -f bin/khione-updates")
    return title


@check("There's a notification for the next version, once", "update")
def tells(m):
    m.write(SETTINGS, f"address={m.site.address}/later/{{version}}\n")
    told = f"{HOME}/.local/state/khione/updates.json"
    try:
        # Its timer may have looked since the sign-in, and once a day is enough for it.
        m.as_user(f"""systemctl --user stop khione-update-check.service; systemctl --user reset-failed khione-update-check.service
          sed -i 's/"noticed": [0-9]*/"noticed": 0/' {told}; systemctl --user start --no-block khione-update-check.service""")
        until = time.monotonic() + 30
        while f'"told": "{LATER}"' not in m.text(f"cat {told}"):
            if time.monotonic() > until:
                raise Wrong(m.as_user("journalctl --user -u khione-update-check -n 5 -o cat --no-pager")[1] or "Nothing came")
            time.sleep(1)
        time.sleep(1)
        m.screenshot("notification.png")
        m.as_user("systemctl --user stop khione-update-check.service")
        if m.as_user("timeout 20 khione-update notice")[0]:
            raise Wrong("It would come again")
        if m.as_user("systemctl --user is-active khione-update-check.timer")[1] != "active":
            raise Wrong("Its timer isn't on, so it only comes after the next sign-in")
    finally:
        m.write(SETTINGS, f"address={m.site.address}/now/{{version}}\n")
        m.as_user("khione-update")


@check("It can be undone, and done again", "update")
def undone(m):
    in_terminal(m, "sudo khione-update undo", "undone")
    if version(m) == m.new:
        raise Wrong("It still says it's the new one")
    still_theirs(m)
    failed = m.lines("systemctl --failed --no-legend --plain")
    wrong_if((line.split()[0] for line in failed), "Failed after going back")
    before, took = version(m), update(m)
    still_theirs(m)
    return f"back to {before}, and to {m.new} in {took // 60} min {took % 60} s"


@check("A power cut halfway loses nothing, and it can be finished after that", "update")
def power_cut(m):
    """What isn't on the disk yet is lost, which only really pulling the plug shows."""
    in_terminal(m, "sudo khione-update undo", "undone")
    line = from_release_page(m) if m.run("test -x /usr/local/bin/khione-update")[0] else "khione-update apply"
    m.ok(f"systemd-run --quiet --collect bash -c {quoted(line)}")
    until = time.monotonic() + 600
    # Step 3 is where it installs: fetching the update counts up to 1 as well.
    while (now := status(m)).get("step", 0) < 3 or now["part"] < 0.6 or now["state"] != "running":
        if time.monotonic() > until or now["state"] in ("done", "failed"):
            raise Wrong(f"It never got halfway: {now.get('why') or now['state']}")
        time.sleep(0.2)
    m.unplug()
    m.start()
    m.settle()
    m.sign_in()
    said = m.as_user("khione-update status")[1]
    if "stopped halfway" not in said:
        raise Wrong(f"It says: {said}")
    # Easy Effects' rnnoiserc has nothing in it anyway.
    wrong_if(m.lines("find /usr/local/bin /usr/local/lib/khione /var/lib/khione/before/files -type f -empty ! -name rnnoiserc"), "Nothing is left in")
    opens(m, "systemd-run --user --quiet --collect /usr/local/bin/khione-updates")
    m.run(f"pkill -u {USER} -f bin/khione-updates")
    took = update(m)
    still_theirs(m)
    return f"off at “{now['now']}”, and finished in {took // 60} min {took % 60} s"
