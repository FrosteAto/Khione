"""Tests for install steps in payload/common/lib (common.sh and security.sh) that once went wrong unnoticed on
a fresh install: the firewall that never came on, and AUR apps that were left out.

    python3 -I tools/tests/test_install_steps.py -v
"""
import json
import os
import shlex
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMMON = REPO / "payload/common/lib/common.sh"
SECURITY = REPO / "payload/common/lib/security.sh"
UFW_CONF = "# Set to yes to start on boot.\nENABLED=no\n\nLOGLEVEL=low\n"


class Steps(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.calls = self.folder / "calls"
        self.calls.touch()

    def bash(self, script, **env):
        result = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail; source "{COMMON}"; {script}'],
                                capture_output=True, text=True,
                                env={"PATH": "/usr/bin:/bin", "CALLS": str(self.calls), **env})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout


class Yamis(Steps):
    def install(self, archive):
        """With /usr/share/icons in the test's own folder, and icons from before in it."""
        old = self.folder / "icons/YAMIS/old.svg"
        old.parent.mkdir(parents=True, exist_ok=True)
        old.touch()
        said = self.bash(f"""sudo() {{ "$@"; }}
                             eval "$(declare -f install_yamis | sed 's|/usr/share|{self.folder}|g')"; install_yamis file://{archive}""")
        return said, sorted(path.name for path in (self.folder / "icons/YAMIS").iterdir()), [path.name for path in (self.folder / "icons").iterdir()]

    def packed(self, name):
        (self.folder / "dirn-typo-123").mkdir()
        (self.folder / "dirn-typo-123" / name).touch()
        subprocess.run(["tar", "-czf", "new.tar.gz", "dirn-typo-123"], cwd=self.folder, check=True)
        return self.folder / "new.tar.gz"

    def test_the_newest_takes_the_place_of_the_old(self):
        said, icons, folders = self.install(self.packed("index.theme"))
        self.assertNotIn("WARNING", said)
        self.assertEqual((icons, folders), (["index.theme"], ["YAMIS"]))

    def test_the_old_stay_when_it_cant_be_downloaded_or_isnt_icons(self):
        for archive in (self.folder / "missing", self.packed("readme.md")):
            with self.subTest(archive.name):
                said, icons, folders = self.install(archive)
                self.assertIn("WARNING: couldn't download the newest YAMIS", said)
                self.assertEqual((icons, folders), (["old.svg"], ["YAMIS"]))


class Firewall(Steps):
    # sudo runs only sed, and writes everything else down.
    STUBS = """
      sudo() { if [[ $1 == sed ]]; then "$@"; else echo "$*" >>"$CALLS"; fi; }
      ip() { :; }
      RULES=(); LAN=()
    """

    def configure(self, chroot, kernel=""):
        conf = self.folder / "ufw.conf"
        conf.write_text(UFW_CONF)
        self.bash(f"{self.STUBS} in_chroot() {{ {chroot}; }}; {kernel} configure_firewall RULES LAN",
                  KHIONE_UFW_CONF=str(conf))
        return conf.read_text()

    def test_an_install_from_the_iso_turns_it_on_for_the_first_boot(self):
        self.assertEqual(self.configure("true"), UFW_CONF.replace("=no", "=yes"))
        self.assertNotIn("enable", self.calls.read_text())  # would touch the installer's own kernel

    def test_so_does_one_whose_kernel_was_just_replaced(self):
        self.assertIn("ENABLED=yes", self.configure("false", "uname() { echo not-installed; };"))
        self.assertNotIn("enable", self.calls.read_text())

    @unittest.skipUnless(Path("/lib/modules", os.uname().release).is_dir(), "kernel was just updated")
    def test_on_a_running_system_ufw_does_it_itself(self):
        self.configure("false")
        self.assertIn("ufw --force enable", self.calls.read_text())

    def rules(self, ip):
        """Who may use a port that's only for the LAN, when `ip` gives these answers."""
        (self.folder / "ufw.conf").write_text(UFW_CONF)
        self.bash(f"""{self.STUBS} ip() {{ case "$*" in {ip} *) return 1 ;; esac; }}
                      in_chroot() {{ true; }}; RULES=(22/tcp); LAN=(80/tcp); configure_firewall RULES LAN 10.73.0.0/24""",
                  KHIONE_UFW_CONF=str(self.folder / "ufw.conf"))
        return [line.split(" from ")[1].split()[0] for line in self.calls.read_text().splitlines() if "port 80 " in line]

    def test_the_lans_rules_are_for_the_lan_and_the_vpn(self):
        self.assertEqual(self.rules("*default*) echo default via 192.168.7.1 dev eth0 ;; *'dev eth0'*) echo 192.168.7.0/24 proto kernel ;;"),
                         ["192.168.7.0/24", "10.73.0.0/24"])

    def test_without_a_network_they_are_for_private_addresses_not_everyone(self):
        self.assertEqual(self.rules(""), ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "10.73.0.0/24"])


