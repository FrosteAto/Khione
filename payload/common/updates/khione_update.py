"""What every part of Khione Updates shares: which version this is, whose a file is, and which
updates can be trusted.

Installed to /usr/local/lib/khione. Only Python's own library and openssl, as it has to work on
every edition, and on a computer where an update stopped halfway.
"""
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

RELEASE = Path("/etc/khione/release")
SETTINGS = Path("/etc/khione/updates.conf")
KEYS = Path("/usr/local/lib/khione/update-keys")
STATE = Path("/var/lib/khione")
STATUS = STATE / "update.json"  # how the newest update is going, for the window
LOCK = Path("/run/khione-update.lock")
ARCH_WAITS = STATE / "arch-waits"  # there for a week after one of Arch's updates was undone: khione-auto-update.service looks
PACMAN_LOG = Path("/var/log/pacman.log")
ADDRESS = "https://github.com/FrosteAto/Khione/releases"
RELEASES = "https://api.github.com/repos/FrosteAto/Khione/releases?per_page=20"
INFO, ARCHIVE = "khione-update.json", "khione-update-{}.tar.xz"
EDITIONS = ("desktop", "server", "node", "ulw")


class Refused(Exception):
    """Why an update doesn't go ahead, as the person gets to read it."""


class Unreachable(Refused):
    """Not a fault: there's no internet, or GitHub has a bad day."""


# ---- versions, and which one this is ----

def number(version):
    if not isinstance(version, str) or not re.fullmatch(r"(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}", version):
        raise Refused(f"{version!r} isn't a version of Khione.")
    return tuple(int(part) for part in version.split("."))


def newer(one, other):
    return number(one) > number(other)


def read_release(path=RELEASE):
    """{"VERSION", "EDITION", "KHIONE_USER"}, or None on a Khione from before 4.0."""
    try:
        found = dict(line.split("=", 1) for line in Path(path).read_text().splitlines() if "=" in line)
        number(found["VERSION"])
        if found["EDITION"] in EDITIONS and re.fullmatch(r"[a-z_][a-z0-9_-]*\$?", found["KHIONE_USER"]):
            return {name: found[name] for name in ("VERSION", "EDITION", "KHIONE_USER")}
    except (OSError, ValueError, KeyError, Refused):
        pass
    return None


def write_release(version, edition, user, path=RELEASE):
    number(version)
    write(path, f"VERSION={version}\nEDITION={edition}\nKHIONE_USER={user}\n")


def settings(path=SETTINGS):
    """Where updates come from. channel=early gets the ones that aren't out for everybody yet."""
    found = {"address": ADDRESS, "channel": "normal"}
    try:
        for line in Path(path).read_text().splitlines():
            name, sign, value = line.partition("=")
            if sign and name.strip() in found:
                found[name.strip()] = value.strip()
    except OSError:
        pass
    return found


def write(path, text, mode=0o644):
    """All of it or nothing, whatever happens in the middle."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, new = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(new, mode)
        os.replace(new, path)
    except BaseException:
        os.unlink(new)
        raise


def read_status():
    """How the newest update went or is going. An update that was cut off still says it's running,
    but nothing holds its lock any more."""
    try:
        status = json.loads(STATUS.read_text())
    except (OSError, ValueError):
        return {}
    if status.get("state") == "running" and not locked():
        # Right at the end there was only this left to write.
        release = read_release()
        over = "ended" in status and release and release["VERSION"] == status["version"]
        status["state"] = "stopped" if not over else "undone" if status.get("undoing") else "done"
    return status


def not_halfway_back():
    """An update on top of an undo that stopped would take what's missing for taken away on purpose."""
    last = read_status()
    if last.get("undoing") and last["state"] in ("failed", "stopped"):
        raise Refused("Undoing the last update stopped halfway. Finish that first, with: sudo khione-update undo")


