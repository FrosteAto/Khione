"""The ISOs: what build-iso.sh hands to the program that makes them, and how one starts an install.

mkarchiso is a stand-in that keeps what it was given, so nothing is downloaded and it takes seconds.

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
EDITIONS = {"desktop": ("DSK", "Khione-PC", "linux"), "server": ("SRV", "Khione-SVR", "linux-lts"),
            "node": ("NODE", "Khione-NODE", "linux-lts"), "ulw": ("ULW", "Khione-ULW", "linux")}
FILES = {"desktop": "Khione_Desktop.iso", "server": "Khione_Server.iso", "node": "Khione_Node.iso", "ulw": "Khione_ULW.iso"}

# What the real one is asked: -v -w <work> -o <out> <profile>
MKARCHISO = r"""#!/bin/bash
# So that build-iso.sh knows it doesn't need root:
 _unshare() { :; }
set -eu
work=$3 out=$5 profile=$6
mkdir -p "$work/airootfs"
echo "$work" >>"$CALLS"
declare -A file_permissions
source "$profile/profiledef.sh"
cp -a "$profile" "$KEPT/${profile##*/iso-}"
[[ ${BREAK:-} != "${profile##*/iso-}" ]] || exit 3
echo "$iso_label" >"$out/$iso_name-$iso_version-x86_64.iso"
"""


LEFT_BEHIND = ("payload/common/ui/__pycache__/khione_ui.pyc",
               "payload/editions/desktop/dotfiles/config/obs-studio/plugin_config/obs-websocket/config.json")


def tracked():
    names = subprocess.run(["git", "-C", REPO, "ls-files", "-z", "build-iso.sh", "install.sh", "payload", "iso-common"],
                           capture_output=True, text=True, check=True).stdout.split("\0")
    return [name for name in names if name]


class Iso(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        cls.repo = cls.folder / "khione"
        for name in tracked():
            (cls.repo / name).parent.mkdir(parents=True, exist_ok=True)
            if os.path.lexists(REPO / name):
                shutil.copy2(REPO / name, cls.repo / name, follow_symlinks=False)
        # What running the tests and apps leaves behind, which isn't for anyone's ISO.
        for name in LEFT_BEHIND:
            (cls.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (cls.repo / name).write_text("x")
        shutil.copy2(REPO / ".gitignore", cls.repo)
        subprocess.run(["git", "init", "-q", cls.repo], check=True)
        (cls.folder / "bin").mkdir()
        (cls.folder / "bin/mkarchiso").write_text(MKARCHISO)
        (cls.folder / "bin/mkarchiso").chmod(0o755)
        cls.profiles = cls.folder / "kept"
        cls.done = cls.build()

    @classmethod
    def build(cls, *editions, **env):
        cls.folder.joinpath("calls").write_text("")
        shutil.rmtree(cls.profiles, ignore_errors=True)
        cls.profiles.mkdir()
        return subprocess.run([cls.repo / "build-iso.sh", *editions], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              env={"PATH": f"{cls.folder}/bin:/usr/bin", "KEPT": str(cls.profiles), "CALLS": str(cls.folder / "calls"),
                                   "KHIONE_ISO_WORK": str(cls.folder / "work"), **env})

    def kept(self, edition, name=""):
        return self.profiles / edition / name


class Building(Iso):
    def test_all_four_are_built_and_named(self):
        self.assertEqual(self.done.returncode, 0, self.done.stdout + self.done.stderr)
        self.assertEqual({path.name for path in (self.repo / "out").iterdir()}, set(FILES.values()))
        for edition, name in FILES.items():  # each under its own name, too
            self.assertEqual((self.repo / "out" / name).read_text().strip(), f"KHIONE_{EDITIONS[edition][0]}")

    def test_nothing_is_left_lying_about(self):
        self.assertEqual(list((self.folder / "work").iterdir()), [])
        self.assertEqual(len((self.folder / "calls").read_text().split()), 4)

    def test_each_is_its_own_edition(self):
        for edition, (_, hostname, kernel) in EDITIONS.items():
            with self.subTest(edition):
                config = json.loads(self.kept(edition, "airootfs/root/arch-install-config.json").read_text())
                self.assertEqual((config["hostname"], config["kernels"]), (hostname, [kernel]))
                self.assertIn(f"env MODE={edition} ", config["custom_commands"][-1])
                self.assertTrue(filecmp.cmp(self.kept(edition, "syslinux/splash.png"), REPO / f"iso-common/splash-variants/splash-{edition}.png", False))

    def test_nothing_is_left_to_fill_in(self):
        for edition in EDITIONS:
            self.assertEqual([str(path) for path in self.kept(edition).rglob("*.tmpl")], [])
            for name in ("profiledef.sh", "airootfs/root/arch-install-config.json"):
                self.assertNotIn("@@", self.kept(edition, name).read_text())

    def test_it_brings_the_whole_installer_and_nothing_else(self):
        inside = self.kept("server", "airootfs/root/installer-src")
        there = {str(path.relative_to(inside)) for path in inside.rglob("*") if path.is_symlink() or not path.is_dir()}
        self.assertEqual(there, {name for name in tracked() if name == "install.sh" or name.startswith("payload/")})
        for name in there:
            if not (REPO / name).is_symlink():
                self.assertTrue(filecmp.cmp(inside / name, REPO / name, False), name)
                self.assertTrue((inside / name).stat().st_mode & stat.S_IROTH, name)

    def test_files_it_sets_permissions_for_are_there(self):
        profile = self.kept("node")
        listed = re.findall(r'\["(/[^"]+)"\]=', (profile / "profiledef.sh").read_text())
        self.assertIn("/root/start-install.sh", listed)
        for name in listed:
            if name != "/etc/shadow" or (profile / "airootfs/etc").is_dir():
                self.assertTrue((profile / f"airootfs{name}").exists(), name)

    def test_the_test_labs_are_quick_and_the_real_ones_small(self):
        script = 'declare -A file_permissions; source "$1"; echo "${airootfs_image_tool_options[*]}"'
        for quick, wanted in (("", "-comp xz"), ("yes", "-comp zstd")):
            out = subprocess.run(["bash", "-euc", script, "_", self.kept("ulw", "profiledef.sh")], capture_output=True, text=True,
                                 env={"PATH": "/usr/bin", "KHIONE_ISO_QUICK": quick}, check=True).stdout
            self.assertTrue(out.startswith(wanted), out)


class OneAtATime(Iso):
    def test_just_one(self):
        shutil.rmtree(self.repo / "out")
        self.assertEqual(self.build("node").returncode, 0)
        self.assertEqual([path.name for path in (self.repo / "out").iterdir()], ["Khione_Node.iso"])

    def test_from_a_copy_without_git(self):
        shutil.move(self.repo / ".git", self.folder / "git")
        self.addCleanup(shutil.move, self.folder / "git", self.repo / ".git")
        self.assertEqual(self.build("node").returncode, 0)
        inside = self.kept("node", "airootfs/root/installer-src")
        there = {str(path.relative_to(inside)) for path in inside.rglob("*") if path.is_symlink() or not path.is_dir()}
        self.assertEqual({name for name in tracked() if name.startswith("payload/")} - there, set())
        self.assertFalse([name for name in there if "__pycache__" in name])

    def test_an_edition_that_isnt_one(self):
        done = self.build("dekstop")
        self.assertEqual((done.returncode, (self.folder / "calls").read_text()), (1, ""))
        self.assertIn("desktop server node ulw", done.stderr)

    def test_one_that_fails_is_not_passed_off_as_built(self):
        shutil.rmtree(self.repo / "out", ignore_errors=True)
        self.assertNotEqual(self.build("server", BREAK="server").returncode, 0)
        self.assertEqual(list((self.repo / "out").iterdir()), [])


class Starting(Iso):
    """On the ISO, up to where install.sh takes over."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name in ("root", "run", "opt", "proc"):
            (self.root / name).mkdir()

    def bash(self, script, **env):
        script = re.sub(r"(?<![\w$}/])/(root|run|opt|proc)/", lambda place: f"{self.root}/{place[1]}/", script)
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={"PATH": f"{self.root}/bin:/usr/bin", "HOME": str(self.root), **env})

    def test_start_install_brings_the_installer_and_the_answers(self):
        shutil.copytree(self.kept("desktop", "airootfs/root"), self.root / "root", dirs_exist_ok=True, symlinks=True)
        script = (self.root / "root/start-install.sh").read_text().replace('$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)', str(self.root / "root"))
        for _ in range(2):  # somebody may well start it again
            done = self.bash('archinstall() { echo "asked: $*"; }\n' + script)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn(f"asked: --config {self.root}/root/arch-install-config.json", done.stdout)
        self.assertTrue((self.root / "run/khione-installer/payload/install.sh").is_file())
        self.assertFalse((self.root / "run/khione-installer/installer-src").exists())

    def commands(self, edition="desktop"):
        return json.loads(self.kept(edition, "airootfs/root/arch-install-config.json").read_text())["custom_commands"]

    def test_the_installer_is_found_wherever_archinstall_put_it(self):
        for place in ("run/khione-installer", "proc/1/root/run/khione-installer", "proc/1/root/root/installer-src"):
            with self.subTest(place):
                source = self.root / place
                shutil.copytree(self.kept("ulw", "airootfs/root/installer-src"), source, symlinks=True)
                for path in source.rglob("*.sh"):
                    path.chmod(0o644)  # an ISO keeps no execute permissions
                done = self.bash(self.commands()[0])
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertTrue(os.access(self.root / "opt/khione/install.sh", os.X_OK))
                self.assertTrue(os.access(self.root / "opt/khione/payload/install.sh", os.X_OK))
                shutil.rmtree(source)

    def test_without_one_it_stops_and_says_so(self):
        done = self.bash(self.commands()[0])
        self.assertEqual(done.returncode, 1)
        self.assertIn("staged installer not found", done.stderr)

    def test_it_runs_for_the_isos_own_edition(self):
        (self.root / "opt/khione/payload").mkdir(parents=True)
        shutil.copy(REPO / "install.sh", self.root / "opt/khione/install.sh")
        (self.root / "opt/khione/payload/install.sh").write_text('#!/bin/bash\necho "edition: $MODE"\nexit 7\n')
        (self.root / "opt/khione/payload/install.sh").chmod(0o755)
        for edition in EDITIONS:
            done = self.bash(self.commands(edition)[1])
            self.assertIn(f"edition: {edition}\n", done.stdout)
            self.assertEqual(done.returncode, 7)  # archinstall has to hear that it failed


if __name__ == "__main__":
    unittest.main()
