"""The graphical installer's own parts: khione-install, which puts Khione on a disk, khione-start, the
window before Calamares, and how Calamares is set up around them.

A reinstall with somebody's files kept is done for real, on a pretend computer (pretend_machine.py)
whose folder stands in for the disk. Test Lab does it on real ones.

    python3 -I tools/tests/test_installer.py -v
"""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pretend_machine as pretend

REPO = pretend.REPO
LIVE = REPO / "iso-common/airootfs"
PROGRAM = LIVE / "usr/local/bin/khione-install"
CALAMARES = LIVE / "etc/calamares"
CANT = pretend.missing()

sys.dont_write_bytecode = True
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(REPO / "payload/common/ui"))
try:
    from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QListWidget, QPushButton
except ImportError:
    QApplication = None


def load(path, name):
    module = types.ModuleType(name)
    SourceFileLoader(name, str(path)).exec_module(module)
    return module


ki = load(PROGRAM, "khione_install")


def quietly(function, *arguments, **options):
    """What it returns, and the lines it printed."""
    with contextlib.redirect_stdout(io.StringIO()) as said:
        returned = function(*arguments, **options)
    return returned, said.getvalue().splitlines()


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path


class Progress(unittest.TestCase):
    def test_the_parts_are_install_shs_own_and_only_go_up(self):
        sections = re.findall(r'section "([^"]+)"', (REPO / "payload/install.sh").read_text())
        self.assertEqual([part for part in ki.PARTS if part and part not in sections], [])
        order = [sections.index(part) for part in ki.PARTS if part]
        self.assertEqual(order, sorted(order))
        self.assertEqual(list(ki.PARTS.values()), sorted(set(ki.PARTS.values())))

    def test_what_pacman_says(self):
        packages = ki.Packages()
        said = [packages.line(line.strip()) for line in (
            "resolving dependencies...", "Packages (3) acl-2.4.0-1  base-3-2  gtk4-1:4.20-1", " acl-2.4.0-1-x86_64 downloading...",
            " gtk4-1:4.20-1-x86_64.pkg.tar.zst downloading...", " extra downloading...", "installing acl...", "reinstalling base...", "installing gtk4...")]
        self.assertEqual(said, ["", "", "Downloading acl", "Downloading gtk4", "", "Installing acl", "Installing base", "Installing gtk4"])
        self.assertAlmostEqual(packages.share(), 5 / 6)

    def test_the_bar_never_goes_back(self):
        lines = ["== System setup", "== Installing official packages", "Packages (2) a-1-1  b-1-1", " a-1-1-any downloading...",
                 "installing a...", "installing b...", "== Installing AUR packages", "==> Making package: yay 13-1 (Tue)",
                 "Packages (1) go-1-1", "installing go...", "==> Making package: millennium 2-1 (Tue)", "== Installing Flatpak packages",
                 "== Configuring services and firewall", "== Security hardening", "== Applying dotfiles", "== Installing Kara pager",
                 "== Applying default theme", "== Cleaning up", "== Taking the first picture of the system's files"]

        def follow(command, each):
            for line in lines:
                each(line)

        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ki, "follow", follow), mock.patch.object(ki, "INSTALLER", REPO / "payload/whats-new"):
            _, said = quietly(ki.system, Path(folder), "desktop")
        bar = [int(line.split()[1]) for line in said if line.startswith("%% ")]
        self.assertEqual(bar, sorted(bar))
        self.assertGreater(len(set(bar)), 9)
        self.assertIn("%% 40 Installing AUR packages", said)
        self.assertIn("Building millennium", said[[line.startswith("%% ") and "millennium" in line for line in said].index(True)])

    def test_a_piece_of_the_bar(self):
        def both():
            with ki.within(20, 60):
                ki.progress(50, "half")
                with ki.within(50, 100):
                    ki.progress(0, "inside")
            ki.progress(70, "after")
        self.assertEqual(quietly(both)[1], ["%% 40 half", "%% 40 inside", "%% 70 after"])


class Running(unittest.TestCase):
    def test_why_it_stopped(self):
        for script, why in (("echo 'error: failed to synchronize'; exit 1", "failed to synchronize"), ("echo '==> ERROR: no room'; exit 1", "no room"),
                            ("exit 3", "bash stopped with an error")):
            with self.assertRaises(ki.Stop) as stopped:
                quietly(ki.follow, ["bash", "-c", script], lambda line: None)
            self.assertEqual(str(stopped.exception), why)

    def test_colours_dont_hide_what_a_line_says(self):
        seen = []
        quietly(ki.follow, ["bash", "-c", r"printf '\e[1;34m==>\e[0m Making package: yay\n'"], seen.append)
        self.assertEqual(seen, ["==> Making package: yay"])

    def test_calamares_is_told_why(self):
        done = subprocess.run([sys.executable, "-I", PROGRAM, "unlock", "/dev/not-there"], capture_output=True, text=True, input="x")
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stderr, r"(?m)^%% error blkid stopped with an error$")


