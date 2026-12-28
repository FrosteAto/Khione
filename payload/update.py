#!/usr/bin/python3 -I
"""Brings this computer to the Khione this file came with, from whichever version it has.

    update.py               update, or carry on with one that stopped halfway
    update.py --news-read   the same, now that somebody has read Arch's news
    update.py --again       put this version in place again, over itself
    update.py undo          put Khione's own files back as they were before the last one

khione-update fetches an update, checks it and starts this, as root. It isn't a list of changes
since the version before: install.sh puts all of Khione in place as it is now, and the scripts in
one-off do the few things that takes more than that for, each once on every computer.

What somebody changed is theirs. versions/<edition>.json says what each version put where, so a
setting that isn't what any of them put there stays as it is, and one that's been taken away or
switched off stays away. Khione's own programs are replaced whatever is in them.
"""
import argparse
import base64
import json
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "common/updates")]
import khione_update as ku

STATE = ku.STATE
BEFORE = STATE / "before"  # a copy of what the last update changed, for undoing it, and its plan
DONE = STATE / "one-off-done"
PACKAGES = STATE / "packages-before.json"
NEWER = STATE / "new-settings"  # Khione's own version of the settings somebody keeps theirs of
YOURS = STATE / "your-changes"  # what somebody had changed in Khione's programs
LOGS = Path("/var/log/khione")
PACMAN_LOCK = Path("/var/lib/pacman/db.lck")
ROOM = 3  # GB
PARTS = [0, 0.02, 0.35, 0.4, 0.92, 0.95]  # how far along it is when each begins, going by how long they take
STEPS = ["Checking that it can go ahead", "Updating Arch's own packages", "Keeping a copy of what's there now",
         "Installing Khione {}", "Putting your own settings back", "Restarting what changed"]

# What has to restart for a change to count, apart from services whose own files changed.
USED_BY = {
    "etc/docker/daemon.json": "docker.service", "etc/fail2ban/": "fail2ban.service", "etc/crowdsec/": "crowdsec.service",
    "etc/arr/": "arr.service", "etc/immich/": "immich.service", "etc/samba/": "smb.service",
    "var/lib/hass/configuration.yaml": "home-assistant.service", "var/lib/hass/pyscript/": "home-assistant.service",
    "var/lib/hass/themes/": "home-assistant.service", "etc/ssh/": "sshd.service",
}
# What an undo that stopped is finished with. A version without it loses it last.
UPDATES = ("usr/local/bin/khione-update", "usr/local/lib/khione/")
# These would end somebody's session, or everything in a container, for no reason of Khione's.
NOT_RESTARTED = {"greetd.service", "docker.service", "NetworkManager.service"}
# Read only when the computer starts, or somebody signs in.
AT_THE_START = re.compile(r"etc/(audit/|greetd/|pam\.d/|modules-load\.d/|environment$|nsswitch\.conf$)")
NEEDS_A_RESTART = re.compile(r"linux(-lts|-zen|-hardened)?|glibc|systemd|mesa|plasma-workspace|kwin|xfwm4|xorg-server")


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("what", nargs="?", choices=["undo"])
    parser.add_argument("--news-read", action="store_true")
    parser.add_argument("--again", action="store_true")
    parser.add_argument("--room", type=int, default=ROOM)
    parser.add_argument("--lock", type=int)  # khione-update has it already
    parser.add_argument("--arch-done", action="store_true")  # see Update.go_on
    asked = parser.parse_args()
    if os.geteuid():
        sys.exit("This changes the system, so it needs sudo.")
    os.umask(0o022)
    release = ku.read_release()
    if not release:
        sys.exit("/etc/khione/release doesn't say which Khione this is. The release page on GitHub has the line to "
                 "paste in a terminal that sets it up.")
    STATE.mkdir(mode=0o755, exist_ok=True)
    try:
        lock = ku.hold(asked.lock)
    except ku.Refused as why:
        sys.exit(str(why))
    with lock:
        for left in STATE.glob(f".{ku.STATUS.name}.*"):
            left.unlink()  # from when the computer went off while it was being written
        for each in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(each, stopped)
        if not asked.what and not asked.again and release["VERSION"] == (HERE / "VERSION").read_text().strip():
            print(f"This is Khione {release['VERSION']} already.")
            return 0
        if why := nobody(release["KHIONE_USER"]):
            ku.write(ku.STATUS, json.dumps({"state": "failed", "why": why, "began": time.time_ns(), "version": None, "undo": ku.can_undo()}))
            sys.exit(why)
        work = Update(release, asked, lock)
        try:
            work.undo() if asked.what else work.update()
        except News:
            return 3
        except (ku.Refused, OSError, subprocess.SubprocessError, ValueError, KeyError) as wrong:
            if not isinstance(wrong, ku.Refused):
                work.log(traceback.format_exc())
            ku.write(ku.STATUS, json.dumps(work.status | {"state": "failed", "why": str(wrong)}))
            print(wrong, file=sys.stderr)
            return 1
    return 0


