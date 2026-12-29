"""Installed properly: what's true of every edition before anyone signs in."""
import re

from .. import USER
from . import Wrong, check, wrong_if

BOTH_TIMES = ("start", "restart")
HOME_FOLDERS = {"Desktop", "Documents", "Downloads", "Music", "Pictures", "Projects", "Public", "Templates", "Videos",
                "Bitwig Studio"}  # Bitwig makes it the first time it opens


@check("Every app in the edition's list is installed", "start")
def apps(m):
    wanted = m.settings["OFFICIAL_PACKAGES"] + m.settings["AUR_PACKAGES"]
    # Some are groups, like plasma, which stand for everything in them.
    missing = m.lines(f"""
      wanted=({' '.join(wanted)})
      {{ comm -23 <(printf '%s\\n' "${{wanted[@]}}" | sort) <(pacman -Sg | sort); pacman -Sgq "${{wanted[@]}}" 2>/dev/null; }} | xargs pacman -T""")
    # The AUR's by their exact name: octopi-git also counts as octopi, and it's somebody else's.
    missing += set(m.settings["AUR_PACKAGES"]) - set(m.lines("pacman -Qq")) - set(missing)
    flatpaks = m.lines("flatpak list --system --app --columns=application")
    missing += [app for app in m.settings["FLATPAK_PACKAGES"] if app not in flatpaks]
    wrong_if(missing, "Missing")
    return f"{len(wanted) + len(m.settings['FLATPAK_PACKAGES'])} apps"


@check("No installed files are missing", "start")
def damaged(m):
    wrong_if(m.lines("pacman -Qkq 2>/dev/null"), "Missing")


@check("The firewall is on, and only lets in what it should", *BOTH_TIMES)
def firewall(m):
    status = m.text("ufw status verbose")
    if "Status: active" not in status:
        raise Wrong("It's off")
    if "deny (incoming)" not in status:
        raise Wrong("It lets everything in that no rule is about")
    wanted = set(m.settings["FIREWALL_RULES"] + m.settings["FIREWALL_RULES_LAN"])
    # 172.31 is the network the Server's download apps have among themselves.
    found = {line.split()[0] for line in m.lines("ufw status | sed '1,/^--/d'") if " 172.31." not in line}
    wrong_if(sorted(found - wanted), "It lets in more than the edition's list")
    wrong_if(sorted(wanted - found), "It doesn't let in")
    return f"{len(wanted)} openings" if wanted else "nothing gets in"


@check("It starts with the newest kernel, and a spare one is in the start menu", *BOTH_TIMES, only=("desktop", "ulw"))
def kernels(m):
    menu = m.lines(r"grep -oP '^\s*linux\s+\S*/\Kvmlinuz-\S+' /boot/grub/grub.cfg")
    if menu[:1] != ["vmlinuz-linux"] or "vmlinuz-linux-lts" not in menu:
        raise Wrong(f"The menu has {', '.join(menu)}")
    if "lts" in (running := m.text("uname -r")):
        raise Wrong(f"It started with {running}")
    return running


@check("Nothing failed while starting", *BOTH_TIMES)
def failed_services(m):
    wrong_if((line.split()[0] for line in m.lines("systemctl --failed --no-legend --plain")), "Failed")


@check("Every service the edition switches on is running", *BOTH_TIMES)
def services(m):
    wanted, problems = m.settings["SERVICES_ENABLE"], []
    shown = m.text(f"systemctl show {' '.join(wanted)} -p Type,ActiveState,Result,UnitFileState,ConditionResult,"
                   "ConditionTimestampMonotonic,LoadState")
    for name, block in zip(wanted, shown.split("\n\n"), strict=True):
        unit = dict(line.split("=", 1) for line in block.splitlines())
        skipped = unit.get("ConditionResult") == "no" and unit.get("ConditionTimestampMonotonic") != "0"
        if name == "bluetooth.service":  # it's started when an adapter turns up, and these machines have none
            skipped = m.run("test -d /sys/class/bluetooth")[0] != 0
        if unit["LoadState"] != "loaded" or unit["UnitFileState"] not in ("enabled", "static", "alias", "indirect"):
            problems.append(f"{name} isn't switched on")
        elif unit.get("Type") in ("oneshot", "exec"):  # they do one thing and end
            if unit["Result"] not in ("success", "exec-condition"):
                problems.append(f"{name} failed")
        elif unit["ActiveState"] != "active" and not skipped:
            problems.append(f"{name} is {unit['ActiveState']}")
    masked = m.settings["SERVICES_MASK"]
    if masked:
        states = m.lines(f"systemctl show {' '.join(masked)} -p LoadState --value")
        problems += [f"{name} should be blocked" for name, state in zip(masked, states, strict=True) if state != "masked"]
    wrong_if(problems, "Not right")
    return f"{len(wanted)} services"