class HowItStarts(Folder):
    """What the start-up image and the start menu need for each kind of disk."""
    PLAIN = 'NAME="/dev/sda3" TYPE="part" UUID="r"\nNAME="/dev/sda" TYPE="disk" UUID=""\n'
    LOCKED = 'NAME="/dev/mapper/luks-l" TYPE="crypt" UUID="r"\n' + PLAIN.replace('"r"', '"l"')
    LVM = 'NAME="/dev/mapper/vg-root" TYPE="lvm" UUID="r"\nNAME="/dev/mapper/luks-l" TYPE="crypt" UUID="p"\n' + PLAIN.replace('"r"', '"l"')
    RAID = 'NAME="/dev/md0" TYPE="raid1" UUID="r"\n' + PLAIN

    def started_from(self, chain):
        with mock.patch.object(ki, "said", lambda *command: chain if command[0] == "lsblk" else "/dev/x\n"):
            return ki.started_from(self.root)

    def test_what_has_to_be_opened_first(self):
        self.assertEqual(self.started_from(self.PLAIN), ({}, [], []))
        self.assertEqual(self.started_from(self.LOCKED), ({"l": "luks-l"}, ["sd-encrypt"], ["cryptsetup"]))
        self.assertEqual(self.started_from(self.LVM), ({"l": "luks-l"}, ["sd-encrypt", "lvm2"], ["cryptsetup", "lvm2"]))
        self.assertEqual(self.started_from(self.RAID), ({}, ["mdadm_udev"], ["mdadm"]))

    def image(self, chain):
        self.write("etc/mkinitcpio.conf", "# HOOKS=(an example)\nHOOKS=(base udev)\n")
        self.write("etc/default/grub", 'GRUB_DEFAULT=0\nGRUB_CMDLINE_LINUX_DEFAULT="quiet"\nGRUB_CMDLINE_LINUX=""\n')
        with mock.patch.object(ki, "said", lambda *command: chain if command[0] == "lsblk" else "/dev/x\n"), mock.patch.object(ki, "run"):
            quietly(ki.start_up_image, self.root)
        return (self.root / "etc/mkinitcpio.conf").read_text().splitlines()[1], (self.root / "etc/default/grub").read_text().splitlines()

    def test_the_start_up_image_asks_for_the_password_with_the_right_keyboard(self):
        hooks, menu = self.image(self.LOCKED)
        self.assertRegex(hooks, r"^HOOKS=\(.* sd-vconsole block sd-encrypt filesystems fsck\)$")
        self.assertEqual(menu[1:], ['GRUB_CMDLINE_LINUX_DEFAULT="quiet"', 'GRUB_CMDLINE_LINUX="zswap.enabled=0 rd.luks.name=l=luks-l"'])
        self.assertEqual((self.root / "etc/vconsole.conf").read_text(), "KEYMAP=us\n")

    def test_the_chosen_keyboard_stays(self):
        self.write("etc/vconsole.conf", "KEYMAP=fr\n")
        hooks, menu = self.image(self.PLAIN)
        self.assertNotIn("encrypt", hooks)
        self.assertEqual(menu[2], 'GRUB_CMDLINE_LINUX="zswap.enabled=0"')
        self.assertEqual((self.root / "etc/vconsole.conf").read_text(), "KEYMAP=fr\n")

    def test_a_settings_file_that_changed_stops_it(self):
        path = self.write("grub", "SOMETHING=else\n")
        with self.assertRaisesRegex(ki.Stop, "grub isn't what it was"):
            ki.change(path, "^GRUB_CMDLINE_LINUX=.*", "x")

    def test_an_encrypted_disk_without_its_own_boot_is_refused_before_anything_is_installed(self):
        with mock.patch.object(ki, "started_from", return_value=({"l": "luks-l"}, ["sd-encrypt"], ["cryptsetup"])), mock.patch.object(ki, "ready") as ready:
            with self.assertRaisesRegex(ki.Stop, "/boot needs a partition of its own"):
                ki.base(self.root, "node")
        ready.assert_not_called()

    def test_the_wifi_comes_along_whatever_the_card_is_called(self):
        (self.root / "etc/NetworkManager/system-connections").mkdir(parents=True)
        self.write("live/Home.nmconnection", "[connection]\nid=Home\ninterface-name=wlan0\ntype=wifi\n")
        self.write("live/something else", "x")
        with mock.patch.object(ki, "NETWORKS", self.root / "live"):
            ki.bring_networks(self.root)
        [there] = (self.root / "etc/NetworkManager/system-connections").iterdir()
        self.assertEqual((there.name, there.read_text()), ("Home.nmconnection", "[connection]\nid=Home\ntype=wifi\n"))
        self.assertEqual(there.stat().st_mode & 0o777, 0o600)