def nobody(user):
    """What's wrong if whoever Khione was set up for isn't here."""
    try:
        home = pwd.getpwnam(user).pw_dir
    except KeyError:
        return f"Khione was set up for {user}, but {user} has no account here any more. {ku.RELEASE} says whose settings are Khione's."
    return "" if os.path.isdir(home) else f"{home} isn't there. Khione's settings are in it, so it's needed for this."


def stopped(number, _frame):
    raise ku.Refused(f"It was stopped halfway ({signal.Signals(number).name}).")


class News(Exception):
    """Arch wants something read first."""


class Files:
    """Files by their path in the lists, which starts with ~ for the home folder. Somebody can have
    any folder of theirs lead somewhere else, so in there this does everything as them, not as root. So
    can a program in a container, and where one did, there's nothing there and nothing gets written."""
    CONTAINERS = re.compile(r"(var/lib/hass|var/lib/arr/[^/]+)/")

    def __init__(self, user):
        self.user = pwd.getpwnam(user)

    def real(self, path):
        return Path(self.user.pw_dir, path[2:]) if path.startswith("~/") else Path("/", path)

    def _led_away(self, path):
        """Whether a folder inside a container's own is a link."""
        its = self.CONTAINERS.match(path)
        return its and any(Path("/", folder).is_symlink() for folder in Path(path).parents if len(str(folder)) > len(its[1]))

    def _do(self, path, act, *given):
        if self._led_away(path):
            return None
        return self._as_them(act, self.real(path), *given) if path.startswith("~/") else act(self.real(path), *given)

    def _as_them(self, act, *given):
        reading, writing = os.pipe()
        child = os.fork()
        if not child:
            code = 1
            try:
                os.close(reading)
                os.initgroups(self.user.pw_name, self.user.pw_gid)
                os.setgid(self.user.pw_gid)
                os.setuid(self.user.pw_uid)
                found = act(*given)
                with os.fdopen(writing, "w") as answer:
                    json.dump(found and {**found, "content": base64.b64encode(found["content"]).decode()}, answer)
                code = 0
            except BaseException as wrong:
                print(f"{given[0]}: {wrong}", file=sys.stderr, flush=True)
            finally:
                os._exit(code)
        os.close(writing)
        with os.fdopen(reading) as answer:
            text = answer.read()
        if os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]):
            raise OSError(f"{given[0]} couldn't be read or written")
        found = json.loads(text)
        return found and {**found, "content": base64.b64decode(found["content"])}

    def read(self, path):
        """What's there: a link or a file. None if there's nothing."""
        return self._do(path, _read)

    def write(self, path, found):
        self._do(path, _write, found)

    def remove(self, path):
        self._do(path, _remove)

    def tidy(self, path):
        """What was going to be put there when it stopped."""
        self._do(path, _tidy)


def _read(real):
    try:
        about = real.lstat()
        if stat.S_ISLNK(about.st_mode):
            content = os.readlink(real).encode()
        elif stat.S_ISREG(about.st_mode):
            content = real.read_bytes()
        else:
            return None
    except (FileNotFoundError, NotADirectoryError):
        return None
    return {"link": stat.S_ISLNK(about.st_mode), "content": content, "mode": stat.S_IMODE(about.st_mode),
            "owner": [about.st_uid, about.st_gid], "time": about.st_mtime_ns}


def _new(real):
    """What a file is called until it's all there. install_whole in common.sh does the same."""
    return real.with_name(f".{real.name}.khione-new")


