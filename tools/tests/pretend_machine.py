"""A pretend computer to install Khione on, in seconds and without root.

It's a folder with its own /etc, /usr, /var and home, entered through a user namespace in which this
user is root. It has a new system's basic programs and nothing else. Package managers, services and
downloads are stand-ins (pretend/stand-in) which put in place what the rest of an install looks for.
Everything else is real, so what payload/install.sh leaves behind can be looked at afterwards.

    machine = Machine("server"); machine.install(); machine.path("/etc/ufw").iterdir()

It can also install an earlier release (release("3.4.0")), for somebody with another name, and
with a graphics card, to see how those differ.
"""
import copy
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
STAND_IN = HERE / "pretend/stand-in"
USER = "tester"
EDITIONS = ("desktop", "server", "node", "ulw")

# What a system has before Khione's own packages: Arch's base, base-devel and git.
BASIC = """
[ awk base64 basename bash cat chgrp chmod chown cmp cp cut date df diff dirname du env expr find flock gawk getent grep groupadd
gzip head id install ln ls mkdir mkfifo mktemp mv nl nproc openssl paste pwd python python3 readlink realpath rm rmdir sed
seq setpriv setsid sh sha256sum sort stat stdbuf systemd-sysusers tac tail tar tee test timeout touch tr true uname uniq unlink
useradd usermod vercmp visudo wc which whoami xargs xz
""".split()
STAND_INS = """
curl fakeroot flatpak gcc git ip makepkg notify-send pacman reboot sleep sudo sysctl systemctl systemd-detect-virt
sync systemd-inhibit systemd-run systemd-tmpfiles udevadm
""".split()

UNIT = "[Unit]\nDescription=A stand-in\n[Service]\nExecStart=/usr/bin/true\n[Install]\nWantedBy=multi-user.target\n"
KITTY = """[Desktop Entry]
Type=Application
Name=kitty
TryExec=kitty
Exec=kitty
Icon=kitty
Categories=System;TerminalEmulator;
"""


def program(*names):
    return {f"usr/bin/{name}": STAND_IN for name in names}


def service(*names):
    return {f"usr/lib/systemd/system/{name}": UNIT for name in names}


# The part of each package that an install looks at. A Path is linked to, text is written.
KERNEL = {f"usr/lib/modules/{os.uname().release}/vmlinuz": ""}
PACKAGES = {
    "grub": {**program("grub-mkconfig"), "etc/default/grub": "GRUB_DEFAULT=0\nGRUB_TIMEOUT=5\n", "boot/grub/grub.cfg": ""},
    "linux": KERNEL,
    "linux-lts": KERNEL,
    "networkmanager": service("NetworkManager.service"),
    "ufw": {**program("ufw"), **service("ufw.service"), "etc/ufw/ufw.conf": "# Start on boot.\nENABLED=no\n\nLOGLEVEL=low\n"},
    "greetd": {**service("greetd.service"), "etc/greetd/config.toml": "[terminal]\nvt = 1\n",
               "etc/pam.d/greetd": "#%PAM-1.0\nauth include system-local-login\naccount include system-local-login\n"
                                   "session include system-local-login\n"},
    "plasma": {**program("kwriteconfig6", "kreadconfig6", "kbuildsycoca6"), **service("bluetooth.service")},
    "blueman": service("bluetooth.service"),
    "power-profiles-daemon": service("power-profiles-daemon.service"),
    "kitty": {**program("kitty"), "usr/share/applications/kitty.desktop": KITTY,
              "usr/share/applications/kitty-open.desktop": KITTY.replace("Exec=kitty\nI", "Exec=kitty +open %U\nI")},
    "xfce4": {"usr/share/xfce4/helpers/kitty.desktop": "[Desktop Entry]\nVersion=1.0\nType=X-XFCE-Helper\n"
              "X-XFCE-Category=TerminalEmulator\nName=kitty\nIcon=kitty\nX-XFCE-Binaries=kitty;\nX-XFCE-Commands=%B;\n",
              **program("update-desktop-database")},
    "python-pipx": program("pipx"),
    "realtime-privileges": {},
    "informant": program("informant"),
    "arch-audit": program("arch-audit"),
    "audit": {**program("auditctl", "augenrules"), **service("auditd.service")},
    "aide": {**program("aide"), **service("aidecheck.service"),
             "usr/lib/systemd/system/aidecheck.timer": "[Timer]\nOnCalendar=05:00\n[Install]\nWantedBy=timers.target\n",
             "etc/aide.conf": "NORMAL = sha512\nDATAONLY = p+sha512\n/usr      NORMAL\n/boot     NORMAL\n!/var/log\n"},
    "openssh": {**program("sshd", "ssh-keygen"), **service("sshd.service"), "etc/ssh/sshd_config.d/.keep": ""},
    "avahi": service("avahi-daemon.service"),
    "cups": service("cups.service", "cups.socket"),
    "samba": service("smb.service", "nmb.service", "samba.service"),
    "cockpit": {**service("cockpit.socket"), "usr/share/cockpit/systemd/manifest.json": '{"name": "system"}',
                "usr/share/cockpit/systemd/index.html": '<head><link href="../../static/branding.css"></head>'},
    "smartmontools": service("smartd.service"),
    "docker": {**program("docker"), **service("docker.service")},
    "fail2ban": {**program("fail2ban-client"), **service("fail2ban.service"),
                 "etc/fail2ban/filter.d/.keep": "", "etc/fail2ban/jail.d/.keep": ""},
    "etckeeper": program("etckeeper"),
    "wireguard-tools": {**program("wg"), **service("wg-quick@.service")},
    "jellyfin-server": {**service("jellyfin.service"), "etc/jellyfin/.keep": "", "var/lib/jellyfin/.keep": ""},
    "jellyfin-web": {"usr/share/jellyfin/web/main.jellyfin.css": ".a{color:#00a4dc;background:#101010}",
                     "usr/share/jellyfin/web/themes/dark/theme.css": ".b{color:#fff;background-color:#202020}"},
    "wsdd": service("wsdd.service"),
    "darkhttpd": program("darkhttpd"),
    "restic": program("restic"),
    "picom": program("picom"),
    "crowdsec": {**program("cscli"), **service("crowdsec.service"), "etc/crowdsec/config.yaml":
                 "api:\n  server:\n    online_client: # Central API credentials\n"
                 "      credentials_path: /etc/crowdsec/online_api_credentials.yaml\n"},
    "crowdsec-firewall-bouncer-nftables": {
        **program("cs-firewall-bouncer"), **service("crowdsec-firewall-bouncer.service"),
        "etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml": "mode: nftables\napi_key: \nlog_level: info\n"},
    "millennium": {"usr/lib/millennium/libmillennium_bootstrap_hhx64.so": "",
                   "usr/lib/millennium/libmillennium_bootstrap_x64.so": ""},
    "yay": program("yay"),
}
# The accounts packages bring, and the folders that belong to them.
USERS = {"jellyfin-server": "jellyfin /etc/jellyfin /var/lib/jellyfin\n"}