def hold(handle=None):
    """The lock that says an update is going, for as long as what this gives stays open. A handle is
    one that another program holds, and passed on."""
    lock = open(handle or LOCK, "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise Refused("Khione is already being updated.") from None
    return lock


def can_undo():
    """Whether the last update can be undone: "whole", "half" for one that stopped halfway, or None.
    Only root can tell."""
    try:
        plan, release = json.loads((STATE / "before/plan.json").read_text()), read_release()
    except (OSError, ValueError):
        return None
    # Finished, and still the version before: the computer went off right before that was written down.
    if not release or release["VERSION"] not in (plan["from"], plan["to"] if plan["finished"] else None):
        return None
    return "whole" if plan["finished"] else "half"


def locked():
    try:
        with open(LOCK) as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        return True
    except OSError:
        return False


# ---- what each version installs ----
# payload/versions/<edition>.json, made by tools/release.py. Paths have no / in front, and start
# with ~ in the home folder.

# Khione's own: replaced by an update whatever is in them. What's added to another program's service
# (a .d folder) isn't: it says itself which lines to take out if they get in the way.
OURS = re.compile(r"""
    usr/ | etc/systemd/(system|user)/(?![^/]+\.d/) | etc/khione/(?!updates\.conf$) | etc/cockpit/branding/ | etc/sysusers\.d/ | etc/tmpfiles\.d/
  | etc/arr/(theme/|[^/]*\.(py|sh)$) | var/lib/hass/(www/panels|themes|pyscript)/
  | ~/\.local/(bin|lib|src)/ | ~/\.local/share/(khione|icons|plasma)/ | ~/\.local/share/applications/(khione-|kitty)
  | ~/\.local/share/xfce4/helpers/ | ~/\.local/share/Steam/ | ~/\.config/systemd/user/ | ~/\.(icons|themes)/
""", re.X)
# Changed in place, by Khione and by others. Each step that does is careful with the rest of the file.
SHARED = re.compile(r"""
    etc/(nsswitch|pacman|makepkg|aide)\.conf | etc/environment | etc/default/grub | etc/ufw/.* | etc/docker/daemon\.json | etc/samba/smb\.conf
  | etc/security/faillock\.conf | etc/crowdsec/.* | etc/(immich|arr)/\.env | etc/arr/gluetun-auth\.toml | etc/wireguard/.*
  | etc/jellyfin/.* | var/lib/hass/(configuration\.yaml|snapshots/.*) | var/lib/arr/.*
  | ~/\.config/(kdeglobals|kded[56]rc|plasma-welcomerc|BetterDiscord/data/stable/settings\.json)
""", re.X)
SWITCH = re.compile(r"(etc/systemd/(system|user)|~/\.config/systemd/user)/[^/]+\.(wants|requires)/")


def whose(path, masked=False):
    """ours, theirs (a setting), shared, or a switch: a link that turns a service on or off."""
    if masked or SWITCH.match(path):
        return "switch"
    if SHARED.fullmatch(path):
        return "shared"
    return "ours" if OURS.match(path) else "theirs"


def removable(path):
    """Whether an update takes it away once Khione stops shipping it. What it once gave another
    program to start with stays: that program may have come to rely on it."""
    return whose(path) in ("ours", "switch") or "khione" in path.rpartition("/")[2] and whose(path) != "shared"


def fingerprint(content, user, link=False):
    """What's in a file, as a short code. The person's name in it doesn't count, nor how many zeros
    fill up a place it was put in."""
    content = re.sub(rb"\0\0+", rb"\0", content)
    if user.encode() in content:  # looking first is a lot faster, and some of these are big pictures
        content = re.sub(rb"(?<![\w-])" + re.escape(user.encode()) + rb"(?![\w-])", b"@USER@", content)
    return hashlib.sha256(b"-> " * link + content).hexdigest()[:16]


def codes(content, user, link=False):
    """The codes something may be listed under. Somebody called server or desktop has their name in
    places where it's just a word, so the name alone, only their folder and nothing are each tried."""
    if user.encode() not in content:
        return {fingerprint(content, user, link)}
    home = re.sub(rb"/home/" + re.escape(user.encode()) + rb"(?![\w-])", b"/home/@USER@", content)
    return {fingerprint(content, user, link), fingerprint(home, "@USER@", link), fingerprint(content, "@USER@", link)}


class Lists:
    """{"versions": [...], "files": {path: {version: [codes] or None}}, "packages": {...}, "services": {...}, "firewall": {...}}

    An entry holds from the version it's under until the next one. None: no longer there. A code
    of "*" is different on every computer, like a password made during the install."""

    def __init__(self, lists):
        self.lists = lists
        self.versions = sorted(lists["versions"], key=number)

    @classmethod
    def read(cls, path):
        return cls(json.loads(Path(path).read_text()))

    def at(self, version, kind="files"):
        found = {}
        for name, entries in self.lists[kind].items():
            before = [entry for entry in entries if not newer(entry, version)]
            if before and (value := entries[max(before, key=number)]) is not None:
                found[name] = value
        return found

    def ever(self, name, kind="files"):
        return {code for codes in self.lists[kind].get(name, {}).values() if codes for code in codes}


# ---- where updates come from ----

def trusted(info, signature, keys=KEYS):
    """What a signed update says about itself. Refuses anything one of Khione's keys didn't sign."""
    keys = sorted(Path(keys).glob("*.pub")) if Path(keys).is_dir() else []
    with tempfile.TemporaryDirectory(prefix="khione-update-") as folder:
        said, signed = Path(folder, "info"), Path(folder, "signature")
        said.write_bytes(info)
        signed.write_bytes(signature)
        if not any(subprocess.run(["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", key, "-in", said,
                                   "-sigfile", signed], capture_output=True).returncode == 0 for key in keys):
            raise Refused("This update isn't signed by Khione, so it wasn't used.")
    try:
        found = json.loads(info)
        number(found["oldest"])
        right = (found["what"] == "khione-update" and found["file"] == ARCHIVE.format(found["version"])
                 and number(found["version"]) and re.fullmatch(r"[0-9a-f]{64}", found["sha256"])
                 and isinstance(found["size"], int) and all(number(version) for version in found["changes"]))
    except (ValueError, KeyError, TypeError, AttributeError):
        right = False
    if not right:
        raise Refused("This is signed by Khione, but it isn't an update.")
    return found


def offer(info, version):
    """What an update brings to a computer on this version, or None if it has all of it."""
    if not newer(info["version"], version):
        return None
    if newer(info["oldest"], version):
        raise Refused(f"This is Khione {version}, and only {info['oldest']} and newer can update. "
                      "Your files are safest with a backup and a fresh install.")
    changes = [[each, text] for each, text in info["changes"].items() if newer(each, version)]
    return {"version": info["version"], "changes": sorted(changes, key=lambda change: number(change[0]), reverse=True)}


def address(which, template):
    if template == ADDRESS:
        return f"{ADDRESS}/latest/download" if which == "latest" else f"{ADDRESS}/download/v{which}"
    return template.replace("{version}", which)


def early(releases):
    """The highest number with an update in it, out for everybody or not."""
    found = []
    for release in releases:
        try:
            version = release["tag_name"].removeprefix("v")
            number(version)
        except Refused:
            continue
        if not release["draft"] and any(asset["name"] == INFO for asset in release["assets"]):
            found.append(version)
    if not found:
        raise Unreachable("There's no update on GitHub yet.")
    return max(found, key=number)


def get(url, most):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "khione-update"}), timeout=30) as page:
            return page.read(most)
    except urllib.error.HTTPError as wrong:
        wrong.close()
        raise Unreachable("There's no update on GitHub yet." if wrong.code == 404 else
                          f"GitHub has a problem of its own ({wrong.code} {wrong.reason}). Try again later.") from wrong
    except (OSError, ValueError) as wrong:
        raise Unreachable(f"Khione couldn't reach GitHub for its updates ({getattr(wrong, 'reason', wrong)}).") from wrong