class AurPackages(Steps):
    def install(self, failures):
        """failures: how many times each package fails before it works."""
        for name, count in failures.items():
            (self.folder / name).write_text(str(count))
        script = f"""
          sleep() {{ echo "sleep" >>"$CALLS"; }}
          sudo() {{
            local name="${{@: -1}}" left
            echo "$name" >>"$CALLS"
            left=$(<"{self.folder}/$name")
            echo $((left - 1)) >"{self.folder}/$name"
            ((left <= 0))
          }}
          PACKAGES=({' '.join(failures)}); install_aur_packages tester PACKAGES
        """
        return self.bash(script), self.calls.read_text().split()

    def test_nothing_is_repeated_when_all_goes_well(self):
        output, calls = self.install({"one": 0, "two": 0})
        self.assertEqual(calls, ["one", "two"])
        self.assertNotIn("AUR failures", output)

    def test_a_failed_one_gets_two_more_tries_after_the_rest(self):
        output, calls = self.install({"one": 2, "two": 0})
        self.assertEqual([call for call in calls if call != "sleep"], ["one", "two", "one", "one"])
        self.assertNotIn("AUR failures", output)

    def test_one_that_never_works_is_named_and_doesnt_stop_the_install(self):
        output, _ = self.install({"one": 99, "two": 0})
        self.assertIn("AUR failures:\n - one\n", output)

    def test_only_the_package_that_was_asked_for_is_built(self):
        """yay builds octopi-git, somebody else's, when the AUR doesn't answer for octopi. This one always does."""
        for name, holds in {"octopi-git": ["octopi-git"], "bouncer": ["bouncer-iptables", "bouncer-nftables"]}.items():
            (self.folder / name).mkdir()
            (self.folder / name / ".SRCINFO").write_text(
                f"pkgbase = {name}\n\tprovides = octopi\n\n" + "".join(f"pkgname = {each}\n\n" for each in holds))
        yay = self.folder / "yay"
        yay.write_text(f"""#!/bin/bash
          while [[ $1 == -* ]]; do
            case $1 in --editor=*) editor=${{1#*=}} ;; --editorflags=*) flags=${{1#*=}} ;; esac
            shift
          done
          "$editor" $flags "{self.folder}/qt-sudo/PKGBUILD" "{self.folder}/$GIVES/PKGBUILD" || exit 1
          echo "$1" >>"$CALLS"
        """)
        yay.chmod(0o755)
        for wanted, gives, failures in (("octopi", "octopi-git", "AUR failures:\n - octopi\n"),
                                        ("bouncer-nftables", "bouncer", "")):
            output = self.bash(f"""sleep() {{ :; }}; sudo() {{ shift 2; "$@"; }}; PATH="{self.folder}:$PATH"
                                   PACKAGES=({wanted}); install_aur_packages tester PACKAGES""", GIVES=gives)
            self.assertEqual(output.partition("AUR failures")[1:], ("AUR failures", failures[12:]) if failures else ("", ""))
        self.assertEqual(self.calls.read_text().split(), ["bouncer-nftables"])

    def test_flatpaks_go_the_same_way(self):
        output = self.bash("""
          sleep() { :; }
          flatpak() { echo "${@: -1}" >>"$CALLS"; [[ ${@: -1} != *bad* ]]; }
          APPS=(org.good.App org.bad.App); install_flatpak_packages APPS""")
        self.assertEqual(self.calls.read_text().split(), ["org.good.App", *["org.bad.App"] * 3])
        self.assertIn("Flatpak failures:\n - org.bad.App\n", output)


