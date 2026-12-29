"""The ISO: what build-iso.sh hands to the program that makes it, and how it starts an install.

mkarchiso and what builds Calamares are stand-ins that keep what they were given, so nothing is
downloaded and it takes seconds.

    python3 -I tools/tests/test_iso.py -v
"""
import filecmp
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ISO = REPO / "iso-common"
LIVE = ISO / "airootfs"
EDITIONS = {"desktop": ("Khione-PC", "linux"), "server": ("Khione-SVR", "linux-lts"),
            "node": ("Khione-NODE", "linux-lts"), "ulw": ("Khione-ULW", "linux")}

STAND_INS = {
    # What the real one is asked: -v -w <work> -o <out> <profile>
    "mkarchiso": r"""#!/bin/bash
# So that build-iso.sh knows it doesn't need root:
 _unshare() { :; }
set -eu
work=$3 out=$5 profile=$6
mkdir -p "$work/airootfs"
echo "mkarchiso $work" >>"$CALLS"
declare -A file_permissions
source "$profile/profiledef.sh"
cp -a "$profile" "$KEPT/profile"
cp -a "$(sed -n 's|^Server = file://||p' "$profile/pacman.conf")" "$KEPT/packages"
[[ ${BREAK:-} != mkarchiso ]] || exit 3
echo "$iso_label" >"$out/$iso_name-$iso_version-x86_64.iso"
[[ -z ${SIZE:-} ]] || truncate -s "$SIZE" "$out/$iso_name-$iso_version-x86_64.iso"
""",
    # -N -C <pacman.conf> <root> <package...>
    "pacstrap": r"""#!/bin/bash
echo "pacstrap ${*:5}" >>"$CALLS"
mkdir -p "$4/home"
""",
    # -N [-u builder] <root> <command...>
    "arch-chroot": r"""#!/bin/bash
set -eu
[[ $1 == -N ]]; shift
who=root; [[ $1 != -u ]] || { who=$2; shift 2; }
root=$1; shift
echo "$who: $1" >>"$CALLS"
case "$*" in
  "useradd -m builder") mkdir -p "$root/home/builder" ;;
  *makepkg*) [[ ${BREAK:-} != makepkg ]] || exit 4
             cp "$root/home/builder/PKGBUILD" "$root/home/builder/calamares-1-1-x86_64.pkg.tar.zst" ;;
  *) exit 9 ;;
esac
""",
    "repo-add": '#!/bin/bash\n[[ $1 == -q && -s $3 ]] && echo "${3##*/}" >"$2"\n',
}

LEFT_BEHIND = ("payload/common/ui/__pycache__/khione_ui.pyc", "iso-common/airootfs/usr/lib/calamares/modules/khione/__pycache__/main.pyc",
               "payload/editions/desktop/dotfiles/config/obs-studio/plugin_config/obs-websocket/config.json")


