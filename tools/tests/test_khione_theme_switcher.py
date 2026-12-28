"""Switching themes changes the look and leaves the apps' own settings alone.

Runs the real switcher on the real dotfiles in a throwaway home, with stand-ins for konsave and KDE's tools.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SWITCHER = REPO / "payload/common/theme-switcher"
EDITIONS = REPO / "payload/editions"
THEMES = ("desktop", "server", "node")

# konsave -a puts the profile's own kwinrc in place; the Desktop one was saved with Force Blur on.
# It doesn't unpack a profile it already has.
KONSAVE = """#!/bin/bash
[ "$1" != --version ] || exit 0
have="$HOME/.config/konsave/profiles"
if [ "$1" = -a ]; then echo "$2" > "$HOME/.config/kwinrc"; exit; fi
name="$(basename "$2" .knsv)"
[ ! -e "$have/$name" ] || exit 0
mkdir -p "$have/$name"
cp "$2" "$have/$name/conf.yaml"
"""
KREAD = """#!/bin/bash
grep -q desktopSetup "$HOME/.config/kwinrc" && echo true
"""
KWRITE = """#!/bin/bash
echo "$*" >> "$HOME/kwrite.log"
"""
# Everything the switcher tells a running desktop to do. None of it may reach the one the tests run in.
LIVE = ("systemctl", "kquitapp6", "plasmashell", "qdbus", "qdbus6", "plasma-apply-colorscheme",
        "plasma-apply-cursortheme", "kbuildsycoca6")
NOTE_IT = """#!/bin/bash
echo "${0##*/} $*" >> "$HOME/live.log"
"""


class Switching(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        for name, text in {"bin/konsave": KONSAVE, "bin/kreadconfig6": KREAD, "bin/kwriteconfig6": KWRITE,
                           ".config/plasma-org.kde.plasma.desktop-appletsrc":
                               "[Containments][1][Wallpaper][org.kde.image][General]\nImage=file:///old.png\n"}.items():
            self.write(name, text).chmod(0o755)
        data = self.home / ".local/share/khione"
        for part in ("konsave-profiles", "wallpapers", "theme-dotfiles"):
            (data / part).mkdir(parents=True)
        for theme in THEMES:
            (data / f"konsave-profiles/{theme}Setup.knsv").touch()
            (data / f"wallpapers/{theme}-wallpaper.png").touch()
            (data / f"theme-dotfiles/{theme}").symlink_to(EDITIONS / theme / "dotfiles")
        self.data = data

    def write(self, name, text):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def switch(self, theme, *more, fails=False):
        env = {"HOME": str(self.home), "PATH": f"{self.home}/bin:/usr/bin", "LANG": "C.UTF-8",
               "KHIONE_THEME_CONFIG": str(SWITCHER / "theme-profiles.json"),
               "KHIONE_THEME_METADATA_HELPER": str(SWITCHER / "theme-metadata-tool.py"),
               "XDG_RUNTIME_DIR": str(self.home), "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nowhere"}
        done = subprocess.run(["bash", SWITCHER / "khione-theme-switcher.sh", "--apply-id", theme,
                               *(more or ["--no-reload"])], env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode != 0, fails, done.stderr)
        return done.stderr

    def shipped(self, theme, name):
        return (EDITIONS / theme / "dotfiles/config" / name).read_bytes()

    def test_app_settings_survive_a_round_trip(self):
        mine = [self.write(f".config/{name}", "mine") for name in (
            "obs-studio/basic/scenes/Untitled.json", "blender/5.0/config/userpref.blend", "audacity/audacity.cfg",
            "easyeffects/db/easyeffectsrc", "godot/editor_settings-4.5.tres")]
        mine.append(self.write(".local/share/krita/KRITA_RESOURCE_VERSION", "mine"))
        for theme in ("desktop", "server", "node", "desktop"):
            self.switch(theme)
            for path in mine:
                self.assertEqual(path.read_text(), "mine", f"{path} after {theme}")

    def test_a_list_from_an_older_version_deletes_nothing_of_the_users(self):
        scenes = self.write(".config/obs-studio/basic/scenes/Untitled.json", "mine")
        self.write(".local/share/khione/active-theme-dotfiles.txt",
                   "config/obs-studio/basic/scenes/Untitled.json\nconfig/btop/themes/old.theme\n")
        old = self.write(".config/btop/themes/old.theme", "old")
        self.switch("server")
        self.assertEqual(scenes.read_text(), "mine")
        self.assertFalse(old.exists(), "the last theme's own files still go")

    def test_the_look_follows_the_theme(self):
        for theme in THEMES:
            self.switch(theme)
            for name in ("kitty/kitty.conf", "btop/btop.conf", "fastfetch/config.jsonc", "fastfetch/logo.ansi"):
                self.assertEqual((self.home / ".config" / name).read_bytes(), self.shipped(theme, name), name)
        self.assertTrue((self.home / ".config/btop/themes/kon.theme").exists())
        self.assertFalse((self.home / ".config/btop/themes/miku.theme").exists())

    def test_an_updated_theme_replaces_the_one_unpacked_before(self):
        packed = self.data / "konsave-profiles/serverSetup.knsv"
        unpacked = self.home / ".config/konsave/profiles/serverSetup/conf.yaml"
        self.switch("server")
        unpacked.write_text("changed with konsave")
        self.switch("server")
        self.assertEqual(unpacked.read_text(), "changed with konsave")
        packed.write_text("newer")
        os.utime(packed, (unpacked.stat().st_mtime + 5,) * 2)
        self.switch("server")
        self.assertEqual(unpacked.read_text(), "newer")

    def test_the_desktop_theme_turns_on_the_blur_that_is_installed(self):
        self.switch("server")
        self.assertNotIn("better_blur", (self.home / "kwrite.log").read_text())
        self.switch("desktop")
        self.assertIn("--file kwinrc --group Plugins --key better_blur_dxEnabled true",
                      (self.home / "kwrite.log").read_text())

    def test_konsave_is_repaired_after_a_python_update(self):
        broken = self.write(".local/bin/konsave", "#!/nowhere/python3.1\n")
        broken.chmod(0o755)
        self.write("bin/pipx", """#!/bin/bash