# What cloning or downloading a source gives.
SOURCES = {
    "yamis/index.theme": "[Icon Theme]\nName=yet-another-monochrome-icon-set\n",
    "yamis/apps/scalable/kitty.svg": "<svg/>",
    "yay/PKGBUILD": "pkgname=yay\n",
    "kara/install.sh": 'for part in share/plasma/plasmoids/org.dhruv8sh.kara lib/qml/org/dhruv8sh/kara; do\n'
                       '  mkdir -p "$HOME/.local/$part" && echo built >"$HOME/.local/$part/built"\ndone\n',
}

PAM = "".join(f"{kind:<10} include      system-local-login\n" for kind in ("auth", "account", "session", "password"))
ETC = {
    "passwd": "root:x:0:0::/root:/usr/bin/bash\nnobody:x:65534:65534::/:/usr/bin/nologin\n"
              "@USER@:x:1000:1000::/home/@USER@:/usr/bin/bash\n",
    "group": "root:x:0:root\nvideo:x:985:\nrender:x:989:\nrealtime:x:962:\nnobody:x:65534:\n@USER@:x:1000:\n",
    "shadow": "root:!:20000::::::\n@USER@:!:20000:0:99999:7:::\n",
    "gshadow": "root:::root\n@USER@:!::\n",
    "login.defs": "SYS_UID_MIN 500\nSYS_UID_MAX 999\nSYS_GID_MIN 500\nSYS_GID_MAX 999\nCREATE_HOME no\nUSERGROUPS_ENAB yes\n",
    "hostname": "Khione-Test\n",
    "pacman.conf": "[options]\n\n[extra]\nInclude = /etc/pacman.d/mirrorlist\n\n#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n",
    "makepkg.conf": "",
    "environment": "# A comment\n",
    "nsswitch.conf": "passwd: files\ngroup: files\n"
                     "hosts: mymachines resolve [!UNAVAIL=return] files myhostname dns\n",
    "sudoers": "root ALL=(ALL:ALL) ALL\n@includedir /etc/sudoers.d\n",
    "pam.d/login": "#%PAM-1.0\n\nauth       requisite    pam_nologin.so\n" + PAM,
    "pam.d/system-auth": "auth required pam_faillock.so preauth\nauth required pam_unix.so\n",
    "pam.d/other": "auth required pam_deny.so\naccount required pam_deny.so\nsession required pam_deny.so\n",
    "security/faillock.conf": "# deny = 3\n",
}

