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
from browser import MISSING, UNREADABLE, WRONG, Browser

HOME = Path(__file__).resolve().parents[2] / "payload/editions/server/home"
FONTS = HOME.parent / "jellyfin-theme/fonts"
DOWNLOADS = {"seerr", "sonarr", "radarr", "lidarr", "prowlarr", "bazarr", "qbittorrent"}
SERVICES = DOWNLOADS | {"jellyfin", "immich", "homeassistant", "cockpit", "files"}


def page(host="khione-svr", name="index.html"):
    return (HOME / name).read_text().replace("@USER@", "someone").replace("@HOSTNAME@", host).encode()


@unittest.skipIf(MISSING, MISSING)
class StartPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        files = {f"/{path.name}": path for path in HOME.iterdir() if path.suffix in (".css", ".js", ".png")}
        cls.browser = Browser({**files, **{f"/fonts/{path.name}": path for path in FONTS.iterdir()}, "/index.html": page(),
                               "/youtube.html": page(name="youtube.html")})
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
        own = {"a link to index.html", "a link to youtube.html"}  # the two pages link to each other
        self.assertEqual([each for each in self.js(WRONG) if each not in own], [], note)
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
            + ["https://127.0.0.1:9090/", "smb://127.0.0.1/", "youtube.html"]))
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
        self.assertEqual(self.js(shown), [""] + ["row"] * (len(DOWNLOADS) + 1))  # and YouTube songs

    def test_when_the_status_isnt_to_be_had(self):
        """Old, missing or broken: no dot may claim anything, and everything can still be opened."""
        for note, status in {"old": {"age": 400}, "missing": {"status": b""}, "broken": {"status": b"{"}, "empty": {"status": b"{}"},
                             "nothing": {"status": b"null"}}.items():
            with self.subTest(note):
                self.show(**status)
                self.assertEqual(self.js("return document.getElementById('status').textContent"), " · status out of date")
                self.assertEqual(set(self.dots().values()), {":"})
                self.assertEqual(self.js("return document.querySelectorAll('.row:not([hidden])').length"), len(SERVICES) + 2)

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


SONG = {"artist": "Takashi Kokubo", "album": "フォレスト・ヒーリング～ストレス・リセット", "title": "清流の響き"}
LONG = {"artist": "A" * 90, "album": "An album with rather a long name, in several parts", "title": "B" * 120}


@unittest.skipIf(MISSING, MISSING)
class YouTubeSongs(unittest.TestCase):
    """youtube.html, with what khione-youtube-songs writes."""
    setUpClass = classmethod(StartPage.setUpClass.__func__)
    check = StartPage.check

    def say(self, state="waiting", age=5, **more):
        answer = {"checked_at": int(time.time()) - age, "state": state, "rest_until": 0, "now": None, "waiting": [], "failed": [], "added": [], **more}
        self.browser.files["/youtube/songs.json"] = json.dumps(answer).encode()

    def show(self, **more):
        self.browser.open("/youtube.html", **more)
        self.js("window.root = document; window.panel = document.documentElement; await document.fonts.ready")
        self.browser.until("document.getElementById('state').textContent || !document.getElementById('now').hidden")

    def shown(self):
        return self.js("return Object.fromEntries([...document.querySelectorAll('section')].filter((s) => s.checkVisibility())"
                       ".map((s) => [s.id, [...s.querySelectorAll('.song')].map((r) => r.innerText.replace(/\\s*\\n\\s*/g, ' | ').trim())]))")

    def test_at_every_width(self):
        self.say("fetching", now={**SONG, "percent": 45}, waiting=[LONG, SONG], failed=[{**LONG, "why": "Video unavailable. " * 8}],
                 added=[{**SONG, "at": 1798800000}])
        self.show()
        for width in (320, 390, 820, 1280, 1920, 3440):
            with self.subTest(width=width):
                self.browser.size(width)
                self.check(width)
                self.assertEqual(self.js(f"const limit = 3;{UNREADABLE}"), [])

    def test_it_follows_the_download(self):
        self.say("fetching", now={**SONG, "percent": 45}, waiting=[LONG])
        self.show(speed=20)
        self.assertEqual(set(self.shown()), {"now", "waiting"})
        self.assertIn("45%", self.shown()["now"][0])
        self.assertEqual(self.js("return [document.querySelector('progress').value, document.querySelector('#waiting .count').textContent]"), [45, "1"])
        self.say("waiting", waiting=[LONG], added=[{**SONG, "at": 1798800000}])
        self.browser.until("!document.getElementById('added').hidden")
        self.assertEqual(set(self.shown()), {"waiting", "added"})
        self.assertIn("within 6 minutes", self.js("return document.getElementById('state').textContent"))

    def test_what_it_says(self):
        for state, more, said in (("resting", {"rest_until": int(time.time()) + 3600}, "refusing downloads"), ("off", {}, "isn't running"),
                                  ("done", {}, "No songs to fetch"), ("done", {"added": [{**SONG, "at": 1798800000}]}, "Nothing left"),
                                  ("waiting", {"age": 3600}, "Out of date")):
            self.say(state, **more)
            self.show()
            self.assertIn(said, self.js("return document.getElementById('state').textContent"))
        self.browser.files["/youtube/songs.json"] = b"{"
        self.show()
        self.assertIn("No word", self.js("return document.getElementById('state').textContent"))

    def test_names_are_only_text(self):
        self.say(waiting=[{**SONG, "title": "<img src=x onerror=alert(1)>"}])
        self.show()
        self.assertEqual(self.js("return document.querySelectorAll('#waiting img').length"), 0)


if __name__ == "__main__":
    unittest.main()
