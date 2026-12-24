"""Tests for the download apps' Mocha colours: payload/editions/server/arr/theme.

    python3 -I tools/tests/test_arr_theme.py -v

The Seerr checks need Node; they're skipped where it isn't installed.
"""
import io
import os
import re
import shutil
import subprocess
import tarfile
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


QBT_CONF = "[LegalNotice]\nAccepted=true\n\n[Preferences]\nGeneral\\Locale=en\n\n[WebUI]\nPort=8090\nUsername=me\n"
QBT_PAGES = {
    "private/index.html": '<!DOCTYPE html><html class="dark"><head><link href="css/Tabs.css?v=${CACHEID}"></head><body></body></html>',
    "private/addtorrent.html": "<html><head></head><body></body></html>",
    "private/views/rss.html": "<div>no head here</div>",
    "private/css/style.css": ":root{}",
    "private/scripts/piecesbar.js": 'haveColor: "hsl(210deg 55% 55%)"',
    "private/images/error.svg": '<svg><path fill="#F00"/><path fill="#f00a"/></svg>',
    "private/images/flags/gb.svg": '<svg><path fill="#f00"/></svg>',
    "public/index.html": "<html><head></head><body></body></html>",
    "public/images/qbittorrent-tray.svg": '<svg><path fill="#356ebf"/></svg>',
}