class BiosAndUefi(Folder):
    def menu(self, uefi, boot="vfat", nvram=0):
        (self.root / "boot").mkdir(exist_ok=True)
        ran = []
        mounted = [str(self.root / "boot")] if boot else []

        def said(*command):
            if command[0] == "lsblk":
                return "/dev/md0 raid1\n/dev/sda2 part\n/dev/sda disk\n/dev/sdb2 part\n/dev/sdb disk\n"
            return f"{boot}\n" if "FSTYPE" in command else "/dev/md0\n"

        def tried(command, **_):
            ran.append(" ".join(map(str, command)))
            return types.SimpleNamespace(returncode=nvram)

        with (mock.patch.object(ki.Path, "exists", lambda path: uefi), mock.patch.object(ki, "mounted_in", lambda path: mounted),
              mock.patch.object(ki, "said", said), mock.patch.object(ki, "run", lambda *command: ran.append(" ".join(map(str, command)))),
              mock.patch.object(ki.subprocess, "run", tried)):
            quietly(ki.start_menu, self.root)
        self.assertTrue(ran.pop().endswith("grub-mkconfig -o /boot/grub/grub.cfg"))
        return [command.partition(" grub-install ")[2] for command in ran]

    def test_uefi_finds_it_by_name_and_in_the_usual_place(self):
        for nvram in (0, 1):  # some computers don't allow changes to their own list
            self.assertEqual(self.menu(True, nvram=nvram), [
                "--target=x86_64-efi --efi-directory=/boot --removable", "--target=x86_64-efi --efi-directory=/boot --bootloader-id=Khione"])

    def test_uefi_without_a_partition_for_it_is_refused(self):
        for boot in ("", "ext4"):
            with self.assertRaisesRegex(ki.Stop, "there isn't one"):
                self.menu(True, boot=boot)

    def test_before_uefi_it_goes_on_every_disk_of_a_raid(self):
        self.assertEqual(self.menu(False, boot=""), ["--target=i386-pc --recheck /dev/sda", "--target=i386-pc --recheck /dev/sdb"])