@check("Website names go through Quad9, which blocks known malware", *BOTH_TIMES)
def dns(m):
    if "nameserver 9.9.9.9" not in m.text("cat /etc/resolv.conf"):
        raise Wrong("It uses the network's own")
    if m.run("getent hosts archlinux.org")[0]:
        raise Wrong("Names don't resolve at all")


@check("Computers at home are found by name", *BOTH_TIMES)
def names(m):
    if m.run("getent ahostsv4 $(uname -n).local")[0]:
        raise Wrong("Not even its own name.local")


@check("The kernel's hardening settings are in force", *BOTH_TIMES)
def hardening(m):
    wrong_if(m.lines(r"""
      grep -h '^[a-z]' /etc/sysctl.d/99-khione-hardening.conf | while IFS=' =' read -r name value; do
        now=$(sysctl -n "$name"); [[ $now == "$value" ]] || echo "$name is $now, not $value"
      done"""), "Not in force")


@check("Changes to important files are recorded, and that can't be switched off", *BOTH_TIMES)
def auditing(m):
    if "enabled 2" not in m.text("auditctl -s"):
        raise Wrong("The rules can be changed")
    rules = m.lines("auditctl -l")
    wanted = m.lines("grep -h '^-w' /etc/audit/rules.d/*khione*")
    wrong_if([rule for rule in wanted if rule not in rules], "Not recorded")
    if "aide" in m.settings["AUR_PACKAGES"] and m.run("systemctl is-enabled aidecheck.timer && test -s /var/lib/aide/aide.db.gz")[0]:
        raise Wrong("The daily check has no first picture of the files to compare with")
    return f"{len(rules)} rules"


@check("Five wrong passwords lock the account for a while", "start")
def lockout(m):
    m.run(f"faillock --user {USER} --reset")
    m.run(f"for i in 1 2; do printf 'wrong\\nwrong\\nwrong\\n' | runuser -u {USER} -- sudo -k -S true; done", 90)
    tries = len(m.lines(f"faillock --user {USER} | grep -w V"))
    m.run(f"faillock --user {USER} --reset")
    if tries < 5:
        raise Wrong(f"Only {tries} of 5 were counted")


@check("Updates install by themselves every day", "start")
def updates(m):
    for timer in ("khione-auto-update.timer", "khione-arch-audit-check.timer"):
        if m.text(f"systemctl is-active {timer}") != "active":
            raise Wrong(f"{timer} isn't on")


@check("Nothing is left over from the installer", "start")
def leftovers(m):
    found = [f"/etc/sudoers.d/{name}" for name in m.lines("ls /etc/sudoers.d") if "installer" in name]
    found += m.lines("grep -rl NOPASSWD /etc/sudoers /etc/sudoers.d | xargs -r grep -l '^[^#]*NOPASSWD'")
    found += m.lines("ls -d /opt/khione/.git /tmp/yay 2>/dev/null")
    if not m.site:  # an update fetches some too, and those are tidied up once a week
        found += m.lines(f"find /var/cache/pacman/pkg /home/{USER}/.cache/yay -name '*.pkg.tar.*' 2>/dev/null | head -5")
    found += m.lines(f"""pacman -Qdtq; pacman -Qq | grep -- '-debug$'
      ls -d /home/{USER}/{{.cache/{{go,go-build}},.cargo,.bun,go}} 2>/dev/null""")
    wrong_if(found, "Found")
    if m.text("systemctl is-active khione-tidy-packages.timer") != "active":
        raise Wrong("Old downloads won't be removed later on")
    return m.text("df -h --output=used / | tail -1") + " in use"


@check("The home folder has only the usual folders in sight", "start", "restart")
def home(m):
    wrong_if(sorted(set(m.lines(f"ls /home/{USER}")) - HOME_FOLDERS), "Also there")


@check("Everything in the home folder belongs to its user", "start")
def owner(m):
    wrong_if(m.lines(f"find /home/{USER} ! -user {USER} | head -20"), "Not theirs")


@check("The daily look at system files notices a stranger, and nothing much else on a new install", "start", only=("server",), new=True)
def file_check(m):
    stranger = "/usr/local/bin/khione-test-stranger"
    m.ok(f"touch {stranger}")
    # Its own daily look is at 5:00, and there can only be one at a time.
    report = m.lines("while pgrep -x aide >/dev/null; do sleep 2; done; aide --check", 1200)
    m.ok(f"rm {stranger}")
    changed = []
    for line in report:
        if line.startswith("Detailed information"):
            break
        if (found := re.match(r"[fdl][^:]*: (/.*)", line)):
            changed.append(found[1])
    if stranger not in changed:
        raise Wrong(f"It missed a new program. It said: {' '.join(report[:4])[:300]}")
    if len(changed) > 100:
        raise Wrong(f"It lists {len(changed)} changes, like {', '.join(changed[::len(changed) // 8])}")
    return f"{len(changed) - 1} other changes"
