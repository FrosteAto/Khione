"""The Server's start page (payload/editions/server/home), opened in a real browser: every width,
opened by name and by address, services up and down, and when the status stops coming.

    python3 -I tools/tests/test_start_page.py -v
"""
import json
import sys
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
from browser import MISSING, UNREADABLE, WRONG, Browser  # noqa: E402

HOME = Path(__file__).resolve().parents[2] / "payload/editions/server/home"
FONTS = HOME.parent / "jellyfin-theme/fonts"
DOWNLOADS = {"seerr", "sonarr", "radarr", "lidarr", "prowlarr", "bazarr", "qbittorrent"}
SERVICES = DOWNLOADS | {"jellyfin", "immich", "homeassistant", "cockpit", "files"}


def page(host="khione-svr"):
    return (HOME / "index.html").read_text().replace("@USER@", "someone").replace("@HOSTNAME@", host).encode()


@unittest.skipIf(MISSING, MISSING)
class StartPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        files = {f"/{path.name}": path for path in HOME.iterdir() if path.suffix in (".css", ".js", ".png")}
        cls.browser = Browser({**files, **{f"/fonts/{path.name}": path for path in FONTS.iterdir()}, "/index.html": page()})
        cls.addClassCleanup(cls.browser.close)
        cls.js = cls.browser.js

    def show(self, up=SERVICES, downloads=True, age=20, status=None, **more):
        """`status` stands in for the whole answer; b"" is none at all."""
        self.say(up, downloads, age, status)
        self.browser.open("/index.html", **more)
        self.js("window.root = document; window.panel = document.documentElement;"
                "for (const e of document.querySelectorAll('.win, .row')) getComputedStyle(e).opacity; await document.fonts.ready")
        self.browser.until("document.getElementById('status').textContent")

    def say(self, up=SERVICES, downloads=True, age=20, status=None):
        answer = {"checked_at": int(time.time()) - age, "downloads": downloads,
                  "services": {name: "up" if name in up else "down" for name in SERVICES}}
        self.browser.files["/status/status.json"] = json.dumps(answer).encode() if status is None else status or None

    def dots(self):
        return self.js("return Object.fromEntries([...document.querySelectorAll('.row[data-id]')].map((r) =>"
                       "[r.dataset.id, r.querySelector('.dot').className.replace('dot', '').trim() + ':' + r.querySelector('.dot').title]))")

    def check(self, note):
        self.assertEqual(self.js(WRONG), [], note)
        self.assertEqual(self.browser.said_by_page(), [], note)
        self.assertEqual(self.browser.outside(), [], note)

    def test_at_every_width(self):
        for up, downloads in ((SERVICES, True), ({"cockpit"}, False)):
            self.show(up, downloads)
            for width in (320, 390, 820, 1280, 1920, 2560, 3440):
                with self.subTest(width=width, downloads=downloads):
                    self.browser.size(width)
                    self.check(width)
                    self.assertEqual(self.js(f"const limit = 3;{UNREADABLE}"), [])

    def test_its_own_font(self):
        self.show()
        self.assertTrue(self.js("return document.fonts.check('16px \"JetBrains Mono\"') && [...document.fonts].some((f) => f.status === 'loaded')"))

    def test_opened_by_address(self):
        """Over the VPN there's no .local, so every link follows the address in the address bar."""
        self.show()
        self.assertEqual(self.js("return [...document.querySelectorAll('a')].map((a) => a.getAttribute('href')).sort()"), sorted(
            [f"http://127.0.0.1:{port}/" for port in (8096, 2283, 8123, 5055, 8989, 7878, 8686, 9696, 6767, 8090)]
            + ["https://127.0.0.1:9090/", "smb://127.0.0.1/"]))
        self.assertEqual(self.js("return document.getElementById('share').textContent"), "smb://127.0.0.1")

    def test_opened_by_name(self):
        self.browser.files["/index.html"] = page("khione-svr").replace(b"khione-svr.local", b"127.0.0.1")
        try:
            self.show()
            self.assertEqual(self.js("return document.querySelector('a').getAttribute('href')"), "http://127.0.0.1:8096/")
        finally:
            self.browser.files["/index.html"] = page()

    def test_dots(self):
        self.show(SERVICES - {"lidarr"})
        self.assertEqual(self.dots(), {name: "down:down" if name == "lidarr" else "up:up" for name in SERVICES})
        self.assertRegex(self.js("return document.getElementById('status').textContent"), r"^ · checked \d\d:\d\d$")

    def test_before_downloads_are_set_up(self):
        shown = "return [...document.querySelectorAll('[data-group=downloads] > *')].filter((e) => e.checkVisibility()).map((e) => e.className)"
        self.show(SERVICES - DOWNLOADS, downloads=False)
        self.assertEqual(self.js(shown), ["", "unset"])
        self.show()
        self.assertEqual(self.js(shown), [""] + ["row"] * len(DOWNLOADS))

    def test_when_the_status_isnt_to_be_had(self):
        """Old, missing or broken: no dot may claim anything, and everything can still be opened."""
        for note, status in {"old": {"age": 400}, "missing": {"status": b""}, "broken": {"status": b"{"}, "empty": {"status": b"{}"},
                             "nothing": {"status": b"null"}}.items():
            with self.subTest(note):
                self.show(**status)
                self.assertEqual(self.js("return document.getElementById('status').textContent"), " · status out of date")
                self.assertEqual(set(self.dots().values()), {":"})
                self.assertEqual(self.js("return document.querySelectorAll('.row:not([hidden])').length"), len(SERVICES) + 1)

    def test_it_keeps_asking(self):
        self.show(speed=60)
        self.say(set())
        self.browser.until("document.querySelectorAll('.dot.down').length === 12")
        self.say(status=b"")
        self.browser.until("!document.querySelector('.dot.down, .dot.up')")
        self.say()
        self.browser.until("document.querySelectorAll('.dot.up').length === 12")

    def test_copying_the_share(self):
        self.show()
        for works, said in ((True, "copied"), (False, "copy")):
            self.js("document.execCommand = (what) => { window.taken = [what, getSelection().toString() || document.activeElement.value]; return works; };"
                    "document.querySelector('.copy').textContent = 'copy'; document.querySelector('.copy').click()", works=works)
            self.assertEqual(self.js("return [window.taken, document.querySelector('.copy').textContent, document.querySelectorAll('textarea').length]"),
                             [["copy", "smb://127.0.0.1"], said, 0])
        self.assertEqual(self.js("return getSelection().toString()"), "smb://127.0.0.1")  # ready for Ctrl+C


if __name__ == "__main__":
    unittest.main()