class UserServices(Steps):
    GUARDS = REPO / "payload/common/theming-guards"

    def test_each_goes_with_the_target_it_names(self):
        for name in ("betterdiscord-guard", "discord-launcher-guard"):
            source = self.GUARDS / name
            self.bash(rf'''sudo() {{ shift 2; "${{@//\/home\/tester/{self.folder}}}"; }}
              install_user_systemd_guard tester "{source}.sh" "{source}.path" "{source}.service"''')
        units = self.folder / ".config/systemd/user"
        links = {str(link.relative_to(units)) for link in units.glob("*.wants/*") if link.resolve().is_file()}
        self.assertEqual(links, {
            "default.target.wants/betterdiscord-guard.path", "default.target.wants/discord-launcher-guard.path",
            "graphical-session.target.wants/betterdiscord-guard.service",
            "graphical-session.target.wants/discord-launcher-guard.service"})

    def test_none_waits_for_the_desktop_while_the_desktop_waits_for_it(self):
        for unit in (REPO / "payload").rglob("*.service"):
            text = unit.read_text()
            if "WantedBy=default.target" in text:
                self.assertNotIn("After=graphical-session.target", text, unit)


class PackageBuilds(Steps):
    def test_go_works_on_the_disk_and_nothing_makes_a_debug_package(self):
        conf = self.folder / "khione.conf"
        self.bash('sudo() { if [[ $1 == install ]]; then cat >"$OUT"; fi; }; configure_package_builds', OUT=str(conf))
        shown = subprocess.run(["bash", "-c", f'HOME=/home/x; OPTIONS=(strip debug lto); source "{conf}"; '
                                'echo "$GOPATH $GOTMPDIR ${OPTIONS[-1]}"'],
                               capture_output=True, text=True, env={"PATH": "/usr/bin"}).stdout
        self.assertEqual(shown, "/home/x/.cache/go /var/tmp !debug\n")


class CleaningUp(Steps):
    """At the end of an install, and once a week from then on."""
    TIDY = REPO / "payload/common/packages/khione-tidy-packages"

    def make(self, *paths):
        for path in paths:
            file = self.folder / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("x")

    def left(self):
        return {str(p.relative_to(self.folder)) for p in self.folder.rglob("*") if p.is_file() and p != self.calls}

    def test_an_install_from_the_iso_leaves_nothing_behind(self):
        self.make("cache/firefox-1-x86_64.pkg.tar.zst", ".cache/yay/aide/PKGBUILD", ".cache/yay/vcs.json",
                  ".cache/go/pkg/mod/x.go", ".cargo/registry/x", ".bun/install/x", ".cache/mesa/shader", ".cargo-notes")
        clean = r"""
          pacman() { printf 'go\nrust\n'; }
          sudo() { if [[ $1 == pacman ]]; then echo "$*" >>"$CALLS"; else "${@/\/var\/cache\/pacman\/pkg/$HERE/cache}"; fi; }
          USER_HOME="$HERE"; clean_up_after_install"""
        self.bash("in_chroot() { false; };" + clean, HERE=str(self.folder))
        self.assertEqual(len(self.left()), 8, "On a PC that was there already, it may be somebody's")
        self.bash("in_chroot() { true; };" + clean, HERE=str(self.folder))
        self.assertEqual(self.left(), {".cache/yay/vcs.json", ".cache/mesa/shader", ".cargo-notes"})
        self.assertEqual(self.calls.read_text(), "pacman -Rns --noconfirm go rust\n")

    def weekly(self, building=False):
        """Runs khione-tidy-packages with this folder as the home of the only person there is."""
        code = self.TIDY.read_text()
        for name, body in {
            "getent": f"echo 'root:x:0:0::/root:/bin/bash'; echo 'someone:x:1000:1000::{self.folder}:/bin/bash'",
            "setpriv": 'shift 3; exec "$@"', "paccache": 'echo "paccache $*" >>"$CALLS"',
            "pgrep": "exit " + ("0" if building else "1")}.items():
            stub = self.folder / "bin" / name
            stub.parent.mkdir(exist_ok=True)
            stub.write_text(f"#!/bin/bash\n{body}\n")
            stub.chmod(0o755)
        self.assertIn("/var/lib/pacman/db.lck", code)
        done = subprocess.run(["bash", "-c", code.replace("/var/lib/pacman/db.lck", f"{self.folder}/db.lck")],
                              capture_output=True, text=True,
                              env={"PATH": f"{self.folder}/bin:/usr/bin", "CALLS": str(self.calls)})
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def test_every_week_old_builds_go_and_new_ones_stay(self):
        self.make(".cache/yay/old/src/x", ".cache/yay/new/src/x", ".cache/yay/vcs.json", ".cache/go/pkg/mod/x.go")
        (self.folder / ".cache/go/pkg/mod").chmod(0o555)  # as Go leaves it
        os.utime(self.folder / ".cache/yay/old", (0, 0))
        self.weekly()
        self.assertEqual({p for p in self.left() if p.startswith(".cache")}, {".cache/yay/new/src/x", ".cache/yay/vcs.json"})
        self.assertEqual(self.calls.read_text(), "paccache -rk2\npaccache -ruk0\n")

    def test_not_while_something_is_being_installed(self):
        self.make(".cache/go/x")
        self.assertIn("next week", self.weekly(building=True))
        self.make("db.lck")
        self.assertIn("next week", self.weekly())
        self.assertIn(".cache/go/x", self.left())
        self.assertEqual(self.calls.read_text(), "")