# Goes in as root of the new namespace: gives the folder its /host, /dev and /proc, and starts there.
ENTER = """
set -e
mount --rbind /usr "$1/host"
mount --bind "$2" "$1/opt/khione"
mount -t tmpfs -o mode=755 pretend "$1/dev"
for device in null zero full random urandom; do
  touch "$1/dev/$device"
  mount --bind "/dev/$device" "$1/dev/$device"
done
ln -s /proc/self/fd "$1/dev/fd"
ln -s fd/0 "$1/dev/stdin"; ln -s fd/1 "$1/dev/stdout"; ln -s fd/2 "$1/dev/stderr"
mkdir -m 1777 "$1/dev/shm"
mount -t proc proc "$1/proc"
root="$1"; shift 2
exec chroot "$root" /usr/bin/env -i HOME=/root USER=root LOGNAME=root LANG=C.UTF-8 PATH=/usr/local/bin:/usr/bin "$@"
"""
NAMESPACE = ["unshare", "--user", "--map-auto", "--map-root-user"]
_images = {}
_releases = {}
_one_at_a_time = threading.RLock()


def missing():
    """What keeps this computer from pretending, or nothing."""
    if not shutil.which("unshare"):
        return "unshare is missing"
    tried = subprocess.run([*NAMESPACE, "--mount", "--net", "--uts", "--pid", "--fork", "true"], capture_output=True, text=True)
    return tried.stderr.strip()


def alone(make):
    """Several computers may be made at once, but what they share is only made once."""
    def made(*args):
        with _one_at_a_time:
            return make(*args)
    made.__doc__ = make.__doc__
    return made


@alone
def image(source=REPO):
    """The installer as an installed computer gets it: the ISO keeps no execute permissions, and only
    *.sh files get theirs back. The source is a copy of Khione, like this one or an earlier release."""
    source = Path(source)
    if source not in _images:
        _images[source] = tempfile.TemporaryDirectory(prefix="khione-payload-")
        target = Path(_images[source].name)
        shutil.copy(source / "install.sh", target)
        shutil.copytree(source / "payload", target / "payload", symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
        for path in target.rglob("*"):
            if path.is_file() and not path.is_symlink():
                path.chmod(0o755 if path.suffix == ".sh" else 0o644)
        target.chmod(0o755)
    return _images[source].name


def forget(source):
    """For when a source has changed."""
    if copy := _images.pop(Path(source), None):
        copy.cleanup()


@alone
def release(version):
    """A copy of Khione as it was released."""
    if version not in _releases:
        _releases[version] = tempfile.TemporaryDirectory(prefix=f"khione-{version}-")
        archive = subprocess.run(["git", "-C", REPO, "archive", f"v{version}", "install.sh", "payload"], capture_output=True)
        if archive.returncode:
            raise AssertionError(f"Khione {version} isn't here. Get it with: git fetch --depth 1 origin tag v{version}")
        subprocess.run(["tar", "-x", "-C", _releases[version].name], input=archive.stdout, check=True)
    return Path(_releases[version].name)


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, Path):
        path.symlink_to("/pretend/stand-in" if content == STAND_IN else content)
    else:
        path.write_text(content)