def tracked():
    """What belongs: also new files that haven't been committed yet."""
    names = subprocess.run(["git", "-C", REPO, "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                            "build-iso.sh", "install.sh", "payload", "iso-common"],
                           capture_output=True, text=True, check=True).stdout.split("\0")
    return [name for name in names if name and os.path.lexists(REPO / name)]


class Iso(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        cls.repo = cls.folder / "khione"
        for name in tracked():
            (cls.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / name, cls.repo / name, follow_symlinks=False)
        # What running the tests and apps leaves behind, which isn't for anyone's ISO.
        for name in LEFT_BEHIND:
            (cls.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (cls.repo / name).write_text("x")
        shutil.copy2(REPO / ".gitignore", cls.repo)
        subprocess.run(["git", "init", "-q", cls.repo], check=True)
        (cls.folder / "bin").mkdir()
        for name, text in STAND_INS.items():
            (cls.folder / "bin" / name).write_text(text)
            (cls.folder / "bin" / name).chmod(0o755)
        cls.made = cls.folder / "kept"
        cls.profile = cls.made / "profile"
        cls.done = cls.build()

    @classmethod
    def build(cls, *arguments, **env):
        (cls.folder / "calls").write_text("")
        shutil.rmtree(cls.made, ignore_errors=True)
        cls.made.mkdir()
        return subprocess.run([cls.repo / "build-iso.sh", *arguments], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              env={"PATH": f"{cls.folder}/bin:/usr/bin", "KEPT": str(cls.made), "CALLS": str(cls.folder / "calls"),
                                   "KHIONE_ISO_WORK": str(cls.folder / "work"), **env})

    def calls(self):
        return (self.folder / "calls").read_text().splitlines()


class Building(Iso):
    def test_one_iso_comes_out(self):
        self.assertEqual(self.done.returncode, 0, self.done.stdout + self.done.stderr)
        self.assertEqual([path.name for path in (self.repo / "out").iterdir()], ["Khione.iso"])
        self.assertEqual((self.repo / "out/Khione.iso").read_text().strip(), "KHIONE")

    def test_nothing_is_left_lying_about(self):
        self.assertEqual(list((self.folder / "work").iterdir()), [])

    def test_calamares_is_built_by_somebody_who_isnt_root_and_goes_along(self):
        needs, *rest = self.calls()
        self.assertTrue({"base-devel", "cmake", "kpmcore", "qt6-declarative"} <= set(needs.split()), needs)
        self.assertEqual(rest[:2], ["root: useradd", "builder: bash"])
        self.assertTrue(rest[2].startswith("mkarchiso "))
        self.assertEqual({path.name for path in (self.made / "packages").iterdir()}, {"khione.db.tar.gz", "calamares-1-1-x86_64.pkg.tar.zst"})
        self.assertTrue(filecmp.cmp(self.made / "packages/calamares-1-1-x86_64.pkg.tar.zst", ISO / "calamares/PKGBUILD", False))
        self.assertIn("calamares", (self.profile / "packages.x86_64").read_text().splitlines())
        self.assertFalse((self.profile / "calamares").exists())
        self.assertNotIn("[khione]", (ISO / "pacman.conf").read_text())

    def test_nothing_is_left_to_fill_in(self):
        brand = (self.profile / "airootfs/etc/calamares/branding/khione/branding.desc").read_text()
        self.assertNotIn("@@", brand)
        self.assertIn(f"versionedName: Khione {(REPO / 'payload/VERSION').read_text().strip()}\n", brand)

    def test_it_brings_the_whole_installer_and_nothing_else(self):
        inside = self.profile / "airootfs/root/installer-src"
        there = {str(path.relative_to(inside)) for path in inside.rglob("*") if path.is_symlink() or not path.is_dir()}
        self.assertEqual(there, {name for name in tracked() if name == "install.sh" or name.startswith("payload/")})
        for name in there:
            if not (REPO / name).is_symlink():
                self.assertTrue(filecmp.cmp(inside / name, REPO / name, False), name)
                self.assertTrue((inside / name).stat().st_mode & stat.S_IROTH, name)
        self.assertEqual(list(self.profile.rglob("__pycache__")), [])

    def test_files_it_sets_permissions_for_are_there(self):
        listed = dict(re.findall(r'\["(/[^"]+)"\]="0:0:(\d+)"', (self.profile / "profiledef.sh").read_text()))
        for name in listed:
            if name != "/etc/shadow" or (self.profile / "airootfs/etc/shadow").exists():
                self.assertTrue((self.profile / f"airootfs{name}").exists(), name)
        # mkarchiso takes away every execute permission that isn't listed.
        for path in [*LIVE.glob("root/*.sh"), *LIVE.glob("root/.*.sh"), *(LIVE / "usr/local/bin").iterdir()]:
            self.assertEqual(listed.get(f"/{path.relative_to(LIVE)}"), "755", path)

    def test_the_test_labs_is_quick_and_the_real_one_small(self):
        script = 'declare -A file_permissions; source "$1"; echo "${airootfs_image_tool_options[*]}"'
        for quick, wanted in (("", "-comp xz"), ("yes", "-comp zstd")):
            out = subprocess.run(["bash", "-euc", script, "_", self.profile / "profiledef.sh"], capture_output=True, text=True,
                                 env={"PATH": "/usr/bin", "KHIONE_ISO_QUICK": quick}, check=True).stdout
            self.assertTrue(out.startswith(wanted), out)


class BuildingAgain(Iso):
    def test_from_a_copy_without_git(self):
        shutil.move(self.repo / ".git", self.folder / "git")
        self.addCleanup(shutil.move, self.folder / "git", self.repo / ".git")
        self.assertEqual(self.build().returncode, 0)
        inside = self.profile / "airootfs/root/installer-src"
        there = {str(path.relative_to(inside)) for path in inside.rglob("*") if path.is_symlink() or not path.is_dir()}
        self.assertEqual({name for name in tracked() if name.startswith("payload/")} - there, set())
        self.assertFalse([name for name in there if "__pycache__" in name])

    def test_an_edition_isnt_asked_for_any_more(self):
        done = self.build("desktop")
        self.assertEqual((done.returncode, self.calls()), (1, []))
        self.assertIn("one ISO for every edition", done.stderr)

    def test_one_thats_too_big_to_upload_says_so(self):
        for size, quick, warns in ((2 ** 31 - 1, "", False), (2 ** 31, "", True), (2 ** 31, "yes", False)):
            done = self.build(SIZE=str(size), KHIONE_ISO_QUICK=quick)
            self.assertEqual((done.returncode, "GitHub takes no files" in done.stderr), (0, warns), (size, quick))

    def test_one_that_fails_is_not_passed_off_as_built(self):
        for broken in ("makepkg", "mkarchiso"):
            shutil.rmtree(self.repo / "out", ignore_errors=True)
            self.assertNotEqual(self.build(BREAK=broken).returncode, 0)
            self.assertEqual(list((self.repo / "out").iterdir()), [], broken)


class StartMenu(unittest.TestCase):
    """What the ISO's own start menu has, on computers with UEFI and from before."""
    ENTRIES = [(ISO / "efiboot/loader/entries" / name).read_text() for name in sorted(os.listdir(ISO / "efiboot/loader/entries"))]
    OLD = (ISO / "syslinux/archiso_sys-linux.cfg").read_text()

    def test_both_menus_offer_the_same(self):
        uefi = [(re.search("title +(.+)", entry)[1], re.search("options +(.+)", entry)[1]) for entry in self.ENTRIES if "options" in entry]
        old = list(zip([name.replace("^", "") for name in re.findall("MENU LABEL (.+)", self.OLD)], re.findall("APPEND (.+)", self.OLD)))
        self.assertEqual(uefi, old)
        self.assertEqual([name for name, _ in uefi], ["Install Khione", "Install Khione (text mode)", "Install Khione (text mode, read aloud)"])

    def test_the_windows_are_what_starts_by_itself(self):
        first = re.search("default +(.+)", (ISO / "efiboot/loader/loader.conf").read_text())[1]
        self.assertNotIn("khione.text", (ISO / "efiboot/loader/entries" / first).read_text())
        self.assertIn("LABEL arch\n", self.OLD)
        self.assertRegex("".join(path.read_text() for path in (ISO / "syslinux").glob("*.cfg")), r"DEFAULT arch\n")

    def test_there_is_a_picture_behind_the_old_one(self):
        self.assertIn("splash.png", (ISO / "syslinux/archiso_head.cfg").read_text())
        self.assertEqual((ISO / "syslinux/splash.png").read_bytes()[:4], b"\x89PNG")

    def test_what_starts_reads_the_choice(self):
        """.zlogin is zsh, and all it does is choose."""
        script = (LIVE / "root/.zlogin").read_text().replace("setopt", ": setopt").replace("$(tty)", "/dev/tty1")
        for options, wanted in (("quiet", "windows"), ("quiet khione.text", "install"), ("accessibility=on", "install"), ("script=x", "")):
            with self.subTest(options), tempfile.TemporaryDirectory() as folder:
                Path(folder, "cmdline").write_text(options)
                mine = script.replace("/proc/cmdline", f"{folder}/cmdline").replace("~/.automated_script.sh", ":")
                mine = re.sub(r"/root/start-(\w+)\.sh", r"echo \1", mine)
                said = subprocess.run(["bash", "-c", mine], capture_output=True, text=True).stdout.strip()
                self.assertEqual(said, wanted)


class Live(unittest.TestCase):
    """The system the installer itself runs on."""
    PACKAGES = set((ISO / "packages.x86_64").read_text().split())

    def test_only_networkmanager_looks_after_the_network(self):
        """Two at once take each other's Wi-Fi away."""
        units = {path.name for path in (LIVE / "etc/systemd/system").rglob("*")}
        self.assertTrue({"NetworkManager.service", "NetworkManager-wait-online.service"} <= units)
        self.assertEqual({name for name in units if name.startswith(("iwd", "systemd-networkd"))}, set())
        self.assertFalse((LIVE / "etc/systemd/network").exists())

    def test_programs_the_windows_need_are_on_it(self):
        self.assertTrue({"calamares", "networkmanager", "openbox", "pyside6", "xorg-server", "xorg-xinit", "xorg-xrandr", "xorg-setxkbmap",
                         "xorg-xsetroot", "ttf-jetbrains-mono", "arch-install-scripts", "archinstall", "cryptsetup"} <= self.PACKAGES)

    def test_its_window_manager_can_read_its_settings(self):
        import xml.etree.ElementTree as xml
        xml.parse(LIVE / "etc/xdg/openbox/khione.xml")
        xml.parse(LIVE / "etc/fonts/local.conf")


class Starting(Iso):
    """On the ISO, up to where install.sh takes over."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name in ("root", "run", "opt", "proc", "bin"):
            (self.root / name).mkdir()
        shutil.copytree(self.profile / "airootfs/root", self.root / "root", dirs_exist_ok=True, symlinks=True)
        self.program("khione-install", f'exec python3 -I "{self.moved("usr/local/bin/khione-install")}" "$@"')
        self.program("archinstall", f'echo "asked: $*" >>{self.root}/asked; exit ${{ARCHINSTALL:-0}}')
        self.program("nmcli", 'echo "${ONLINE-full}"')
        self.program("nmtui-connect", f"echo wifi >>{self.root}/asked")

    def here(self, text):
        return re.sub(r"(?<![\w$}/])/(root|run|opt|proc)/", lambda place: f"{self.root}/{place[1]}/", text)

    def moved(self, name):
        """A copy of one of the ISO's programs, with its folders in this test's."""
        copy = self.root / Path(name).name
        copy.write_text(self.here((LIVE / name).read_text()))
        return copy

    def program(self, name, text):
        (self.root / "bin" / name).write_text(f"#!/bin/bash\n{text}\n")
        (self.root / "bin" / name).chmod(0o755)

    def bash(self, script, given="", **env):
        return subprocess.run(["bash", "-c", self.here(script)], capture_output=True, text=True, input=given,
                              env={"PATH": f"{self.root}/bin:/usr/bin", "HOME": str(self.root), **env})

    def start_install(self, *arguments, **options):
        return self.bash(f"set -- {' '.join(arguments)}\n" + (self.root / "root/start-install.sh").read_text(), **options)

    def asked(self):
        return (self.root / "asked").read_text().splitlines()

    def test_the_text_installer_brings_the_installer_and_the_answers(self):
        for _ in range(2):  # somebody may well start it again
            done = self.start_install("server")
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.asked(), [f"asked: --config {self.root}/run/khione-answers.json"] * 2)
        self.assertTrue((self.root / "run/khione-installer/payload/install.sh").is_file())
        self.assertFalse((self.root / "run/khione-installer/installer-src").exists())

    def test_the_text_installer_asks_which_one(self):
        for given, wanted in (("1\n", "desktop"), ("2\n", "server"), ("\nfive\n0\n3\n", "node"), ("44\n4\n", "ulw")):
            done = self.start_install(given=given)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads((self.root / "run/khione-answers.json").read_text())["hostname"], EDITIONS[wanted][0])

    def test_the_text_installer_gets_online_first(self):
        for state, wanted in (("full", []), ("limited", ["wifi"]), ("none", ["wifi"])):
            (self.root / "asked").unlink(missing_ok=True)
            self.start_install("ulw", ONLINE=state)
            self.assertEqual(self.asked()[:-1], wanted, state)

    def test_the_windows_make_way_for_text_when_they_cant_be_shown(self):
        script = (LIVE / "root/start-windows.sh").read_text().replace("exec /root/start-install.sh", "echo text")
        started = self.root / "run/khione-install/windows"
        self.program("startx", "exit 1")
        self.assertIn("text", self.bash(script).stdout)
        self.program("startx", f"mkdir -p {started.parent}; touch {started}")
        self.assertEqual(self.bash(script).stdout, "")
        self.program("startx", "exit 1")  # it doesn't go by the time before
        self.assertIn("text", self.bash(script).stdout)

    def test_everything_is_bigger_on_a_screen_with_more_dots(self):
        script = (LIVE / "root/start-windows.sh").read_text()
        for name in ("xsetroot", "openbox"):
            self.program(name, "true")
        self.program("khione-start", 'echo "scale ${QT_SCALE_FACTOR:-1}"')
        for screen, wanted in (("1920 x 1080", "1"), ("1366 x 768", "1"), ("2560 x 1440", "1.25"), ("3840 x 2160", "2")):
            self.program("xrandr", f"echo 'Screen 0: minimum 320 x 200, current {screen}, maximum 16384 x 16384'")
            self.assertEqual(self.bash("set -- --session\n" + script).stdout, f"scale {wanted}\n", screen)

    def answers(self, edition="desktop"):
        return json.loads(self.bash(f"khione-install answers {edition}").stdout)

    def test_each_edition_has_its_own_answers(self):
        for edition, (hostname, kernel) in EDITIONS.items():
            answers = self.answers(edition)
            self.assertEqual((answers["hostname"], answers["kernels"]), (hostname, [kernel]))
            self.assertIn(f"env MODE={edition} ", answers["custom_commands"][-1])
            self.assertNotIn("@@", json.dumps(answers))

    def test_the_installer_is_found_wherever_archinstall_put_it(self):
        for place in ("run/khione-installer", "proc/1/root/run/khione-installer", "proc/1/root/root/installer-src"):
            with self.subTest(place):
                source = self.root / place
                shutil.copytree(self.profile / "airootfs/root/installer-src", source, symlinks=True)
                for path in source.rglob("*.sh"):
                    path.chmod(0o644)  # an ISO keeps no execute permissions
                done = self.bash(self.answers()["custom_commands"][0])
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertTrue(os.access(self.root / "opt/khione/install.sh", os.X_OK))
                self.assertTrue(os.access(self.root / "opt/khione/payload/install.sh", os.X_OK))
                shutil.rmtree(source)

    def test_without_one_it_stops_and_says_so(self):
        done = self.bash(self.answers()["custom_commands"][0])
        self.assertEqual(done.returncode, 1)
        self.assertIn("staged installer not found", done.stderr)

    def test_it_runs_for_the_chosen_edition(self):
        (self.root / "opt/khione/payload").mkdir(parents=True)
        shutil.copy(REPO / "install.sh", self.root / "opt/khione/install.sh")
        (self.root / "opt/khione/payload/install.sh").write_text('#!/bin/bash\necho "edition: $MODE"\nexit 7\n')
        (self.root / "opt/khione/payload/install.sh").chmod(0o755)
        for edition in EDITIONS:
            done = self.bash(self.answers(edition)["custom_commands"][1])
            self.assertIn(f"edition: {edition}\n", done.stdout)
            self.assertEqual(done.returncode, 7)  # archinstall has to hear that it failed


if __name__ == "__main__":
    unittest.main()