class FileWatcher(Steps):
    """AIDE, which compares the system's files with a picture of them every day."""
    SECURITY = REPO / "payload/common/lib/security.sh"

    def test_the_picture_is_the_last_thing_an_install_does(self):
        steps = [line.strip() for line in (REPO / "payload/install.sh").read_text().splitlines()]
        after = steps[steps.index("take_file_integrity_baseline") + 1:]
        self.assertEqual([step for step in after if step.startswith(("configure_", "install_", "apply_"))], [])

    def test_a_restart_does_not_look_like_a_change(self):
        conf = self.folder / "aide.conf"
        conf.write_text("/usr      NORMAL\n/boot                               NORMAL\n")
        self.bash(f"""
          source "{self.SECURITY}"
          aide() {{ echo "the picture was taken too early"; exit 1; }}
          sudo() {{ [[ $1 == systemctl ]] || "${{@//\\/etc\\/aide.conf/{conf}}}"; }}
          EXTRA=("/var/lib/some app")
          configure_file_integrity_monitoring EXTRA""")
        text = conf.read_text()
        self.assertIn("/usr      NORMAL\n/boot DATAONLY\n", text)
        self.assertIn("/var/lib/some\\ app NORMAL\n", text)


class Docker(Steps):
    """Its settings, which somebody may have added to."""

    def harden(self, before=None):
        conf = self.folder / "daemon.json"
        if before is not None:
            conf.write_text(before)
        said = self.bash(f"""source <(sed 's#/etc/docker#{self.folder}#g' "{SECURITY}")
            sudo() {{ "$@"; }}; docker() {{ :; }}; systemctl_live() {{ echo "$*" >>"$CALLS"; }}
            configure_docker_daemon_hardening""")
        return conf.read_text(), said

    def test_khiones_go_in_beside_what_was_there(self):
        for before in (None, "", "\n", "{}"):  # an empty one is what an earlier Khione could leave
            with self.subTest(before):
                self.assertEqual(json.loads(self.harden(before)[0])["log-opts"], {"max-size": "10m", "max-file": "3"})
        after = json.loads(self.harden('{"icc": true, "dns": ["9.9.9.9"], "log-opts": {"max-file": "9"}}')[0])
        self.assertEqual(after, {"icc": True, "dns": ["9.9.9.9"], "log-opts": {"max-file": "9", "max-size": "10m"},
                                 "no-new-privileges": True, "log-driver": "json-file"})

    def test_a_mistake_in_them_is_left_and_doesnt_stop_the_rest(self):
        for before in ('{"icc": true,}', "[]"):
            with self.subTest(before):
                self.calls.write_text("")
                after, said = self.harden(before)
                self.assertEqual(after, before)
                self.assertIn("WARNING: There's a mistake in", said)
                self.assertEqual(self.calls.read_text(), "", "Docker goes on with what it has")