SAMES = ("etc/hostname", "etc/machine-id", "etc/vconsole.conf", "etc/fstab", "srv/films/film.txt", "games/save.txt", f"home/{pretend.USER}/Documents/letter.txt",
         "home/guest/note.txt", "etc/NetworkManager/system-connections/Home.nmconnection", "etc/ssh/ssh_host_ed25519_key", "var/lib/jellyfin/films.db",
         "etc/jellyfin/network.xml")


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class Reinstalled(unittest.TestCase):
    """A Server somebody lives on, with a new one put in its place."""
    LIVE = ("mount umount findmnt lsblk timedatectl pacman pacstrap arch-chroot systemctl fuser sync vgchange").split()

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="khione-reinstall-")
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        for name in cls.LIVE:
            (cls.folder / "bin").mkdir(exist_ok=True)
            (cls.folder / "bin" / name).symlink_to(pretend.HERE / "pretend/live-stand-in")
        cls.old = pretend.Machine("server")
        cls.addClassCleanup(cls.old.remove)
        cls.old.install()
        cls.move_in()
        cls.fresh = cls.nobodys()
        cls.addClassCleanup(cls.fresh.remove)

    @classmethod
    def move_in(cls):
        cls.old.run(["bash", "-euc", rf"""
            cd /home/{pretend.USER}
            mkdir -p Documents .config/kitty /srv/films /games /etc/NetworkManager/system-connections /home/guest
            echo letter >Documents/letter.txt; echo '# mine' >>.config/kitty/kitty.conf; echo mine >.config/somebodys-own.conf
            echo '[General]' >.config/kdeglobals
            chown -R {pretend.USER}: Documents .config
            echo 'guest:x:1001:1001:A Guest:/home/guest:/usr/bin/fish' >>/etc/passwd
            echo 'guest:$6$guests:20000:0:99999:7:::' >>/etc/shadow
            echo 'guest:x:1001:' >>/etc/group; echo 'guest:!::' >>/etc/gshadow
            sed -i 's/^video:.*/&guest/' /etc/group
            sed -i 's/^{pretend.USER}:!:/{pretend.USER}:$6$theirs:/; s/^root:!:/root:$6$roots:/' /etc/shadow
            echo note >/home/guest/note.txt; chown -R guest: /home/guest
            echo film >/srv/films/film.txt; echo save >/games/save.txt
            echo My-Server >/etc/hostname; echo 0123456789abcdef >/etc/machine-id; echo KEYMAP=fr >/etc/vconsole.conf
            printf 'UUID=root / ext4 defaults 0 1
UUID=esp /boot vfat umask=0077 0 2
' >/etc/fstab
            echo '[connection]' >/etc/NetworkManager/system-connections/Home.nmconnection
            chmod 600 /etc/NetworkManager/system-connections/Home.nmconnection
            echo key >/etc/ssh/ssh_host_ed25519_key; chmod 600 /etc/ssh/ssh_host_ed25519_key
            echo films >/var/lib/jellyfin/films.db; echo '<xml/>' >/etc/jellyfin/network.xml
            chown jellyfin: /var/lib/jellyfin/films.db /etc/jellyfin/network.xml
            touch /pretend/installed/cowsay
            rm -rf /boot; mkdir /boot
        """])

    @classmethod
    def nobodys(cls):
        """What pacstrap installs: a system without anybody on it. Its services get other numbers."""
        new = pretend.Machine("server")
        new.run(["bash", "-euc", rf"""
            rm -rf /home/{pretend.USER}
            sed -i '/^{pretend.USER}:/d' /etc/passwd /etc/group /etc/shadow /etc/gshadow
            echo wheel:x:998: >>/etc/group; echo 'wheel:!::' >>/etc/gshadow
            useradd -r somebody-else
            ln -sf /host/bin/gpasswd /usr/bin/gpasswd
            echo 'HOOKS=(base udev)' >/etc/mkinitcpio.conf
            echo 'GRUB_CMDLINE_LINUX=""' >>/etc/default/grub
            touch /boot/vmlinuz-linux-lts
            for unit in systemd-timesyncd.service fstrim.timer; do printf '[Install]\nWantedBy=multi-user.target\n' >/usr/lib/systemd/system/$unit; done
            for name in mkinitcpio locale-gen grub-install; do
              printf '#!/bin/bash
echo "$EUID	%s $*" >>/pretend/calls
[[ %s != mkinitcpio ]] || touch /boot/initramfs-linux-lts.img
' $name $name >/usr/bin/$name
              chmod 755 /usr/bin/$name
            done
        """])
        return new

    def setUp(self):
        self.machine = self.old.copy()
        self.addCleanup(self.machine.remove)
        self.esp = self.folder / self.id().rpartition(".")[2]
        (self.esp / "EFI").mkdir(parents=True)
        for name in ("vmlinuz-linux-lts", "vmlinuz-linux", "initramfs-linux.img", "amd-ucode.img"):
            (self.esp / name).write_text("old")

    def reinstall(self, what=("keep", "/dev/pretend1", ""), **env):
        calls = self.folder / "calls"
        calls.write_text("")
        driver = """
import sys, types
from importlib.machinery import SourceFileLoader
from pathlib import Path
sys.dont_write_bytecode = True
ki = types.ModuleType("ki")
SourceFileLoader("ki", sys.argv[1]).exec_module(ki)
ki.INSTALLER, ki.WORK, ki.NETWORKS = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[3], "none")
ki.ROOM = dict.fromkeys(ki.ROOM, float(sys.argv[4]))
ki.time.sleep = lambda seconds: None
try:
    ki.main(*sys.argv[5:])
except (ki.Stop, OSError, ki.subprocess.CalledProcessError) as why:
    sys.exit(f"%% error {why}")
"""
        done = subprocess.run([*pretend.NAMESPACE, "--mount", "--net", "--uts", "--ipc", "--pid", "--fork", "--kill-child", "--", "bash", "-c",
                               'mount -t proc proc /proc; exec python3 -I -c "$0" "$@"', driver, PROGRAM, pretend.image(), self.folder / "work",
                               env.pop("room", "0"), *what],
                              env={"PATH": f"{self.folder}/bin:/usr/bin", "DISK": str(self.machine.root), "ESP": str(self.esp), "NEW": str(self.fresh.root),
                                   "CALLS": str(calls), "ENTER": pretend.ENTER, **env}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
        self.said = done.stdout + done.stderr
        return done.returncode

    def about(self, *names):
        """Who owns them, who may do what, which file it is, and what's in it."""
        there = [name for name in names if (self.machine.root / name).exists() or True]
        return self.machine.run(["bash", "-c", 'for name; do stat -c "%n %U:%G %a" "$name"; cat "$name"; done', "_", *there], check=False).stdout

    def inode(self, name):
        return (self.machine.root / name).stat().st_ino

    def test_everything_of_theirs_is_there_and_the_rest_is_new(self):
        before, file = self.about(*SAMES), self.inode(f"home/{pretend.USER}/Documents/letter.txt")
        numbers = self.machine.text("/etc/passwd")
        code = self.reinstall()
        self.assertEqual(code, 0, self.said[-1500:])
        after = self.machine.text("/etc/passwd")
        with self.subTest("theirs"):
            self.assertEqual(self.about(*SAMES), before)
            self.assertEqual(self.inode(f"home/{pretend.USER}/Documents/letter.txt"), file)  # it never moved
        with self.subTest("a service with another number still owns its files"):
            [old], [new] = (re.findall("^jellyfin:x:(.+?):", text, re.M) for text in (numbers, after))
            self.assertNotEqual(old, new)
            self.assertIn("var/lib/jellyfin/films.db jellyfin:jellyfin", before)
        with self.subTest("people"):
            self.assertIn("guest:x:1001:1001:A Guest:/home/guest:/bin/bash\n", after)  # their shell isn't on it
            self.assertRegex(after, rf"(?m)^{pretend.USER}:x:1000:1000:")
            shadow = self.machine.text("/etc/shadow")
            for line in (f"{pretend.USER}:$6$theirs:", "guest:$6$guests:", "root:$6$roots:"):
                self.assertEqual(shadow.count(line), 1, line)
            groups = {line.split(":")[0]: line.split(":")[3].split(",") for line in self.machine.text("/etc/group").splitlines()}
            self.assertIn("guest", groups["video"])
            self.assertIn(pretend.USER, groups["wheel"])
        with self.subTest("the new system"):
            self.assertIn(f"VERSION={(REPO / 'payload/VERSION').read_text().strip()}\n", self.machine.text("/etc/khione/release"))
            self.assertIn("somebody-else", after)
        with self.subTest("the start menu and kernels"):
            self.assertEqual({path.name for path in self.esp.iterdir()}, {"EFI", "grub", "vmlinuz-linux-lts", "initramfs-linux-lts.img"})
            self.assertNotEqual((self.esp / "vmlinuz-linux-lts").read_text(), "old")
        with self.subTest("nothing is left over"):
            self.assertEqual([path.name for path in self.machine.root.glob(".khione*")], [])
            self.assertEqual(list((self.machine.root / "boot").iterdir()), [])
        with self.subTest("just in case"):
            [kept] = self.machine.run(["bash", "-c", "ls -d /var/lib/khione/before-reinstall-*"]).stdout.split()
            self.assertIn("root:root 700", self.about(kept))
            self.assertIn("jellyfin", self.machine.text(f"{kept}/etc/passwd"))
            self.assertEqual(self.machine.run(["ls", f"{kept}/usr"]).stdout.split(), ["local"])
            self.assertEqual(self.machine.run(["ls", f"{kept}/var/lib"]).stdout.split().count("pacman"), 0)
            [saved] = (self.machine.root / f"home/{pretend.USER}/.local/share/khione").glob("before-reinstall-*")
            self.assertIn("# mine", (saved / "kitty/kitty.conf").read_text())
            self.assertEqual((saved / "programs.txt").read_text(), "cowsay\n")
            self.assertIn(f"{pretend.USER}:{pretend.USER}", self.about(f"home/{pretend.USER}/.local/share/khione/{saved.name}/programs.txt"))
        with self.subTest("the bar"):
            bar = [int(line.split()[1]) for line in self.said.splitlines() if re.match(r"%% \d", line)]
            self.assertEqual((bar, bar[-1]), (sorted(bar), 100))

    def whole(self):
        """Everything on the disk but Khione's own part of the home folder, which installing it again fills up."""
        listing = self.machine.run(["bash", "-c", r"""cd / && find . -path ./proc -prune -o -path ./dev -prune -o -path ./host -prune -o -path ./pretend -prune -o \
            -path ./opt/khione -prune -o -path './home/tester/.*' -prune -o -printf '%p %y %m %U:%G %s %l\n' | sort"""]).stdout.splitlines()
        return listing, self.about(f"home/{pretend.USER}/.config/kitty/kitty.conf", f"home/{pretend.USER}/.config/kdeglobals", f"home/{pretend.USER}/.config/somebodys-own.conf")

    def test_one_that_fails_changes_nothing(self):
        before = self.whole()
        for broken in ("pacstrap *", "arch-chroot -S *", "arch-chroot * mkinitcpio -P", "arch-chroot * gpasswd -a guest video"):
            with self.subTest(broken):
                self.assertNotEqual(self.reinstall(BREAK=broken), 0)
                self.assertRegex(self.said, r"%% error \S")
                self.assertEqual(self.whole(), before)
                self.assertEqual((self.esp / "vmlinuz-linux-lts").read_text(), "old")
        self.assertEqual(self.reinstall(), 0, self.said[-1500:])  # and then it works after all

    def test_it_finds_what_is_on_the_disks(self):
        def block(name, kind, **more):
            return {"name": name, "type": "part", "fstype": kind, "uuid": f"of {name}", "size": 5 * 10**11, "model": None} | more

        blocks = self.folder / "blocks"
        blocks.write_text(json.dumps({"blockdevices": [
            block("/dev/pretend", None, type="disk", model="Pretend SSD ", children=[
                block("/dev/pretend0", "vfat"), block("/dev/pretend1", "ext4"), block("/dev/pretend2", "ext4"), block("/dev/pretend3", "crypto_LUKS"),
                block("/dev/pretend4", "crypto_LUKS", children=[block("/dev/mapper/open", "swap")])]),
            block("/dev/sr0", "iso9660", type="rom")]}))
        self.assertEqual(self.reinstall(("find",), BLOCKS=str(blocks)), 0, self.said)
        there = json.loads(self.said.splitlines()[0])
        [found], [locked] = there["found"], there["locked"]
        self.assertGreater(found.pop("free"), 0)
        self.assertEqual(found, {"device": "/dev/pretend1", "subvolume": "", "disk": "Pretend SSD", "size": 5 * 10**11, "edition": "server",
                                 "version": (REPO / "payload/VERSION").read_text().strip(), "user": pretend.USER, "name": "My-Server", "why_not": ""})
        self.assertEqual(locked, {"device": "/dev/pretend3", "uuid": "of /dev/pretend3", "disk": "Pretend SSD", "size": 5 * 10**11})
        self.assertRegex((self.folder / "calls").read_text(), "mount -o ro,noload /dev/pretend1 ")

    def test_btrfs_and_what_it_cant_work_with(self):
        self.machine.run(["bash", "-c", "mkdir /@ && mv /etc /@/etc && echo 'UUID=x /var ext4 defaults 0 2' >>/@/etc/fstab"])
        blocks = self.folder / "blocks"
        blocks.write_text(json.dumps({"blockdevices": [{"name": "/dev/pretend1", "type": "part", "fstype": "btrfs", "uuid": "x", "size": 1, "model": None}]}))
        self.assertEqual(self.reinstall(("find",), BLOCKS=str(blocks)), 0, self.said)
        [found] = json.loads(self.said.splitlines()[0])["found"]
        self.assertEqual((found["subvolume"], found["disk"]), ("@", "/dev/pretend1"))
        self.assertIn("It has /var on a partition of its own", found["why_not"])

    def test_there_has_to_be_room(self):
        before = self.whole()
        self.assertNotEqual(self.reinstall(room="1e9"), 0)
        self.assertIn("GB of room on the disk", self.said)
        self.assertEqual(self.whole(), before)


@unittest.skipUnless(QApplication, "PySide6 isn't installed")
class FirstWindow(Folder):
    """khione-start, with programs that say what the test wants."""
    KHIONE = {"device": "/dev/sda2", "subvolume": "@", "disk": "Some SSD", "size": 5 * 10**11, "free": 10**11, "edition": "ulw", "version": "4.1.0",
              "user": "ada", "name": "Old-Laptop", "why_not": ""}
    LOCKED = {"device": "/dev/sdb1", "uuid": "u", "disk": "Other SSD", "size": 2 * 10**12}

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["test"])
        cls.program = load(LIVE / "usr/local/bin/khione-start", "khione_start")

    def setUp(self):
        super().setUp()
        for name in ("settings", "bin"):
            (self.root / name).mkdir()
        for how in ("new", "keep"):
            self.write(f"settings/settings-{how}.conf", how)
        self.write("base.lst", "! model\n  pc105  Generic\n\n! layout\n  gb              English (UK)\n  fr              French\n  al              Albanian\n\n! variant\n  x  fr: X\n")
        self.says(nmcli="echo full", nm_online="true", khione_install="""echo '{"found": [], "locked": []}'""", calamares="true", setxkbmap="true", systemctl="true")
        for patch in (mock.patch.dict(os.environ, {"PATH": f"{self.root}/bin:/usr/bin", "HERE": str(self.root)}),
                      mock.patch.object(self.program, "SETTINGS", self.root / "settings"), mock.patch.object(self.program, "LOOK", CALAMARES / "branding/khione"),
                      mock.patch.object(self.program, "KEYBOARDS", self.root / "base.lst"), mock.patch.object(self.program, "CHOSEN", self.root / "run/keep.json")):
            patch.start()
            self.addCleanup(patch.stop)

    def says(self, **programs):
        for name, script in programs.items():
            path = self.write(f"bin/{name.replace('_', '-')}", f'#!/bin/bash\necho "${{0##*/}} $*" >>"$HERE/calls"\n{script}\n')
            path.chmod(0o755)

    def there(self, *found, locked=()):
        self.says(khione_install=f"[[ $1 != unlock ]] || {{ read -r typed; [[ $typed == right ]]; exit; }}\ncat <<'E'\n{json.dumps({'found': found, 'locked': locked})}\nE")

    def calls(self):
        return (self.root / "calls").read_text().splitlines()

    def open(self):
        self.window = self.program.Start()
        self.window.show()
        self.addCleanup(self.window.deleteLater)

    def until(self, wanted):
        """Waits until this text is somewhere in the window, or a function says yes."""
        for _ in range(600):
            self.app.processEvents()
            if wanted() if callable(wanted) else wanted in self.text():
                return
            self.program.QThread.msleep(10)
        self.fail(f"it never came to {wanted}. It says: {self.text()}")

    def parts(self, kind):
        page = self.window.pages.currentWidget()
        return [part for part in page.findChildren(kind) if part.isVisibleTo(page)]

    def text(self):
        return "\n".join(label.text() for label in self.parts(QLabel))

    def button(self, name):
        return next(button for button in self.parts(QPushButton) if button.text() == name)

    def test_with_nothing_there_it_goes_straight_to_the_installer(self):
        self.open()
        self.until("The installer was closed")
        self.assertIn("calamares ", self.calls())
        self.assertEqual((self.root / "settings/settings.conf").read_text(), "new")
        self.button("Start again").click()
        self.until(lambda: self.calls().count("calamares ") == 2)
        self.until("The installer was closed")
        self.button("Turn off this computer").click()
        self.assertIn("systemctl poweroff", self.calls())

    def test_a_search_that_breaks_doesnt_stop_an_install(self):
        self.says(khione_install="exit 1")
        self.open()
        self.until("The installer was closed")

    def test_escape_doesnt_leave_an_empty_screen(self):
        self.open()
        self.until("The installer was closed")
        self.window.reject()
        self.assertTrue(self.window.isVisible())

    def test_one_that_is_there_can_be_reinstalled(self):
        self.there(self.KHIONE)
        self.open()
        self.until("Khione ULW 4.1.0, on Old-Laptop")
        self.assertIn("ada's, on Some SSD (500 GB)", self.text())
        self.assertNotIn("calamares ", self.calls())
        self.button("Reinstall and keep my files").click()
        self.until(lambda: "calamares " in self.calls())
        self.assertEqual(json.loads((self.root / "run/keep.json").read_text()), ["/dev/sda2", "@"])
        self.assertEqual((self.root / "settings/settings.conf").read_text(), "keep")

    def test_or_left_alone(self):
        self.there(self.KHIONE)
        self.open()
        self.until("There's something here already")
        self.button("Install from the start").click()
        self.until(lambda: "calamares " in self.calls())
        self.assertEqual((self.root / "settings/settings.conf").read_text(), "new")
        self.assertFalse((self.root / "run/keep.json").exists())

    def test_one_that_cant_be_reinstalled_says_why(self):
        self.there(self.KHIONE | {"why_not": "It has /var on a partition of its own."})
        self.open()
        self.until("It has /var on a partition of its own.")
        self.assertFalse(self.button("Reinstall and keep my files").isEnabled())
        self.assertTrue(self.button("Install from the start").isEnabled())

    def test_a_disk_with_a_password(self):
        self.there(locked=[self.LOCKED])
        self.open()
        self.until("Is there a Khione here already?")
        self.assertIn("Other SSD (2.0 TB)", self.text())
        [keyboard] = self.parts(QComboBox)
        self.assertEqual([keyboard.itemText(each) for each in range(keyboard.count())], ["Albanian", "English (UK)", "French"])
        self.assertEqual(keyboard.currentText(), "English (UK)")
        keyboard.setCurrentText("French")
        self.assertEqual([call for call in self.calls() if call.startswith("setxkbmap")], ["setxkbmap gb", "setxkbmap fr"])
        [password] = self.parts(QLineEdit)
        self.assertEqual(password.echoMode(), QLineEdit.EchoMode.Password)
        password.setText("wrong")
        self.button("Unlock").click()
        self.until("That password doesn't open the disk.")
        self.assertEqual(self.parts(QComboBox)[0].currentText(), "French")
        self.parts(QLineEdit)[0].setText("right")
        self.there(self.KHIONE)
        self.says(khione_install=(self.root / "bin/khione-install").read_text().partition("calls\"\n")[2])
        self.button("Unlock").click()
        self.until("Khione ULW 4.1.0")
        self.assertNotIn("right", "".join(self.calls()))  # other programs can see what a command is given

    WIFI = r"""case "$*" in
      *connectivity*) [[ -e $HERE/online ]] && echo full || echo none ;;
      *"wifi list"*) printf 'Weak:20:WPA2\nHome:70:WPA2 WPA3\nHome:90:WPA2\nCaf\\:e:50:\n::WPA2\n' ;;
      *"wifi connect Home password right"*) touch "$HERE/online" ;;
      *"wifi connect Caf:e"*) ;;
      *"wifi connect Secret password right hidden yes"*) touch "$HERE/online" ;;
      *"wifi connect"*) echo "Error: Connection activation failed: Secrets were required, but not provided." >&2; exit 4 ;;
      *"-f TYPE device"*) printf 'wifi\nethernet\n' ;;
    esac"""

    def wifi(self, name, password=None):
        [networks] = self.parts(QListWidget)
        self.until(lambda: networks.count() > 1)
        networks.setCurrentRow(next(row for row in range(networks.count()) if networks.item(row).text().startswith(name)))
        fields = {field.placeholderText(): field for field in self.parts(QLineEdit)}
        if password is not None:
            fields["Password"].setText(password)
        return fields

    def test_wifi(self):
        self.says(nm_online="exit 1", nmcli=self.WIFI)
        self.open()
        self.until("Connect to the internet")
        self.assertFalse(self.button("Connect").isEnabled())
        self.assertEqual([networks.item(0).text() for networks in self.parts(QListWidget)], ["Looking for networks..."])
        self.wifi("Home", "wrong")
        [networks] = self.parts(QListWidget)
        self.assertEqual([networks.item(row).text() for row in range(networks.count())],
                         ["Home   90%", "Caf:e   50%   no password", "Weak   20%", self.program.OTHER])
        self.window.fill([("Home", 90, True)])  # another search was still going
        self.assertFalse(self.button("Connect").isEnabled())
        self.wifi("Home", "wrong")
        self.button("Connect").click()
        self.until("Home didn't let this computer in. Is the password right?")
        self.assertNotIn("Password", self.wifi("Caf:e"))  # it doesn't have one
        self.button("Connect").click()
        self.until("Caf:e is connected, but there's no internet behind it.")
        self.wifi("Home", "right")
        self.button("Connect").click()
        self.until("The installer was closed")

    def test_wifi_that_hides_its_name(self):
        self.says(nm_online="exit 1", nmcli=self.WIFI)
        self.open()
        self.until("Connect to the internet")
        self.wifi(self.program.OTHER, "right")["Name of the network"].setText("Secret")
        self.button("Connect").click()
        self.until("The installer was closed")

    def test_a_cable_plugged_in_meanwhile(self):
        self.says(nm_online="exit 1", nmcli=self.WIFI)
        self.open()
        self.until("Connect to the internet")
        (self.root / "online").touch()
        self.window.again.setInterval(10)
        self.until("The installer was closed")

    def test_without_any_wifi(self):
        self.says(nm_online="exit 1", nmcli="[[ $* != *'-f TYPE'* ]] || echo ethernet")
        self.open()
        self.until("This computer has no Wi-Fi that works here, so it needs a cable.")


