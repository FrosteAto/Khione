"""Tests for the download apps' Mocha colours: payload/editions/server/arr/theme.

    python3 -I tools/tests/test_arr_theme.py -v

The Seerr checks need Node; they're skipped where it isn't installed.
"""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

THEME = Path(__file__).resolve().parents[2] / "payload/editions/server/arr/theme"
INIT = THEME / "init/khione-theme.sh"
PAGE = '<!doctype html><html><head><title>App</title><link rel="stylesheet" href="/Content/a.css"></head><body></body></html>'
SEERR_CSS = (
    "*{--tw-ring-color:#3b82f680}body{background-color:rgb(17 24 39/var(--tw-bg-opacity,1))}"
    ".bg-indigo-600{--tw-bg-opacity:1;background-color:rgb(79 70 229/var(--tw-bg-opacity,1))}"
    ".bg-yellow-500\\/20{background-color:#eab30833}.bg-red-600\\/80{background-color:#dc2626cc}"
    ".title{color:#0000;background-clip:text;--tw-gradient-from:#818cf8 var(--p);--x:1}"
    ".text-gray-500{color:rgb(107 114 128/var(--tw-text-opacity,1))}.border-gray-500{border-color:rgb(107 114 128/1)}"
    ".text-white{color:rgb(255 255 255/var(--tw-text-opacity,1))}.bg-white{background-color:rgb(255 255 255/1)}"
    "@media (min-width:640px){.sm\\:bg-green-500{background-color:rgb(34 197 94/1)}}"
)


class InitScript(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Path(tmp.name)

    def run_script(self):
        out = subprocess.run(["bash", str(INIT), str(self.app)], capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stderr), (0, ""))

    def servarr(self, name):
        ui = self.app / name / "bin/UI"
        (ui / "Content").mkdir(parents=True)
        for page in ("index.html", "login.html"):
            (ui / page).write_text(PAGE)
        return ui

    def test_each_servarr_app_gets_the_stylesheet_and_a_link_on_both_pages(self):
        for name in ("sonarr", "radarr", "lidarr", "prowlarr"):
            ui = self.servarr(name)
            self.run_script()
            self.assertEqual((ui / "Content/khione.css").read_text(), (THEME / "servarr.css").read_text())
            for page in ("index.html", "login.html"):
                html = (ui / page).read_text()
                self.assertIn('href="/Content/khione.css"></head>', html, name)  # last, so it wins ties
                self.assertEqual(html.count("khione-theme"), 1)

    def test_a_second_start_adds_nothing(self):
        ui = self.servarr("sonarr")
        self.run_script()
        first = (ui / "index.html").read_text()
        self.run_script()
        self.assertEqual((ui / "index.html").read_text(), first)
        self.assertEqual(re.sub(r'<link id="khione-theme"[^>]*>', "", first), PAGE)

    def test_bazarr(self):
        build = self.app / "bazarr/bin/frontend/build"
        (build / "assets").mkdir(parents=True)
        (build / "index.html").write_text(PAGE)
        self.run_script()
        self.run_script()
        self.assertEqual((build / "assets/khione.css").read_text(), (THEME / "bazarr.css").read_text())
        html = (build / "index.html").read_text()
        self.assertRegex(html, r'href="\./assets/khione\.css\?v=[0-9a-f]{8}"></head>')
        self.assertEqual(html.count("khione-theme"), 1)

    def test_an_app_laid_out_differently_still_starts(self):
        self.run_script()  # nothing there at all
        (self.app / "sonarr/bin/UI/Content").mkdir(parents=True)  # no pages
        self.run_script()


class Stylesheets(unittest.TestCase):
    def test_the_apps_own_colours_lose_to_every_named_one(self):
        # Both frontends set theirs from JavaScript, which only !important beats.
        for name in ("servarr.css", "bazarr.css"):
            for line in (THEME / name).read_text().splitlines():
                if re.match(r"\s+--", line):
                    self.assertIn("!important", line, name)

    def test_balanced(self):
        for name in ("servarr.css", "bazarr.css"):
            text = re.sub(r"/\*.*?\*/", "", (THEME / name).read_text(), flags=re.S)
            self.assertEqual(text.count("{"), text.count("}"), name)
            self.assertNotIn("url(", text, name)  # nothing fetched from anywhere


@unittest.skipUnless(shutil.which("node"), "Node isn't installed")
class Seerr(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.originals = Path(tmp.name) / "chunks", Path(tmp.name) / "originals"
        self.dir.mkdir()
        (self.dir / "app.css").write_text(SEERR_CSS)
        (self.dir / "flags.css").write_text(".fi-gb{background-image:url(\"data:x fill='%23dc2626'\");color:#dc2626}")

    def run_script(self, directory=None):
        out = subprocess.run(["node", str(THEME / "seerr.mjs"), str(directory or self.dir), str(self.originals)],
                             capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        return (self.dir / "app.css").read_text()

    def test_colours_follow_what_they_are_for(self):
        css = self.run_script()
        self.assertIn("body{background-color:rgb(30 30 46/var(--tw-bg-opacity,1))}", css)
        self.assertIn(".bg-indigo-600{--tw-bg-opacity:1;background-color:rgb(203 166 247/", css)
        self.assertIn(".text-gray-500{color:rgb(127 132 156/", css)
        self.assertIn(".border-gray-500{border-color:rgb(88 91 112/", css)
        self.assertIn(".text-white{color:rgb(205 214 244/", css)
        self.assertIn(".bg-white{background-color:rgb(255 255 255/", css)
        self.assertIn(".bg-yellow-500\\/20{background-color:#f9e2af33}", css)

    def test_dark_text_on_solid_fills_only(self):
        rule = re.search(r":is\(([^)]*)\):not\(", self.run_script()).group(1).split(",")
        # Not .sm\\:bg-green-500: it's only green on wide screens.
        self.assertEqual(set(rule), {".bg-indigo-600", ".bg-red-600\\/80"})

    def test_running_again_changes_nothing(self):
        first = self.run_script()
        self.assertEqual(self.run_script(), first)
        self.assertEqual((self.originals / "app.css").read_text(), SEERR_CSS)

    def test_flags_keep_their_colours(self):
        before = (self.dir / "flags.css").read_text()
        self.run_script()
        self.assertEqual((self.dir / "flags.css").read_text(), before)

    def test_a_missing_folder_is_not_an_error(self):
        self.run_script(self.dir / "nowhere")


if __name__ == "__main__":
    unittest.main()