class Machine:
    def __init__(self, edition, source=REPO, user=USER, graphics=False):
        self.edition, self.source, self.user = edition, source, user
        self.root = Path(tempfile.mkdtemp(prefix=f"khione-pretend-{edition}-"))
        self.root.chmod(0o755)
        for folder in ("host", "dev", "proc", "run", "tmp", "root", "opt/khione", f"home/{user}", "etc/sudoers.d",
                       "etc/systemd/system", "etc/sysctl.d", "etc/modules-load.d", "etc/udev/rules.d", "etc/makepkg.conf.d",
                       "etc/audit/rules.d", "etc/pacman.d/hooks", "usr/bin", "usr/lib/systemd/system", "usr/local/bin",
                       "usr/share/applications", "usr/share/polkit-1/actions", "var/cache/pacman/pkg", "var/lib", "var/log", "var/tmp",
                       "pretend/installed", "pretend/packages", "pretend/users"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        for link, target in {"bin": "usr/bin", "sbin": "usr/bin", "usr/sbin": "bin", "lib": "usr/lib", "lib64": "usr/lib",
                             "usr/lib64": "lib", "etc/localtime": "/usr/share/zoneinfo/Asia/Tokyo",
                             "usr/share/zoneinfo": "/host/share/zoneinfo"}.items():
            (self.root / link).symlink_to(target)
        (self.root / "tmp").chmod(0o1777)
        (self.root / "var/tmp").chmod(0o1777)
        # The libraries are this computer's, except for the folders that packages here add to.
        for folder, own in (("lib", {"systemd", "modules", "millennium"}), ("lib/systemd", {"system"})):
            for entry in os.scandir(Path("/usr") / folder):
                if entry.name not in own:
                    (self.root / "usr" / folder / entry.name).symlink_to(f"/host/{folder}/{entry.name}")
        for name in BASIC:
            (self.root / "usr/bin" / name).symlink_to(f"/host/bin/{name}")
        for name in STAND_INS:
            write(self.root / "usr/bin" / name, STAND_IN)
        for name, text in ETC.items():
            write(self.root / "etc" / name, text.replace("@USER@", user))
        if graphics:
            for name, text in {"class": "0x030000\n", "vendor": "0x8086\n"}.items():
                write(self.root / "pretend/pci/0000:00:02.0" / name, text)
        for package, files in PACKAGES.items():
            for name, content in files.items():
                write(self.root / "pretend/packages" / package / name, content)
        for package, account in USERS.items():
            write(self.root / "pretend/users" / package, account)
        for name, text in SOURCES.items():
            write(self.root / "pretend/sources" / name, text)
        shutil.copy(STAND_IN, self.root / "pretend/stand-in")
        shutil.copy(HERE / "pretend/konsave", self.root / "pretend/konsave")
        for name in ("stand-in", "konsave"):
            (self.root / "pretend" / name).chmod(0o755)
        (self.root / "pretend/calls").touch()
        (self.root / "pretend/calls").chmod(0o666)
        kernel = "linux-lts" if edition in ("server", "node") else "linux"
        try:
            self.run(["bash", "-c", f"chown -R {user}: /home/{user} && pacman -S base base-devel git networkmanager grub {kernel}"])
        except BaseException:
            self.remove()
            raise

    def run(self, command, check=True, **options):
        done = subprocess.run([*NAMESPACE, "--mount", "--net", "--uts", "--ipc", "--pid", "--fork", "--kill-child", "--",
                               "/bin/bash", "-c", ENTER, "enter", str(self.root), image(self.source), *map(str, command)],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600, **options)
        if check and done.returncode:
            raise AssertionError(f"{command} on the pretend {self.edition}: {done.returncode}\n{done.stdout[-4000:]}{done.stderr[-4000:]}")
        return done

    def install(self, check=True):
        """The way the ISO does it."""
        return self.run(["env", f"MODE={self.edition}", "KHIONE_PCI_DIR=/pretend/pci", "stdbuf", "-oL", "-eL", "bash", "/opt/khione/install.sh"], check)

    def files(self):
        """Everything on it, by path: (kind and permissions, owner, what's in it)."""
        script = r"""cd / && find etc usr/bin usr/lib/systemd usr/local usr/share var root home tmp -printf '%y%m|%u|%p|%l\n'
                     echo; find etc usr/local usr/share var root home -type f -exec sha256sum {} +"""
        listing, _, sums = self.run(["bash", "-c", script]).stdout.partition("\n\n")
        sums = {line[66:]: line[:64] for line in sums.splitlines()}
        found = {}
        for line in listing.splitlines():
            mode, owner, path, target = line.split("|")
            found[path] = (mode, owner, target or sums.get(path, ""))
        return found

    def text(self, name):
        return self.run(["cat", name]).stdout

    def copy(self):
        """Another one that's just like this."""
        twin = copy.copy(self)
        twin.root = Path(tempfile.mkdtemp(prefix=f"khione-pretend-{self.edition}-"))
        subprocess.run([*NAMESPACE, "cp", "-a", "--reflink=auto", f"{self.root}/.", str(twin.root)], check=True)
        return twin

    def started(self):
        """From now on it's a running computer, not one being installed from the ISO."""
        (self.root / "pretend/running").touch()

    def lose_power(self):
        """What a computer that goes off loses: files written since the last sync are there, with nothing in them.
        Those that khione_update.write makes are safe, as it waits for the disk. /tmp is only ever in memory."""
        script = """set -e; cd "$1"; find tmp -mindepth 1 -delete; safe=(); while read -r number; do safe+=(! -inum "$number"); done <pretend/on-disk
                    find boot etc usr/local usr/share var/lib home root -type f -newercm pretend/synced -size +0 "${safe[@]}" \\
                      ! -path 'var/lib/khione/before*/plan.json' ! -regex 'var/lib/khione/[^/]*' ! -path etc/khione/release \\
                      -print -exec truncate -s 0 {} +"""
        (self.root / "pretend/on-disk").touch()
        lost = subprocess.run([*NAMESPACE, "bash", "-c", script, "lose", str(self.root)], check=True, capture_output=True, text=True)
        return lost.stdout.splitlines()

    def calls(self):
        """Every use of a stand-in: (who, what)."""
        lines = (self.root / "pretend/calls").read_text().splitlines()
        return [tuple(line.split("\t", 1)) for line in lines]

    def path(self, name):
        return self.root / name.lstrip("/")

    def remove(self):
        subprocess.run([*NAMESPACE, "rm", "-rf", "--", str(self.root)], check=True)