class InCalamares(Folder):
    """The step that runs khione-install, with a stand-in for Calamares."""

    def step(self, step, script="", **known):
        self.write("khione-install", f"#!/bin/bash\necho \"$@\" >{self.root}/asked\n{script}\n").chmod(0o755)
        shown = []
        fake = types.SimpleNamespace(
            job=types.SimpleNamespace(configuration={"step": step}, setprogress=lambda share: shown.append((share, module.pretty_status_message()))),
            globalstorage=types.SimpleNamespace(value=({"rootMountPoint": str(self.root), "packagechooser_edition": "Khione ULW, named My-PC-2"} | known).get),
            utils=types.SimpleNamespace(debug=lambda text: None))
        source = (LIVE / "usr/lib/calamares/modules/khione/main.py").read_text()
        source = source.replace("/usr/local/bin/khione-install", f"{self.root}/khione-install").replace("/run/khione-install", str(self.root))
        with mock.patch.dict(sys.modules, libcalamares=fake):
            module = types.ModuleType("step")
            exec(source, module.__dict__)
            self.name = module.pretty_name()
            return module.run(), shown

    def asked(self):
        return (self.root / "asked").read_text().split()

    def test_what_is_run_for_each_step(self):
        (self.root / "etc").mkdir()
        self.write("keep.json", '["/dev/sda2", "@"]')
        for step, wanted in {"base": ["base", str(self.root), "ulw"], "boot": ["boot", str(self.root)], "system": ["system", str(self.root), "ulw"],
                             "keep": ["keep", "/dev/sda2", "@"]}.items():
            self.assertEqual(self.step(step), (None, []))
            self.assertEqual(self.asked(), wanted)
            self.assertTrue(self.name)
        self.assertEqual((self.root / "etc/hostname").read_text(), "My-PC-2\n")

    def test_the_bar_says_what_is_being_done(self):
        _, shown = self.step("base", "echo '%% 5 Getting ready'; echo '50% of something'; echo '%% 40 Installing gtk4'")
        self.assertEqual(shown, [(0.05, "Getting ready"), (0.4, "Installing gtk4")])

    def test_what_went_wrong_reaches_the_last_page(self):
        self.assertEqual(self.step("base", "echo '%% error failed to synchronize' >&2; exit 1")[0], ("Khione couldn't be installed", "Failed to synchronize"))
        self.assertEqual(self.step("base", "exit 1")[0], ("Khione couldn't be installed", "It stopped without saying why."))