class DailyUpdate(Steps):
    """It waits until somebody has read Arch's news. informant's own check only holds it up for a night."""
    NEWS = "\x1b[1m0: Something needs doing by hand\x1b[0m   Sat, 26 Dec 2026\n"

    def asks(self):
        """What the service asks before it starts."""
        self.bash(f"""source <(sed 's#/etc/systemd/system#{self.folder}#g; s#/usr/local/bin#{self.folder}#g' "{SECURITY}")
            sudo() {{ [[ "$1" == informant ]] || "$@"; }}; informant() {{ :; }}; updating() {{ false; }}
            switch_on() {{ :; }}; systemctl() {{ :; }}; arch-audit() {{ :; }}
            configure_auto_updates""")
        service = (self.folder / "khione-auto-update.service").read_text()
        asks = [shlex.split(line.partition("=")[2]) for line in service.splitlines() if line.startswith("ExecCondition=")]
        self.assertEqual(len(asks), 3)
        return asks

    def goes_ahead(self, news):
        ask = self.asks()[1]
        (self.folder / "informant").write_text(f'#!/bin/bash\necho "$*" >>"$CALLS"\n[[ "$1" == list ]] && cat "{self.folder}/news"\n')
        (self.folder / "informant").chmod(0o755)
        (self.folder / "news").write_text(news)
        done = subprocess.run(ask, capture_output=True, text=True, env={"PATH": f"{self.folder}:/usr/bin", "CALLS": str(self.calls)})
        self.assertEqual(self.calls.read_text(), "list --unread\n", "`check` would take it for read")
        self.assertEqual(done.returncode == 0, not done.stdout, "it says why")
        return done.returncode == 0

    def test_it_waits_for_one_piece_of_news(self):
        self.assertFalse(self.goes_ahead(self.NEWS))

    def test_and_for_more(self):
        self.assertFalse(self.goes_ahead(self.NEWS + self.NEWS.replace("0:", "1:")))

    def test_without_news_it_goes_ahead(self):
        self.assertTrue(self.goes_ahead(""))

    def test_it_waits_a_week_after_one_was_undone(self):
        """What khione-update undo-arch leaves. Without it, the next night brings the same trouble back."""
        program, flag, ask = self.asks()[2]
        self.assertIn(" /var/lib/khione/arch-waits ", ask)
        undone = self.folder / "arch-waits"
        ask = ask.replace("/var/lib/khione/arch-waits", str(undone))

        def waits():
            done = subprocess.run([program, flag, ask], capture_output=True, text=True)
            self.assertEqual((done.returncode == 1, done.stderr), (bool(done.stdout), ""))
            return done.returncode == 1
        self.assertFalse(waits())
        undone.touch()
        self.assertTrue(waits())
        os.utime(undone, (time.time() - 8 * 86400,) * 2)
        self.assertFalse(waits())