def _write(real, found):
    """In one go, so there's never half a file."""
    real.parent.mkdir(parents=True, exist_ok=True)
    new = _new(real)
    new.unlink(missing_ok=True)
    if found["link"]:
        new.symlink_to(found["content"].decode())
    else:
        handle = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(handle, "wb") as f:
            f.write(found["content"])
            if real.exists():
                f.flush()
                os.fsync(f.fileno())  # or a power cut could leave an empty one in place of what was there
    if not os.geteuid():
        os.chown(new, *found["owner"], follow_symlinks=False)
    if not found["link"]:
        os.chmod(new, found["mode"])
        os.utime(new, ns=(found["time"], found["time"]))
    os.replace(new, real)


def _remove(real):
    try:
        real.unlink()
    except (FileNotFoundError, NotADirectoryError):
        pass


def _tidy(real):
    _remove(_new(real))


def discard(folder):
    """All of it at once, so there's never a part of it left that looks whole."""
    gone = folder.with_name(f"{folder.name}.gone")
    shutil.rmtree(gone, ignore_errors=True)
    if folder.exists():
        folder.rename(gone)
        shutil.rmtree(gone, ignore_errors=True)


def same(one, other):
    return bool(one) == bool(other) and (not one or (one["link"], one["content"]) == (other["link"], other["content"]))