class QBittorrent(unittest.TestCase):
    """Its pages are inside its program, so khione-theme.sh sets up a themed copy of them."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.app, self.config = self.dir / "app", self.dir / "config"
        self.app.mkdir()
        self.conf = self.config / "qBittorrent/qBittorrent.conf"
        self.conf.parent.mkdir(parents=True)
        self.conf.write_text(QBT_CONF)
        self.ui = self.config / "khione-webui"
        self.release("5.3.1")

    def release(self, version, pages=QBT_PAGES, publish=True):
        """The container now has this version of the program, and its source is (or isn't) out."""
        program = self.app / "qbittorrent-nox"
        # The real one makes its folders when asked for its version, so it mustn't be let near /config.
        program.write_text(f'#!/bin/sh\nmkdir -p "$XDG_CONFIG_HOME/made-by-root"\necho "qBittorrent v{version}"\n')
        program.chmod(0o755)
        if publish:
            with tarfile.open(self.dir / f"release-{version}.tar.gz", "w:gz") as tar:
                files = {f"src/webui/www/{k}": v for k, v in pages.items()} | {"src/main.cpp": "int main", "src/webui/www/webui.qrc": "x"}
                for name, text in files.items():
                    info = tarfile.TarInfo(f"qBittorrent-release-{version}/{name}")
                    info.size = len(text.encode())
                    tar.addfile(info, io.BytesIO(text.encode()))

    def start(self):
        env = os.environ | {"XDG_CONFIG_HOME": str(self.config), "KHIONE_CONFIG": str(self.config), "KHIONE_QBT_SOURCE": self.dir.as_uri() + "/release-{}.tar.gz"}
        out = subprocess.run(["bash", str(INIT), str(self.app)], capture_output=True, text=True, env=env)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        return out.stdout

    def settings(self):
        text = self.conf.read_text()
        return "AlternativeUIEnabled=true" in text, f"RootFolder={self.ui}" in text

    def test_a_themed_copy_of_this_versions_pages(self):
        self.start()
        self.assertEqual(self.settings(), (True, True))
        for folder, page in (("private", "index.html"), ("private", "addtorrent.html"), ("public", "index.html")):
            self.assertRegex((self.ui / folder / page).read_text(),
                             r'<link id="khione-theme"[^>]* href="css/khione\.css\?v=\$\{CACHEID\}"></head>')
            self.assertEqual((self.ui / folder / "css/khione.css").read_text(), (THEME / "qbittorrent.css").read_text())
        self.assertEqual((self.ui / "private/views/rss.html").read_text(), QBT_PAGES["private/views/rss.html"])
        self.assertFalse((self.ui / "webui.qrc").exists())
        self.assertFalse((self.config / "made-by-root").exists())

    def test_icons_and_bars_are_recoloured_but_not_flags_or_the_logo(self):
        self.start()
        self.assertEqual((self.ui / "private/images/error.svg").read_text(), '<svg><path fill="#f38ba8"/><path fill="#f00a"/></svg>')
        self.assertIn("#cba6f7", (self.ui / "private/scripts/piecesbar.js").read_text())
        for same in ("private/images/flags/gb.svg", "public/images/qbittorrent-tray.svg"):
            self.assertEqual((self.ui / same).read_text(), QBT_PAGES[same])

    def test_the_rest_of_the_settings_are_kept(self):
        self.conf.chmod(0o640)
        self.start()
        text = self.conf.read_text()
        for line in QBT_CONF.splitlines():
            self.assertIn(line, text)
        self.assertEqual(text.count("[WebUI]"), 1)
        self.assertEqual(self.conf.stat().st_mode & 0o777, 0o640)
        self.start()
        self.assertEqual(self.conf.read_text(), text)

    def test_before_5_3_the_settings_are_under_preferences(self):
        self.conf.write_text("[Preferences]\nWebUI\\Port=8090\n")
        self.start()
        self.assertEqual(self.conf.read_text(),
                         f"[Preferences]\nWebUI\\Port=8090\nWebUI\\AlternativeUIEnabled=true\nWebUI\\RootFolder={self.ui}\n")

    def test_the_pages_are_only_fetched_for_a_new_version(self):
        self.start()
        (self.dir / "release-5.3.1.tar.gz").unlink()
        (self.ui / "private/css/khione.css").write_text("an older theme")
        self.start()
        self.assertEqual(self.settings(), (True, True))
        self.assertEqual((self.ui / "private/css/khione.css").read_text(), (THEME / "qbittorrent.css").read_text())
        self.release("5.4.0", QBT_PAGES | {"private/new.html": "new"})
        self.start()
        self.assertTrue((self.ui / "private/new.html").exists())

    def test_its_own_look_when_the_matching_pages_cant_be_had(self):
        self.start()
        self.release("5.4.0", publish=False)
        self.assertIn("own look", self.start())
        self.assertEqual(self.settings(), (False, False))
        self.release("5.4.0")  # out now: the next start has it
        self.start()
        self.assertEqual(self.settings(), (True, True))

    def test_its_own_look_when_the_pages_are_laid_out_differently(self):
        self.release("6.0.0", {"private/app.js": "x"})
        self.assertIn("own look", self.start())
        self.assertEqual(self.settings(), (False, False))
        self.assertFalse(self.ui.exists())

    def test_turned_off_in_its_options_stays_off(self):
        self.start()
        self.conf.write_text(self.conf.read_text().replace("AlternativeUIEnabled=true", "AlternativeUIEnabled=false"))
        self.start()
        self.assertEqual(self.settings(), (False, True))

    def test_someone_elses_page_is_left_alone(self):
        text = QBT_CONF + "AlternativeUIEnabled=true\nRootFolder=/config/vuetorrent\n"
        self.conf.write_text(text)
        self.start()
        self.assertEqual(self.conf.read_text(), text)

    def test_other_languages_keep_its_own_pages(self):
        # The translations are only inside the program.
        self.start()
        self.conf.write_text(self.conf.read_text().replace("Locale=en", "Locale=de"))
        self.start()
        self.assertEqual(self.settings(), (False, False))

    def test_no_settings_file_yet(self):
        self.conf.unlink()
        self.start()
        self.assertFalse(self.conf.exists())


class Stylesheets(unittest.TestCase):
    def test_the_apps_own_colours_lose_to_every_named_one(self):
        # Both frontends set theirs from JavaScript, which only !important beats.
        for name in ("servarr.css", "bazarr.css"):
            for line in (THEME / name).read_text().splitlines():
                if re.match(r"\s+--", line):
                    self.assertIn("!important", line, name)

    def test_balanced(self):
        for name in ("servarr.css", "bazarr.css", "qbittorrent.css"):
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
        # Not .sm\:bg-green-500: it's only green on wide screens.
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
