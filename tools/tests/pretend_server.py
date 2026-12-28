"""The Server's dashboard data, made the way the Server makes it: the real collectors, on a
machine whose programs give the answers written here, then read with the Home Assistant
settings and scripts Khione ships.

    with Server(BUSY) as server:
        server.run("khione-security")
        server.snapshot("security")["banned_ips"]
        states = sensors(server)
        states["sensor.khione_security"]["attributes"]["banned_ips"]
        meals = Pyscript("khione_meals.py", folder, states)
        meals.khione_meals_log_weight(kg=80)
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
DASHBOARD = REPO / "payload/editions/server/ha-dashboard"
COLLECTORS = DASHBOARD / "collectors"
BASIC = ("awk basename bash cat chmod cut date dirname echo find grep head mkdir mktemp mv python3 rm sed sleep sort sqlite3 "
         "tail tee touch tr uname wc xargs").split()
# What the scripts read and write, which here is all under the server's own folder.
PLACES = re.compile(r"(?<![\w./])(?=/(var/lib|var/log|etc|sys/class|sys/block|usr/local/bin|proc/mounts|home/\*/\.local)\b)")

# Each made-up program looks its arguments up in a list of what to say; a list may also
# give how to finish. Asked something else, it says so in `unknown`, which fails the test.
PROGRAM = """#!/usr/bin/python3 -I
import json, os, sys, time
root, name, args = os.path.dirname(os.path.dirname(os.path.abspath(sys.argv[0]))), os.path.basename(sys.argv[0]), sys.argv[1:]
said = json.load(open(root + "/says.json"))
line = " ".join([name, *args])
with open(root + "/calls", "a") as calls:
    calls.write(line + "\\n")
known = [key for key in said if line == key or key.endswith("*") and line.startswith(key[:-1])]
if not known:
    with open(root + "/unknown", "a") as unknown:
        unknown.write(line + "\\n")
    sys.exit(99)