class Source:
    def __init__(self, template=ADDRESS, keys=KEYS, channel="normal"):
        self.template, self.keys, self.channel = template, keys, channel

    @classmethod
    def here(cls):
        """The one this computer uses."""
        found = settings()
        return cls(found["address"], KEYS, found["channel"])

    def newest(self):
        which = "latest"
        if self.channel == "early" and self.template == ADDRESS:
            which = early(json.loads(get(RELEASES, 2 ** 24)))
        page = address(which, self.template)
        for again in (True, False):
            info, signature = get(f"{page}/{INFO}", 2 ** 22), get(f"{page}/{INFO}.sig", 2 ** 12)
            try:
                return trusted(info, signature, self.keys)
            except Refused:
                if not again:
                    raise  # the first time, a new release may have come out between the two

    def fetch(self, info, folder, progress=lambda part: None):
        """The update's file, checked against what was signed."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / info["file"]
        if target.exists() and checksum(target) == info["sha256"]:
            return target
        part = folder / f"{info['file']}.part"
        url, size = f"{address(info['version'], self.template)}/{info['file']}", 0
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "khione-update"}), timeout=60) as page, \
                    open(part, "wb") as f:
                while size <= info["size"] and (piece := page.read(2 ** 18)):
                    f.write(piece)
                    size += len(piece)
                    progress(min(1, size / max(1, info["size"])))
            if size != info["size"] or checksum(part) != info["sha256"]:
                raise Refused("The update that was downloaded isn't the one Khione signed, so it was thrown away. "
                              "Try again in a while.")
            os.replace(part, target)
        except (OSError, ValueError) as wrong:
            raise Unreachable(f"The download stopped ({getattr(wrong, 'reason', wrong)}).") from wrong
        finally:
            part.unlink(missing_ok=True)
        return target


def look():
    """What the newest version brings, or None if this is it. The Hub knows from then on too."""
    new = offer(Source.here().newest(), read_release()["VERSION"])
    remember(checked=int(time.time()), version=new and new["version"])
    return new


def cache():
    if not os.geteuid():
        return STATE / "newest.json"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state", "khione/updates.json")


def remembered():
    try:
        return dict(json.loads(cache().read_text()))
    except (OSError, ValueError, TypeError):
        return {}


def remember(**what):
    try:
        write(cache(), json.dumps(remembered() | what))
    except OSError:
        pass  # it's only a reminder


def waiting():
    """The version that can be installed, as far as is known without looking for it now."""
    release, version = read_release(), remembered().get("version")
    try:
        return version if release and version and newer(version, release["VERSION"]) else None
    except Refused:
        return None


def new_kernel():
    """Whether an update has replaced the kernel that's running. The parts of it that weren't loaded yet
    are gone then, so until a restart things like a USB stick may not work."""
    return not Path("/usr/lib/modules", os.uname().release, "vmlinuz").exists()


def arch_news():
    """The titles of Arch's news nobody has read yet. Listing it doesn't count as reading it, and as
    long as its cache is left alone, everybody can."""
    if not shutil.which("informant"):
        return []
    said = subprocess.run(["informant", "list", "--unread", "--no-cache"], capture_output=True, text=True, errors="replace").stdout
    return [line.partition(":")[2].strip() for line in re.sub(r"\x1b\[[0-9;]*m", "", said).splitlines() if re.match(r"\d+:", line)]


def arch_update():
    """(when it was, {package: (version before, version after)}) of Arch's last update, or None. Only
    what's still the way it left it: once it's been undone, the last one is the one before."""
    updates, going = [], False
    with open(PACMAN_LOG, errors="replace") as log:
        for line in log:
            found = re.match(r"\[([^]]+)\] \[(?:PACMAN|ALPM)\] (Running |starting full system upgrade|upgraded (\S+) \((\S+) -> (\S+)\))", line)
            if not found:
                continue
            if not found[3]:
                going = found[2] != "Running "
                if going:
                    updates.append((found[1], {}))
            elif going:
                updates[-1][1][found[3]] = found[4], found[5]
    said = subprocess.run(["pacman", "-Q"], capture_output=True, text=True).stdout
    here = dict(line.split(" ", 1) for line in said.splitlines() if " " in line)
    for when, changed in reversed(updates):
        if left := {name: versions for name, versions in changed.items() if here.get(name) == versions[1]}:
            return when, left
    return None


def checksum(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()