class DownloadServers(Steps):
    CHOSEN = "## Country : United Kingdom\nServer = https://mirror.example.org/$repo/os/$arch\n"

    def after(self, text):
        self.list = self.folder / "mirrorlist"
        self.list.write_text(text)
        self.bash('sudo() { "$@"; }; configure_download_servers', KHIONE_MIRRORLIST=str(self.list))
        self.assertEqual([path.name for path in self.folder.iterdir() if "khione-new" in path.name], [])
        return self.list.read_text()

    def test_archs_own_come_first_and_the_chosen_ones_stay(self):
        text = self.after(self.CHOSEN)
        self.assertTrue(text.endswith(f"\n\n{self.CHOSEN}"))
        self.assertEqual([line for line in text.splitlines() if line.startswith("Server")], [
            "Server = https://geo.mirror.pkgbuild.com/$repo/os/$arch", "Server = https://fastly.mirror.pkgbuild.com/$repo/os/$arch",
            "Server = https://mirror.example.org/$repo/os/$arch"])
        self.assertEqual(self.after(text), text, "once is enough")

    def test_a_list_somebody_looks_after_is_left_alone(self):
        for text in ("# Arch Linux mirrorlist generated by Reflector\n" + self.CHOSEN,
                     "Server = https://geo.mirror.pkgbuild.com/$repo/os/$arch\n" + self.CHOSEN):
            self.assertEqual(self.after(text), text)
        off = "#Server = https://geo.mirror.pkgbuild.com/$repo/os/$arch\n" + self.CHOSEN
        self.assertNotEqual(self.after(off), off, "the list Arch ships has them switched off")

    def test_no_list_no_harm(self):
        self.bash("configure_download_servers", KHIONE_MIRRORLIST=str(self.folder / "none"))


class SpareKernel(Steps):
    def wanted(self, free, have="linux"):
        return self.bash(f"""df() {{ printf 'Avail\n%sM\n' {free}; }}; pacman() {{ [[ " {have} " == *" $2 "* ]]; }}
            WANTED=(base linux linux-lts kitty); only_with_room_in_boot WANTED; echo "${{WANTED[@]}}" """)

    def test_a_small_boot_goes_without(self):
        """A full /boot leaves the main kernel's next update half written."""
        self.assertEqual(self.wanted(251), "base linux linux-lts kitty\n")
        said = self.wanted(249)
        self.assertIn("WARNING: /boot has 249 MB free", said)
        self.assertTrue(said.endswith("\nbase linux kitty\n"))
        self.assertEqual(self.wanted(10, have="linux linux-lts"), "base linux linux-lts kitty\n", "it's in there already")

    def in_the_menu(self, packages="linux-lts", have="linux linux-lts", settings="GRUB_DEFAULT=0\n", menu=True):
        (self.folder / "grub").write_text(settings)
        if menu:
            (self.folder / "grub.cfg").touch()
        self.calls.write_text("")
        said = self.bash(f"""sudo() {{ "$@"; }}; grub-mkconfig() {{ echo "$*" >>"$CALLS"; echo new >"$2"; }}; pacman() {{ [[ " {have} " == *" $2 "* ]]; }}
            GOT=({packages}); configure_spare_kernel GOT""", KHIONE_GRUB_SETTINGS=f"{self.folder}/grub", KHIONE_GRUB_MENU=f"{self.folder}/grub.cfg")
        return said, (self.folder / "grub").read_text(), self.calls.read_text()

    def test_the_computer_keeps_starting_with_the_newest(self):
        _, settings, calls = self.in_the_menu()
        self.assertTrue(settings.startswith("GRUB_DEFAULT=0\n"))
        self.assertTrue(settings.endswith("\nGRUB_TOP_LEVEL=/boot/vmlinuz-linux\n"))
        self.assertEqual(calls, f"-o {self.folder}/grub.cfg.khione-new\n", "never the one it starts with")
        self.assertEqual(((self.folder / "grub.cfg").read_text(), (self.folder / "grub.cfg.khione-new").exists()), ("new\n", False))
        self.assertEqual(self.in_the_menu(settings=settings)[1], settings, "once is enough")
        own = "GRUB_TOP_LEVEL=/boot/vmlinuz-linux-zen\n"
        self.assertEqual(self.in_the_menu(settings=own)[1], own)

    def test_nothing_to_do(self):
        untouched = ("", "GRUB_DEFAULT=0\n", "")
        self.assertEqual(self.in_the_menu(packages="kitty"), untouched)
        self.assertEqual(self.in_the_menu(have="linux-lts"), untouched, "the Server's only kernel")
        self.assertEqual(self.in_the_menu(packages=""), untouched)

    def test_another_start_menu_is_left_alone(self):
        said, settings, calls = self.in_the_menu(menu=False)
        self.assertIn("WARNING: ", said)
        self.assertEqual((settings, calls), ("GRUB_DEFAULT=0\n", ""))


if __name__ == "__main__":
    unittest.main()