echo "$*" >> "$HOME/pipx.log"
[ -e "$HOME/online" ] && cp "$HOME/bin/konsave" "$HOME/.local/bin/konsave"
""").chmod(0o755)
        self.assertIn("Check the internet connection", self.switch("server", "--no-reload", fails=True))
        self.write("online", "")
        self.switch("server")
        self.switch("node")
        self.assertEqual((self.home / "pipx.log").read_text(), "reinstall konsave\n" * 2, "only while it's broken")

    def test_the_panels_come_back_through_systemd(self):
        for name in LIVE:
            self.write(f"bin/{name}", NOTE_IT).chmod(0o755)
        self.write("bin/pgrep", "#!/bin/bash\nexit 1\n").chmod(0o755)
        self.write("bin/pkill", NOTE_IT + "exit 1\n").chmod(0o755)  # none of them is open
        for theme in ("server", "desktop"):
            self.switch(theme, "--apply-id", theme)
        did = (self.home / "live.log").read_text().splitlines()
        panels = [line for line in did if line.startswith(("systemctl", "kquitapp6", "plasmashell"))]
        self.assertEqual(panels, ["systemctl --user -q is-active plasma-plasmashell.service",
                                  "systemctl --user reset-failed plasma-plasmashell.service",
                                  "systemctl --user restart plasma-plasmashell.service"] * 2)
        last = len(did) - 1 - did[::-1].index(panels[-1])
        self.assertLess(last, did.index("plasma-apply-colorscheme CatppuccinMocha"), "the new panels get the colours")
        # btop does nothing with USR1, and any other signal could end either of them.
        self.assertEqual([line for line in did if line.startswith("pkill")],
                         [f"pkill -USR1 -u {os.getuid()} -x kitty", f"pkill -USR2 -u {os.getuid()} -x btop"] * 2)


if __name__ == "__main__":
    unittest.main()
