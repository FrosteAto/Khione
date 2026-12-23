"""Tests for payload/common/first-boot/khione-welcome, the welcome page command.

Runs the script with a temporary HOME and stub dialog commands that log their
arguments, so no window opens.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "payload" / "common" / "first-boot" / "khione-welcome"
RENDERER = REPO / "payload" / "common" / "first-boot" / "render-first-boot-dialog.py"
TOOLS = ["awk", "cat", "head", "mkdir", "mktemp", "python3", "rm", "touch", "tr"]
# One log line per call: the rendered page passed to kdialog spans many lines.
STUB = '#!/bin/sh\n{ printf "%s" "${0##*/} $*" | tr "\\n" " "; echo; } >> "$STUB_LOG"\n'
XRANDR = '#!/bin/sh\necho "   1920x1080     60.00*+"\n'


class Welcome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.state = self.home / ".config" / "khione"
        self.autostart = self.home / ".config" / "autostart" / "khione-first-boot-dialog.desktop"
        self.state.mkdir(parents=True)
        self.autostart.parent.mkdir(parents=True)
        self.autostart.write_text("[Desktop Entry]\n")
        (self.state / "first-boot-dialog.md").write_text("# Welcome to Khione Test\n\nHello.\n")
        (self.state / "first-boot-dialog-title.txt").write_text("Welcome to Khione Test\n")
        bin_dir = self.home / ".local" / "bin"
        bin_dir.mkdir(parents=True)
        shutil.copy(RENDERER, bin_dir / "khione-render-first-boot-dialog.py")
        # Only these tools are on PATH, so a missing kdialog really is missing.
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for tool in TOOLS:
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.log = self.tmp / "dialogs.log"
        self.log.write_text("")

    def stub(self, name, text=STUB):
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def run_welcome(self, *args):
        env = {"HOME": str(self.home), "PATH": str(self.bin), "STUB_LOG": str(self.log),
               "TMPDIR": str(self.tmp)}
        result = subprocess.run(["/bin/bash", str(SCRIPT), *args], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.log.read_text().splitlines()

    def test_first_boot_shows_once_then_removes_its_autostart(self):
        self.stub("kdialog")
        calls = self.run_welcome("--first-boot")
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("kdialog --title Welcome to Khione Test --msgbox "))
        self.assertIn("Hello.", calls[0])
        self.assertTrue((self.state / "first-boot-dialog-shown").exists())
        self.assertFalse(self.autostart.exists())

    def test_first_boot_after_it_was_shown_only_cleans_up(self):
        self.stub("kdialog")
        (self.state / "first-boot-dialog-shown").touch()
        self.assertEqual(self.run_welcome("--first-boot"), [])
        self.assertFalse(self.autostart.exists())

    def test_app_entry_shows_it_again_any_time(self):
        self.stub("kdialog")
        (self.state / "first-boot-dialog-shown").touch()
        self.assertEqual(len(self.run_welcome()), 1)
        self.assertEqual(len(self.run_welcome()), 2)
        self.assertTrue(self.autostart.exists(), "only --first-boot touches the autostart entry")
        self.assertEqual(list(self.tmp.glob("*.html")), [], "the rendered page is a temp file")

    def test_zenity_sized_to_the_screen_without_kdialog(self):
        self.stub("zenity")
        self.stub("xrandr", XRANDR)
        calls = self.run_welcome()
        self.assertEqual(calls, [f"zenity --text-info --title=Welcome to Khione Test "
                                 f"--filename={self.state / 'first-boot-dialog.md'} --width=1320 --height=820"])


if __name__ == "__main__":
    unittest.main()