says = said[max(known, key=len)]
text, code = says if isinstance(says, list) else (says, 0)
sys.stdout.write(text)
sys.exit(code)
"""
SOON, LATELY = int(time.time()) + 7 * 3600, int(time.time()) - 5 * 3600


def systemd_time(epoch):
    return time.strftime("%a %Y-%m-%d %H:%M:%S %Z", time.localtime(epoch)) + "\n"


def ban(ip, scenario):
    return {"id": 7, "scenario": scenario, "source": {"ip": ip, "scope": "Ip", "value": ip},
            "decisions": [{"duration": "3h59m", "scope": "Ip", "value": ip, "type": "ban"}]}


def blocked(ip, port, seconds_ago, proto="TCP"):
    to = f"SPT=40000 DPT={port} " if port else ""
    return json.dumps({"__REALTIME_TIMESTAMP": str((int(time.time()) - seconds_ago) * 10**6),
                       "MESSAGE": f"[UFW BLOCK] IN=enp5s0 OUT= SRC={ip} DST=192.168.1.10 LEN=40 PROTO={proto} {to}SYN URGP=0"})


def jail(name, *ips):
    return (f"Status for the jail: {name}\n|- Filter\n|  |- Currently failed:\t1\n|  `- Total failed:\t9\n`- Actions\n"
            f"   |- Currently banned:\t{len(ips)}\n   |- Total banned:\t12\n   `- Banned IP list:\t{' '.join(ips)}\n")


def firewall(refused, limited=0, over_ipv6=0):
    """What the firewall has counted since it started: at the end of its rules, by one of them, and over IPv6."""
    return {
        "iptables-save -c -t filter": (
            f"*filter\n:INPUT DROP [{refused}:99999]\n:FORWARD DROP [0:0]\n:OUTPUT ACCEPT [7000:99999]\n:ufw-user-limit - [0:0]\n"
            "[8000:99999] -A ufw-user-input -p tcp -m tcp --dport 22 -j ACCEPT\n"
            f"[{limited}:99] -A ufw-user-limit -j REJECT --reject-with icmp-port-unreachable\n"
            "[9000:99999] -A DOCKER ! -i docker0 -o docker0 -j DROP\nCOMMIT\n"),
        "ip6tables-save -c -t filter": f"*filter\n:INPUT DROP [{over_ipv6}:99]\n:FORWARD DROP [0:0]\n:OUTPUT ACCEPT [6:9]\nCOMMIT\n"}


RUNNING = {f"systemctl is-active --quiet {unit}.service": "" for unit in ("fail2ban", "crowdsec", "auditd")}
# A server where everything is happening at once.
BUSY = {
    "checkupdates": "linux 6.18.70-1 -> 6.18.71-1\nopenssl 3.6.0-1 -> 3.6.1-1\nvim 9.2-1 -> 9.3-1\n",
    "arch-audit --upgradable --json": json.dumps([
        {"packages": ["openssl", "lib32-openssl"], "severity": "High", "type": "multiple issues", "issues": ["CVE-2026-1111", "CVE-2026-2"]},
        {"packages": ["vim"], "severity": "Medium", "type": "arbitrary code execution", "issues": []},
        {"packages": ["curl"], "severity": "Low", "type": "information disclosure", "issues": ["CVE-2026-3"]}]),
    **RUNNING,
    "fail2ban-client status": "Status\n|- Number of jail:\t2\n`- Jail list:\tcockpit, sshd\n",
    "fail2ban-client status cockpit": jail("cockpit"),
    "fail2ban-client status sshd": jail("sshd", "203.0.113.7", "2001:db8::7"),
    "cscli decisions list -o json": json.dumps([ban("198.51.100.4", "crowdsecurity/ssh-bf"),
                                                ban("198.51.100.5", "crowdsecurity/CVE-2026-1")]),
    "systemctl list-unit-files aidecheck.service": "aidecheck.service static -\n",
    "systemctl show aidecheck.service -p ExecMainStatus --value": "5\n",
    "systemctl show aidecheck.service -p ExecMainExitTimestamp --value": systemd_time(LATELY),
    "systemctl show aidecheck.service -p ExecMainStartTimestamp --value": systemd_time(LATELY - 60),
    "journalctl -u aidecheck.service *": "AIDE found differences between database and filesystem!!\n\nf++++: /etc/new<b>\nf>..: /etc/passwd\n",
    "auditctl -s": "enabled 2\nfailure 1\npid 700\n",
    "ausearch -k khione_watch_extra --format text": "At 10:00:00 sam, acting as root, successfully opened-file /etc/sudoers\n",
    "ufw status numbered": "Status: active\n\n     To  Action  From\n[ 1] 22/tcp  ALLOW IN  Anywhere\n[ 2] 80/tcp  ALLOW IN  192.168.1.0/24\n",
    "who": "sam pts/0 2026-12-27 10:00\nsam tty1 2026-12-27 09:00\n",
    "systemctl list-unit-files aidecheck.timer": "aidecheck.timer enabled -\n",
    "systemctl show aidecheck.timer -p NextElapseUSecRealtime --value": systemd_time(SOON),
    "ss -H -tln": "LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\nLISTEN 0 128 *:8096 *:*\nLISTEN 0 128 [::]:443 [::]:*\n",
    "ss -H -tnp state established": (
        '0 0 192.168.1.10:22 192.168.1.20:50000 users:(("sshd",pid=1,fd=4))\n'          # someone at home, connecting
        '0 0 192.168.1.10:50001 151.101.1.1:443 users:(("pacman",pid=2,fd=4))\n'        # the web
        '0 0 127.0.0.1:50002 127.0.0.1:3333 users:(("node",pid=3,fd=4))\n'              # itself
        '0 0 192.168.1.10:50003 203.0.113.9:3333 users:(("miner",pid=4,fd=4))\n'        # that isn't
        '0 0 192.168.1.10:50004 203.0.113.9:3333 users:(("miner",pid=4,fd=5))\n'        # the same again
        '0 0 192.168.1.10:8096 9.9.9.10:60000 users:(("jellyfin",pid=5,fd=5))\n'        # someone outside, connecting
        '0 0 [2001:db8::1]:50005 [2001:db8::99]:4444\n'),                               # whose it is, ss can't tell
    "systemctl list-unit-files khione-auto-update.timer": "khione-auto-update.timer enabled -\n",
    "systemctl show khione-auto-update.timer -p LastTriggerUSec --value": systemd_time(LATELY),
    "systemctl show khione-auto-update.timer -p NextElapseUSecRealtime --value": systemd_time(SOON),
    "khione-update known": '{"version": "4.0.0", "new": "4.0.2", "restart": true}\n',
    "informant list --unread": "\x1b[1m0: Something <i>needs doing\x1b[0m by hand 2026-12-26\n\x1b[1m1: And another\x1b[0m\n",
    "journalctl -k -g UFW BLOCK *": "\n".join([
        blocked("192.168.1.1", 1900, 50, "UDP"), blocked("203.0.113.50", 22, 40), blocked("198.51.100.4", 22, 30),
        blocked("198.51.100.5", 8080, 25), blocked("203.0.113.51", 31337, 20), blocked("203.0.113.52", None, 10, "ICMP")]) + "\n",
    **firewall(1200, 30, 4),
    "findmnt -no SOURCE *": "/dev/sdb1\n",
    "lsblk -P -o NAME,TYPE -s /dev/sdb1": 'NAME="sdb1" TYPE="part"\nNAME="sdb" TYPE="disk"\n',
    "smartctl -H /dev/sdb": "=== START ===\nSMART overall-health self-assessment test result: PASSED\n",
}
# One that's just been installed.
QUIET = {
    **BUSY, "checkupdates": ["", 2], "arch-audit --upgradable --json": "[]\n",
    "fail2ban-client status sshd": jail("sshd"), "cscli decisions list -o json": "null\n",
    "systemctl show aidecheck.service -p ExecMainStatus --value": "0\n",
    "systemctl show aidecheck.service -p ExecMainExitTimestamp --value": "\n",
    "auditctl -s": "enabled 1\n", "ausearch -k khione_watch_extra --format text": ["<no matches>\n", 1], "who": "",
    "ss -H -tnp state established": "", "journalctl -k -g UFW BLOCK *": ["-- No entries --\n", 1],
    "systemctl show khione-auto-update.timer -p LastTriggerUSec --value": "\n", "informant list --unread": "",
    "khione-update known": '{"version": "4.0.0", "new": null, "restart": false}\n',
    "smartctl -H /dev/sdb": ["/dev/sdb: Unable to detect device type\nPlease specify device type with the -d option.\n", 1],
}
MOUNTS = "/dev/sda2 {0}/disks/one ext4 rw 0 0\nproc /proc proc rw 0 0\n/dev/sdb1 {0}/disks/the\\040second ext4 rw 0 0\n" \
         "/dev/sda2 {0}/disks/again ext4 rw 0 0\n/dev/sdz1 {0}/disks/gone ext4 rw 0 0\n"
HEAT = {"k10temp": [61000, 85500], "nvme": [41000], "drivetemp": [35000, 38000], "amdgpu": [99000]}


class Server:
    def __init__(self, says):
        self.root = Path(tempfile.mkdtemp(prefix="khione-server-"))
        self.says = dict(says)
        for folder in ("bin", "disks/one", "disks/the second", "disks/again", "proc", "etc/khione", "var/lib/hass", "var/lib/aide",
                       "var/lib/fail2ban", "usr/local/bin", "scripts", "sys/class/hwmon"):
            (self.root / folder).mkdir(parents=True)
        for program in BASIC:
            (self.root / "bin" / program).symlink_to(shutil.which(program))
        (self.root / "bin/program").write_text(PROGRAM)
        (self.root / "bin/program").chmod(0o755)
        (self.root / "proc/mounts").write_text(MOUNTS.format(self.root))
        (self.root / "etc/resolv.conf").write_text("nameserver 9.9.9.9\n")
        for n, (chip, readings) in enumerate(HEAT.items()):
            folder = self.root / f"sys/class/hwmon/hwmon{n}"
            folder.mkdir()
            (folder / "name").write_text(chip + "\n")
            for m, reading in enumerate(readings, 1):
                (folder / f"temp{m}_input").write_text(f"{reading}\n")
        self.copy(COLLECTORS / "khione-action-common.sh", "usr/local/bin")
        self.copy(COLLECTORS / "khione-publish", "usr/local/bin").chmod(0o755)
        (self.root / "bin/khione-publish").symlink_to("../usr/local/bin/khione-publish")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        shutil.rmtree(self.root)

    def copy(self, script, folder="scripts", instead=()):
        text = PLACES.sub(str(self.root), script if isinstance(script, str) else script.read_text())
        for old, new in dict(instead).items():
            text = text.replace(old, new)
        new = self.root / folder / (getattr(script, "name", "script"))
        new.write_text(text)
        return new

    def bans(self, *rows):
        with sqlite3.connect(self.root / "var/lib/fail2ban/fail2ban.sqlite3") as db:
            db.execute("CREATE TABLE IF NOT EXISTS bans(jail TEXT, ip TEXT, timeofban INTEGER)")
            db.executemany("INSERT INTO bans VALUES (?, ?, ?)", rows)
        db.close()

    def run(self, script, check=True, instead=()):
        """Runs one of the collectors, or a script given as a Path or as its text."""
        for program in {key.split()[0] for key in self.says}:
            if not (self.root / "bin" / program).is_symlink():
                (self.root / "bin" / program).symlink_to("program")
        (self.root / "says.json").write_text(json.dumps(self.says))
        copy = self.copy(COLLECTORS / script if isinstance(script, str) and "\n" not in script else script, instead=instead)
        first = copy.read_text().split("\n", 1)[0]
        out = subprocess.run([sys.executable if "python" in first else "bash", copy], capture_output=True, text=True,
                             env={"PATH": str(self.root / "bin"), "TMPDIR": str(self.root), "LC_ALL": "C.UTF-8",
                                  **({"TZ": os.environ["TZ"]} if "TZ" in os.environ else {})}, timeout=60)
        unknown = self.root / "unknown"
        assert not unknown.exists(), f"{copy.name} asked for something no answer is written for: {unknown.read_text()}"
        if check:
            assert out.returncode == 0 and not out.stderr, f"{copy.name} ended with {out.returncode}: {out.stderr}"
        return out

    def calls(self):
        calls = self.root / "calls"
        return calls.read_text().splitlines() if calls.exists() else []

    def snapshot(self, name, data=None):
        path = self.root / f"var/lib/hass/snapshots/{name}.json"
        if data is not None:
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(data))
        return json.loads(path.read_text())

    def press(self, name, age=0):
        """A dashboard button: Home Assistant makes this file."""
        trigger = self.root / f"var/lib/hass/triggers/{name}.trigger"
        trigger.parent.mkdir(exist_ok=True)
        trigger.touch()
        os.utime(trigger, (time.time() - age,) * 2)
        return trigger


# ---- Home Assistant ----

def settings():
    """configuration-snippet.yaml, read."""
    import yaml

    class Loader(yaml.SafeLoader):
        pass
    Loader.add_constructor("!include_dir_merge_named", lambda loader, node: {"folder": node.value})
    return yaml.load((DASHBOARD / "configuration-snippet.yaml").read_text(), Loader)


def template(text, states, **values):
    import jinja2
    world = jinja2.Environment(undefined=jinja2.StrictUndefined)
    world.filters["float"] = lambda v, default=None: default if v is None else float(v)
    world.filters["round"] = lambda v, places=0: round(float(v), places) if places else int(round(float(v), 0))
    return world.from_string(text).render(
        states=lambda name: states.get(name, {}).get("state", "unknown"),
        state_attr=lambda name, attribute: states.get(name, {}).get("attributes", {}).get(attribute), **values).strip()


def entity(kind, name):
    return f"{kind}.{re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')}"


def sensors(server, states=()):
    """What Home Assistant makes of the collectors' files. Nothing for a file that isn't there."""
    states = dict(states)
    for row in settings()["command_line"]:
        for kind, sensor in row.items():
            read = sensor["command"].startswith("cat ") and subprocess.run(
                ["bash", "-c", sensor["command"].replace("/config/", f"{server.root}/var/lib/hass/")], capture_output=True, text=True)
            if not read or read.returncode:
                states[entity(kind, sensor["name"])] = {"state": "unknown", "attributes": {"friendly_name": sensor["name"]}}
                continue
            data = json.loads(read.stdout)
            states[entity(kind, sensor["name"])] = {
                "state": template(sensor["value_template"], states, value_json=data),
                "attributes": {**{key: data[key] for key in sensor["json_attributes"] if key in data}, "friendly_name": sensor["name"]}}
    for group in settings()["template"]:
        for sensor in group["sensor"]:
            states[entity("sensor", sensor["name"])] = {
                "state": template(sensor["state"], states), "attributes": {"icon": template(sensor["icon"], states)}}
    return states


class Pyscript:
    """One of the scripts Home Assistant runs, with `folder` in place of /config."""

    def __init__(self, script, folder, states):
        self.states, self.errors, self.services, self.times = states, [], {}, {}

        def put(name, value, new_attributes=None):
            had = states.get(name, {}).get("attributes", {})
            states[name] = {"state": str(value), "attributes": json.loads(json.dumps(had if new_attributes is None else new_attributes))}

        def service(function):
            self.services[function.__name__] = function
            return function

        world = {"__name__": script, "service": service,
                 "state": SimpleNamespace(set=put, get=lambda name: states[name]["state"] if name in states else None),
                 "log": SimpleNamespace(error=lambda text, *values: self.errors.append(text % values if values else text)),
                 "time_trigger": lambda when: lambda function: self.times.setdefault(when, function)}
        exec(compile((DASHBOARD / script).read_text().replace('"/config/', f'"{folder}/'), script, "exec"), world)
        self.world = world

    def __getattr__(self, name):
        try:
            return self.world[name]
        except KeyError:
            raise AttributeError(name) from None