class Settings(unittest.TestCase):
    """That Calamares finds everything its settings name, and Khione's steps get what they need."""

    @classmethod
    def setUpClass(cls):
        try:
            import yaml
        except ImportError:
            raise unittest.SkipTest("PyYAML isn't installed") from None
        cls.settings = {how: yaml.safe_load((CALAMARES / f"settings-{how}.conf").read_text()) for how in ("new", "keep")}
        cls.modules = {path.name: yaml.safe_load(path.read_text()) or {} for path in (CALAMARES / "modules").iterdir()}

    def used(self, how):
        return [module for part in self.settings[how]["sequence"] for modules in part.values() for module in modules]

    def test_the_recipe_builds_just_the_modules_that_are_used(self):
        built = re.search(r"_modules=\(([^)]+)\)", (REPO / "iso-common/calamares/PKGBUILD").read_text())[1].split()
        ours = [path.name for path in (LIVE / "usr/lib/calamares/modules").iterdir()]
        self.assertEqual(sorted({module.partition("@")[0] for how in self.settings for module in self.used(how)}), sorted([*built, *ours]))

    def test_every_settings_file_is_used(self):
        wanted = set()
        for how, settings in self.settings.items():
            named = {f"{each['module']}@{each['id']}": each for each in settings["instances"]}
            self.assertEqual(set(named), {module for module in self.used(how) if "@" in module})
            wanted |= {each["config"] for each in named.values()} | {f"{module}.conf" for module in self.used(how) if "@" not in module}
            self.assertTrue(all(1 <= each.get("weight", 1) <= 100 for each in named.values()))  # more is cut off
        self.assertEqual(set(self.modules) - wanted, set())
        self.assertEqual({name for name in wanted - set(self.modules)}, {"hwclock.conf", "summary.conf"} & wanted)

    def test_the_order_of_a_new_install(self):
        order = self.used("new")
        for first, then in (("partition", "mount"), ("mount", "khione@base"), ("khione@base", "users"), ("keyboard", "khione@boot"), ("fstab", "khione@boot"),
                            ("users", "khione@system"), ("khione@boot", "khione@system"), ("khione@system", "umount")):
            last = len(order) - 1 - order[::-1].index(first)
            self.assertLess(last, len(order) - 1 - order[::-1].index(then), f"{first} before {then}")

    def test_the_edition_page_gives_the_step_what_it_can_read(self):
        page = (CALAMARES / "branding/khione/edition.qml").read_text()
        offered = dict(re.findall(r'id: "(\w+)", name: "([\w-]+)"', page))
        self.assertEqual({name.lower(): hostname for name, hostname in offered.items()}, {name: about[1] for name, about in ki.EDITIONS.items()})
        self.assertRegex(self.modules["edition.conf"]["packageChoice"], r"^Khione (\w+), named ([A-Za-z0-9-]+)$")

    def test_its_pictures_are_there(self):
        brand = CALAMARES / "branding/khione"
        for path in [*brand.glob("*.qml"), brand / "stylesheet.qss"]:
            for name in re.findall(r'(?:url\(|"file://)(/[^)"]+\.\w+)', path.read_text()):
                here = LIVE / name.lstrip("/")
                if name.startswith("/root/installer-src/"):
                    here = REPO / name.removeprefix("/root/installer-src/")
                self.assertTrue(here.exists(), name)
        wallpapers = re.findall(r'"((?:desktop|server|node|ulw)/[^"]+)"', "".join(path.read_text() for path in brand.glob("*.qml")))
        self.assertGreater(len(wallpapers), 6)
        for name in wallpapers:
            self.assertTrue((REPO / "payload/editions" / name).is_file(), name)
        for name in ("logo.png", "icon.png"):
            self.assertEqual((brand / name).read_bytes()[:4], b"\x89PNG")


if __name__ == "__main__":
    unittest.main()
