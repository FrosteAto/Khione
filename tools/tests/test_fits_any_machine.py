"""Khione's settings start out as copies of a real computer's. These check that nothing tied to that
computer ships: home folders, screens, sound cards, serial numbers, a graphics card's slot or a place.

    python3 -I tools/tests/test_fits_any_machine.py -v
"""
import json
import re
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMMON = REPO / "payload/common/lib/common.sh"
DESKTOP = REPO / "payload/editions/desktop/dotfiles"
KNSV = sorted(REPO.glob("payload/editions/*/*.knsv"))

HOME = re.compile(rb"/home/(?!user\b|linuxbrew\b|qball/|custompkgs|@|\$|\{|<|background)[a-z][a-z0-9_-]*/")
TIED = {
    "a home folder": HOME,
    "a USB device's serial number": re.compile(rb"alsa_(?:in|out)put\.usb-"),
    "a graphics card's slot": re.compile(rb"pci-0000:[0-9a-f]{2}:"),
    "a map position": re.compile(rb"(?:latitude|longitude)\s*[=:]?\s+-?\d{1,3}\.\d{3,}"),
    "Europe/London": re.compile(rb"TZ=Europe/"),
}


def tracked(*paths):
    out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z", *paths], capture_output=True, check=True).stdout
    return [REPO / p for p in out.decode().split("\0") if p and (REPO / p).is_file()]


def bash(script, **env):
    return subprocess.run(["/bin/bash", "-c", f'set -euo pipefail; source "{COMMON}"; {script}'], capture_output=True,
                          text=True, env={"PATH": "/usr/bin:/bin", **env})


class ShippedFiles(unittest.TestCase):
    def test_nothing_names_one_computer(self):
        for path in tracked("payload", "iso-common"):
            data = path.read_bytes()
            for what, pattern in TIED.items():
                found = pattern.search(data)
                self.assertIsNone(found, f"{path.relative_to(REPO)} has {what}: {found and found.group()!r}")

    def test_the_plasma_themes_neither(self):
        self.assertEqual(len(KNSV), 3)
        screens = re.compile(rb"^(?:OutputName|OutputUuid|OutputArea|ScreenScaleFactors)=|^\[Tiling\]\[[0-9a-f-]{36}\]", re.M)
        for path in KNSV:
            with zipfile.ZipFile(path) as z:
                self.assertIsNone(z.testzip())
                for name in z.namelist():
                    if name.startswith("save/"):
                        data = z.read(name)
                        for what, pattern in {**TIED, "a screen": screens}.items():
                            self.assertIsNone(pattern.search(data), f"{path.name}: {name} has {what}")

    def test_the_theme_switcher_still_finds_a_wallpaper_to_replace(self):
        for path in KNSV:
            with zipfile.ZipFile(path) as z:
                text = z.read("save/configs/plasma-org.kde.plasma.desktop-appletsrc").decode()
            self.assertRegex(text, r"\[Wallpaper\]\[org\.kde\.image\]\[General\]\nImage=")

    def test_dolphin_knows_when_its_new(self):
        """With a version in it, the first start opens every panel: also the terminal's, which wants Konsole."""
        for path in KNSV:
            with zipfile.ZipFile(path) as z:
                self.assertNotIn("\nVersion=", z.read("save/configs/dolphinrc").decode(), path.name)

    def test_the_themes_leave_yamis_to_the_installer(self):
        """One in the home folder comes before the newest, which install_yamis downloads."""
        for path in KNSV:
            with zipfile.ZipFile(path) as z:
                self.assertEqual([name for name in z.namelist() if "/icons/YAMIS/" in name], [], path.name)

    def test_steam_theme_has_no_update_source(self):
        # Millennium would offer whatever that GitHub account publishes as an update.
        skin = json.loads((DESKTOP / "local/share/Steam/millennium/themes/khione-mocha/skin.json").read_text())
        self.assertNotIn("github", skin)

    def test_the_iso_leaves_out_python_leftovers(self):
        self.assertIn("__pycache__", (REPO / "build-iso.sh").read_text())


class FittedAtInstall(unittest.TestCase):
    def test_time_zone_comes_from_the_machine(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "localtime"
            link.symlink_to("/usr/share/zoneinfo/America/New_York")
            self.assertEqual(bash("system_timezone", KHIONE_LOCALTIME=str(link)).stdout, "America/New_York\n")
            link.unlink()
            link.symlink_to("../usr/share/zoneinfo/Asia/Tokyo")
            self.assertEqual(bash("system_timezone", KHIONE_LOCALTIME=str(link)).stdout, "Asia/Tokyo\n")
            link.unlink()
            self.assertEqual(bash("system_timezone", KHIONE_LOCALTIME=str(link)).stdout, "UTC\n")

    def fitted(self, vendor):
        with tempfile.TemporaryDirectory() as tmp:
            config, pci = Path(tmp) / "config", Path(tmp) / "pci/0000:00:00.0"
            pci.mkdir(parents=True)
            (pci / "class").write_text("0x030000\n")
            (pci / "vendor").write_text(vendor + "\n")
            for name in ("obs-studio", "blender"):
                subprocess.run(["cp", "-r", str(DESKTOP / "config" / name), str(config / name)] if config.exists() else
                               ["bash", "-c", f'mkdir -p "{config}" && cp -r "{DESKTOP}/config/{name}" "{config}/"'], check=True)
            before = {v: (config / f"blender/{v}/config/userpref.blend").read_bytes() for v in ("4.5", "5.0")}
            result = bash('sudo() { shift 2; "$@"; }; ' f'fit_dotfiles me "{config}" /home/someone',
                          KHIONE_PCI_DIR=str(pci.parent))
            self.assertEqual(result.returncode, 0, result.stderr)
            after = {v: (config / f"blender/{v}/config/userpref.blend").read_bytes() for v in before}
            obs = (config / "obs-studio/basic/profiles/Untitled/basic.ini").read_text()
        return before, after, obs

    def test_blender_gets_this_users_folders(self):
        before, after, _ = self.fitted("0x1002")
        for version in before:
            self.assertIn(b"@HOME@/", before[version])
            self.assertEqual(len(after[version]), len(before[version]))  # Blender's fields have fixed sizes
            self.assertNotIn(b"@HOME@", after[version])
            self.assertIn(b"/home/someone/Documents/Blender/Assets\0", after[version])
            self.assertIn(f"/home/someone/.config/blender/{version}/scripts/".encode(), after[version])

    def test_obs_records_with_the_graphics_chip_only_where_it_can(self):
        for vendor, encoder in (("0x1002", "ffmpeg_vaapi_tex"), ("0x8086", "ffmpeg_vaapi_tex"),
                                ("0x10de", "obs_x264"), ("0x1234", "obs_x264")):
            self.assertIn(f"\nRecEncoder={encoder}\n", self.fitted(vendor)[2].split("[AdvOut]")[1], vendor)


if __name__ == "__main__":
    unittest.main()