class Update:
    def __init__(self, release, asked, lock):
        self.asked, self.lock = asked, lock
        self.version, self.edition, self.user = release["VERSION"], release["EDITION"], release["KHIONE_USER"]
        self.to = (HERE / "VERSION").read_text().strip()
        self.files = Files(self.user)
        self.notes, self.steps, self.last_words = [], [step.format(self.to) for step in STEPS], []
        self.appeared = set()  # files that weren't there before
        self.sections = 0
        self.status = {"state": "running", "began": time.time_ns(), "version": self.to, "from": self.version, "steps": self.steps,
                       "step": 0, "now": "", "undo": ku.can_undo()}
        LOGS.mkdir(parents=True, exist_ok=True)
        if asked.arch_done:
            self.status = json.loads(ku.STATUS.read_text())
        else:
            name = f"{'undo' if asked.what else 'update'}-{self.to}-{time.strftime('%Y-%m-%d_%H-%M-%S')}.log"
            self.status["log"] = str(LOGS / name)
        self.logged = open(self.status["log"], "a", buffering=1)

    # ---- telling how it goes ----

    def say(self, **changes):
        self.status |= changes
        self.note(ku.STATUS, json.dumps(self.status))

    def note(self, path, text, mode=0o644):
        """Something that counts on what was done before it, which has to be on the disk first. What's
        written is only in memory for up to half a minute, and files are empty if the power goes then."""
        self.wait_for_disk()
        ku.write(path, text, mode)

    def wait_for_disk(self):
        subprocess.run(["sync", "-f", "/", "/var", self.files.user.pw_dir], check=True)

    def step(self, number):
        self.log(f"\n==== {self.steps[number]} ====")
        self.say(step=number, now="", part=number / len(self.steps) if self.asked.what else PARTS[number])

    def log(self, text):
        print(text, flush=True)
        print(text, file=self.logged, flush=True)

    def run(self, command, check=True, **variables):
        """Runs something to its end, with what it says in the log."""
        plain = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/bin", "HOME": "/root", "USER": "root", "LOGNAME": "root",
                 "LANG": "C.UTF-8", "TERM": "dumb", **variables}
        self.last_words = []
        with subprocess.Popen([str(part) for part in command], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, env=plain, cwd="/", text=True, errors="replace") as going:
            for line in going.stdout:
                line = line.rstrip()
                self.log(line)
                if line.startswith("== "):
                    self.section(line[3:])
                elif line.startswith("WARNING: "):
                    self.notes.append(line.removeprefix("WARNING: "))
                if line.strip("= "):
                    self.last_words = [*self.last_words[-7:], line]
        if check and going.returncode:
            raise ku.Refused(f"{Path(command[0]).name} stopped with code {going.returncode}.")
        return going.returncode

    def section(self, name):
        """install.sh says what it's at. It does the same number of things every time."""
        self.sections += 1
        begin, end = PARTS[3:5]
        done = min(1, self.sections / len(re.findall(r"^\s*section \"", (HERE / "install.sh").read_text(), re.M)))
        self.say(now=name, part=round(begin + (end - begin) * done, 3))

    # ---- the update ----

    def update(self):
        self.lists = ku.Lists.read(HERE / f"versions/{self.edition}.json")
        if not self.asked.arch_done:
            self.step(0)
            self.check()
            self.step(1)
            if not PACKAGES.exists():  # else they're from a try that stopped after some were new
                self.note(PACKAGES, json.dumps(self.packages()))
            self.arch()
            self.go_on()
        self.step(2)
        self.plan()
        self.step(3)
        try:
            self.one_offs("before")
            self.install()
            self.step(4)
            self.put_back()
        except BaseException:
            self.put_back()  # it may be a while before somebody tries again
            raise
        self.take_away()
        self.one_offs("after")
        self.step(5)
        changed = self.changed()
        self.restart(changed)
        self.finish(changed)

    def go_on(self):
        """With the Python that's there now, which is one of Arch's packages too. When it goes from 3.14 to
        3.15, whatever of its own library the old one hasn't loaded yet is gone."""
        os.set_inheritable(self.lock.fileno(), True)
        self.logged.close()
        sys.stdout.flush()
        os.execv("/usr/bin/python3", ["python3", "-I", str(HERE / "update.py"), "--arch-done", f"--lock={self.lock.fileno()}",
                                      *["--again"] * self.asked.again])

    def check(self):
        if ku.newer(self.version, self.to):
            raise ku.Refused(f"This is Khione {self.version}, which is newer than the update ({self.to}).")
        if self.to not in self.lists.versions:
            raise ku.Refused(f"This update doesn't say what Khione {self.to} has in it.")
        if ku.newer(self.lists.versions[0], self.version):
            raise ku.Refused(f"Only Khione {self.lists.versions[0]} and newer can update, and this is {self.version}.")
        free = shutil.disk_usage("/var").free / 1e9
        if free < self.asked.room:
            raise ku.Refused(f"There's {free:.1f} GB free, and an update needs {self.asked.room}.")

    def arch(self):
        """Arch's own packages, all of them: it doesn't support new ones on an old system."""
        if shutil.which("informant"):
            if self.asked.news_read:
                self.run(["informant", "read", "--all"], check=False)
            said = subprocess.run(["informant", "list", "--unread"], capture_output=True, text=True, errors="replace").stdout
            news = [line.partition(":")[2].strip() for line in re.sub(r"\x1b\[[0-9;]*m", "", said).splitlines()
                    if re.match(r"\d+:", line)]
            if news:
                self.say(state="news", news=news)
                raise News
        self.wait_for_pacman()
        if not self.run(["pacman", "-Syu", "--noconfirm"], check=False):
            return
        # The keys packages are signed with are a package too, and may be too old to check their own update with.
        self.run(["pacman", "-Sy", "--needed", "--noconfirm", "archlinux-keyring"], check=False)
        if self.run(["pacman", "-Syu", "--noconfirm"], check=False):
            raise ku.Refused("Arch's own packages couldn't be updated, which has to happen first. Nothing of Khione was "
                             f"changed. pacman said: {' '.join(self.last_words[-3:])}")

    def wait_for_pacman(self):
        with open("/proc/stat") as f:
            started = int(re.search(r"^btime (\d+)", f.read(), re.M)[1])
        for turn in range(120):
            try:
                if PACMAN_LOCK.stat().st_mtime < started:
                    PACMAN_LOCK.unlink()  # left behind when the computer went off in the middle of something
                    return
            except FileNotFoundError:
                return
            if not turn:
                self.say(now="Waiting for another program that's installing something")
            time.sleep(5)
        raise ku.Refused("Another program is still installing something. Try again when it's done.")

    def packages(self):
        said = subprocess.run(["pacman", "-Q"], capture_output=True, text=True).stdout
        return dict(line.split(" ", 1) for line in said.splitlines() if " " in line)

    def plan(self):
        """Works out whose each file is, and copies what's there. If the update before this one stopped
        halfway, what it worked out still counts: by now some of the files are the new ones."""
        self.was, self.now = self.lists.at(self.version), self.lists.at(self.to)
        plan = self.old_plan()
        if plan and plan["from"] == self.version and not (plan["finished"] and plan["to"] == self.version):
            plan.pop("after", None)
            self.log(f"Carrying on with the update to {plan['to']} that stopped.")
            folder = BEFORE
            for path, state in plan["states"].items():
                self.files.tidy(path)
                here = self.files.read(path)
                if self.lost(here, self.copied(path)):
                    self.go_back(path, self.copied(path))
                elif here and ku.whose(path) == "theirs" and self.state(path, here) == "changed" and not same(here, self.copied(path)):
                    plan["states"][path] = "changed"  # by somebody, since then
                    self.keep(folder, path, here)
        else:
            plan, folder = {"from": self.version, "states": {}, "one_offs": []}, STATE / "before.new"
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(mode=0o700)
        for path in self.lists.lists["files"]:
            if path not in plan["states"]:
                found = self.files.read(path)
                plan["states"][path] = self.state(path, found)
                if found:
                    self.keep(folder, path, found)
        for name in ("update.py", "VERSION", "common/updates/khione_update.py", f"versions/{self.edition}.json"):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(HERE / name, folder / name)
        self.planned = plan | {"to": self.to, "finished": False}
        self.note(folder / "plan.json", json.dumps(self.planned), 0o600)
        if folder != BEFORE:
            discard(BEFORE)
            folder.rename(BEFORE)
        self.kept = {path for path, state in plan["states"].items() if self.stays(path, state)}
        self.say(undo="half")

    @staticmethod
    def old_plan():
        try:
            return json.loads((BEFORE / "plan.json").read_text())
        except (OSError, ValueError):
            return None

    def state(self, path, found):
        if not found:
            return "missing"
        ever = self.lists.ever(path)
        codes = ku.codes(found["content"], self.files.user.pw_name, found["link"])
        if codes & ever or "*" in ever and ku.whose(path) != "theirs":
            return "untouched"
        if found["link"] and found["content"] == b"/dev/null" and path.startswith("etc/systemd/"):
            return "masked"
        return "changed"

    def stays(self, path, state):
        """Whether the person decides about this one."""
        owner = ku.whose(path)
        return (state == "masked" or owner == "theirs" and state == "changed"
                or owner in ("theirs", "switch") and state == "missing" and path in self.was)

    @staticmethod
    def keep(folder, path, found):
        _write(folder / "files" / path, found)

    def copied(self, path):
        return _read(BEFORE / "files" / path)

    @staticmethod
    def lost(here, before):
        """There's nothing in it, because the computer went off before it was on the disk."""
        return bool(here) and not here["content"] and not same(here, before)

    def go_back(self, path, before):
        if before:
            self.files.write(path, before)
        else:
            self.files.remove(path)

    def one_offs(self, when):
        ticked = DONE.read_text().split() if DONE.exists() else []
        for script in sorted((HERE / "one-off").glob("*.sh")):
            text = script.read_text()
            editions = re.search(r"^# editions: (.+)$", text, re.M)[1].split()
            if script.name in ticked or re.search(r"^# when: (\w+)$", text, re.M)[1] != when:
                continue
            if self.edition in editions:
                self.log(f"One-off: {script.stem}")
                self.run(["bash", script], KHIONE=HERE, MODE=self.edition, ARCH_USER=self.user, USER_HOME=self.files.user.pw_dir)
                self.planned["one_offs"].append(script.name)
                self.note(BEFORE / "plan.json", json.dumps(self.planned), 0o600)
            ticked.append(script.name)
            self.note(DONE, "".join(f"{name}\n" for name in sorted(ticked)))

    def install(self):
        """install.sh, told what the version before had."""
        told = BEFORE / "told"
        shutil.rmtree(told, ignore_errors=True)
        told.mkdir()
        for kind in ("packages", "services", "firewall"):
            (told / kind).write_text("".join(f"{name}\n" for name in self.lists.at(self.version, kind)))
        (told / "keep").write_text("".join(f"{path}\n" for path in sorted(self.kept)))
        code = self.run(["bash", HERE / "install.sh"], check=False, KHIONE_UPDATE=told, MODE=self.edition, ARCH_USER=self.user)
        if code:
            where = f" at “{self.status['now']}”" if self.status["now"] else ""
            words = [line for line in self.last_words if "Installer failed" not in line]
            raise ku.Refused(f"It stopped{where}. The last thing it said: {' '.join(words[-2:])}")

    def put_back(self):
        """The steps wrote some files anew that somebody had changed or taken away."""
        for path in sorted(self.kept):
            here, theirs = self.files.read(path), self.copied(path)
            if same(here, theirs):
                continue
            if theirs:
                if here:
                    _write(BEFORE / "told/new" / path, here)
                self.files.write(path, theirs)
            elif self.planned["states"][path] == "missing":
                self.files.remove(path)

    def take_away(self):
        """What Khione no longer ships."""
        for path, state in self.planned["states"].items():
            if path in self.now or not ku.removable(path) or path in self.kept:
                continue
            if state != "untouched" and not (path in self.was and ku.whose(path) == "ours" and not path.endswith(".target")):
                continue
            if not self.files.read(path) or self.packaged(path):
                continue
            if re.fullmatch(r"etc/systemd/system/[^/]+\.(service|timer|path|socket)", path):
                self.run(["systemctl", "stop", Path(path).name], check=False)
            self.log(f"Removing {self.files.real(path)}")
            self.files.remove(path)

    def packaged(self, path):
        """Some package has taken it over."""
        return path.startswith("usr/") and not subprocess.run(["pacman", "-Qqo", self.files.real(path)], capture_output=True).returncode

    def changed(self):
        """What's different from before."""
        found = []
        for path, state in self.planned["states"].items():
            here, before = self.files.read(path), self.copied(path)
            if not same(here, before):
                found.append(path)
                if here and not before:
                    self.appeared.add(path)
        return found

    def restart(self, changed):
        """Everything running that uses something that changed, and nothing else."""
        if any(path.startswith("etc/systemd/system/") for path in changed):
            self.run(["systemctl", "daemon-reload"], check=False)
        units = {}
        for path in changed:
            for start, unit in USED_BY.items():
                if path.startswith(start):
                    units[unit] = "try-restart"
            found = re.match(r"etc/systemd/system/([^/]+\.(service|timer|path|socket))(\.d/|$)", path)
            if found and (found[3] or self.files.read(path)):
                units[found[1]] = "try-restart"
        programs = {f"/{path}" for path in changed if path.startswith("usr/local/")}
        for unit in Path("/etc/systemd/system").glob("*.service"):
            try:
                text = unit.read_text()
            except OSError:
                continue
            if programs & set(re.findall(r"[^\s=\"'-]+", "\n".join(re.findall(r"^Exec\w+=.*", text, re.M)))):
                units[unit.name] = "try-restart"
        for name in list(units):
            file = Path("/etc/systemd/system", name)
            text = file.read_text() if file.is_file() else ""
            if re.search(r"^Type=oneshot", text, re.M) and not re.search(r"^RemainAfterExit=(yes|true)", text, re.M):
                del units[name]  # it has the new version the next time it runs
            elif name in NOT_RESTARTED and not (name == "docker.service" and "etc/docker/daemon.json" in changed):
                del units[name]
        if any("khione-docker-user-lockdown" in path for path in changed) and self.enabled("khione-docker-user-lockdown.service"):
            units["khione-docker-user-lockdown.service"] = "restart"
        for unit, how in sorted(units.items()):
            if self.run(["systemctl", "reload-or-restart" if unit == "sshd.service" and self.active(unit) else how, unit], check=False):
                self.notes.append(f"{unit} didn't start again. See: journalctl -u {unit}")
        self.start_new(changed)

    @staticmethod
    def enabled(unit):
        return any(Path("/etc/systemd/system").glob(f"*.wants/{unit}"))

    @staticmethod
    def active(unit):
        return not subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode

    def start_new(self, changed):
        """What this version switched on. The rest of what's switched on is running, or somebody stopped it."""
        before = self.lists.at(self.version, "services")
        new = {name for name in self.lists.at(self.to, "services") if name not in before and not name.startswith("mask ")}
        new |= {Path(path).name for path in self.appeared if re.match(r"etc/systemd/system/[^/]+\.wants/", path)}
        for unit in sorted(new - NOT_RESTARTED):
            self.run(["systemctl", "start", "--no-block", unit], check=False)
        if any(path.startswith(("etc/systemd/user/", "~/.config/systemd/user/")) for path in changed):
            theirs = ["systemctl", "--user", f"--machine={self.user}@.host"]
            if not self.run([*theirs, "daemon-reload"], check=False):
                self.run([*theirs, "start", "khione-update-check.timer"], check=False)

    def finish(self, changed):
        states, kept, replaced = self.planned["states"], [], []
        for folder in (NEWER, YOURS):
            shutil.rmtree(folder, ignore_errors=True)
        for path in sorted(self.kept):
            new = _read(BEFORE / "told/new" / path)
            if states[path] == "changed" and new and path in self.now and self.now[path] != self.was.get(path):
                place = NEWER / str(self.files.real(path))[1:]
                _write(place, new | {"owner": [0, 0], "mode": 0o644})
                kept.append({"path": str(self.files.real(path)), "new": str(place)})
        for path in sorted(changed):
            if states[path] == "changed" and ku.whose(path) == "ours" and path in self.was:
                place = YOURS / str(self.files.real(path))[1:]
                _write(place, self.copied(path))
                replaced.append({"path": str(self.files.real(path)), "yours": str(place)})
        self.planned |= {"finished": True, "after": {path: self.mark(path) for path in changed}}
        self.note(BEFORE / "plan.json", json.dumps(self.planned), 0o600)
        self.end("now", "done", undo="whole", kept=kept, replaced=replaced, notes=self.notes, restart=self.why_restart(changed))
        # Only now, as carrying on after a power cut takes all of it.
        PACKAGES.unlink(missing_ok=True)
        shutil.rmtree(BEFORE / "told", ignore_errors=True)
        for path in states.keys() - set(changed):
            (BEFORE / "files" / path).unlink(missing_ok=True)

    def end(self, word, state, **about):
        """All of it is there. The version comes last but one, so khione_update.read_status knows if the
        computer went off in between."""
        self.say(ended=time.time(), now="", **about)
        ku.write_release(self.to, self.edition, self.user)
        self.tell_the_dashboard()
        self.log(f"\nThis is Khione {self.to} {word}.")
        self.say(state=state)

    def tell_the_dashboard(self):
        """Or it would say for another hour that there's a new version."""
        if self.enabled("khione-patching.timer"):
            self.run(["systemctl", "start", "--no-block", "khione-patching.service"], check=False)

    def mark(self, path):
        found = self.files.read(path)
        return found and ku.fingerprint(found["content"], "@USER@", found["link"])

    def why_restart(self, changed):
        why, before = [], json.loads(PACKAGES.read_text()) if PACKAGES.exists() else {}
        if not Path("/usr/lib/modules", os.uname().release).exists():
            why.append("there's a new kernel")
        elif any(NEEDS_A_RESTART.fullmatch(name) and version != before.get(name) for name, version in self.packages().items()):
            why.append("parts of the system that are always running are new")
        if any(AT_THE_START.match(path) for path in changed):
            why.append("some settings only count from the next start")
        return why

    # ---- going back ----

    def undo(self):
        """Khione's files as they were. Not Arch's packages: pacman can't go back a day."""
        plan = self.old_plan()
        if not plan or plan["finished"] and self.version not in (plan["from"], plan["to"]):
            raise ku.Refused("There's no update to undo.")
        self.planned, self.version, self.to = plan, plan["to"], plan["from"]
        self.steps = ["Putting everything back as it was", "Restarting what changed"]
        self.say(version=self.to, undoing=True, **{"from": self.version}, steps=self.steps, step=0)
        self.lists = ku.Lists.read(HERE / f"versions/{self.edition}.json")
        after, changed, last = plan.get("after"), [], []
        for path, state in plan["states"].items():
            here, before = self.files.read(path), self.copied(path)
            if after is None:
                self.files.tidy(path)
                if before is None and state != "missing" or same(here, before):
                    continue
            elif path not in after:
                continue
            elif same(here, before):  # by an undo that stopped halfway
                changed.append(path)
                continue
            elif self.mark(path) != after[path] and not self.lost(here, before):
                self.notes.append(f"{self.files.real(path)} was changed since, so it stays.")
                continue
            if before:
                self.files.write(path, before)
                if not here:
                    self.appeared.add(path)
            elif state == "missing" and path.startswith(UPDATES):
                last.append(path)
                continue
            elif state == "missing":
                if re.fullmatch(r"etc/systemd/system/[^/]+\.(service|timer|path|socket)", path):
                    self.run(["systemctl", "stop", Path(path).name], check=False)
                self.files.remove(path)
            changed.append(path)
        self.step(1)
        self.restart(changed)
        ticked = DONE.read_text().split() if DONE.exists() else []
        self.note(DONE, "".join(f"{name}\n" for name in ticked if name not in plan["one_offs"]))
        self.end("again", "undone", undo=None, kept=[], replaced=[], notes=self.notes, restart=[])
        for path in last:
            self.files.remove(path)
        for folder in (BEFORE, NEWER, YOURS):
            discard(folder)


if __name__ == "__main__":
    sys.exit(main())
