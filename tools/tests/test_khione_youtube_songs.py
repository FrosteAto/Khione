"""Tests for payload/editions/server/arr/khione-youtube-songs, its units and how they're installed.

    python3 -I tools/tests/test_khione_youtube_songs.py -v

Runs it against a pretend downloader, with real sound and the real ffmpeg. The page that shows
how it's going is tested in test_start_page.py.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
ARR = REPO / "payload/editions/server/arr"
HOME = REPO / "payload/editions/server/home"
MODE = REPO / "payload/editions/server/mode.sh"
COMMON = REPO / "payload/common/lib/common.sh"
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("khione_youtube_songs", str(ARR / "khione-youtube-songs"))
yts = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(yts)

ONE = {"video": "v1", "artist": "AC/DC", "album": "Al.", "title": 'A/B: "C"?'}
TWO = {"video": "v2", "artist": "美里", "album": "D", "title": "ナナイロ"}
REFUSAL = "YouTube refused requests from this IP: Sign in to confirm you're not a bot"


class Fetching(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        for name in ("state", "shown", "downloads", "library"):
            (self.top / name).mkdir()
        self.list([ONE, TWO])
        self.answer, self.asked, self.seen = "", [], []  # "" works, a text is why not, a number is an HTTP error
        for name, value in {"STATE": str(self.top / "state"), "SHOWN": str(self.top / "shown"), "POLL": 0, "app": self.app}.items():
            patch = mock.patch.object(yts, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def list(self, songs):
        (self.top / "state/songs.json").write_text(json.dumps({"folder": str(self.top / "library"), "songs": songs}))

    def app(self, path, body=None):
        if self.answer == "gone":
            raise urllib.error.URLError("refused")
        if path == "/api/download/status":
            return {"album_title": self.name, "tracks": [{"status": "downloading", "progress_percent": "45.3%"}]}
        if path.startswith("/api/logs"):
            self.seen.append(self.page())
            kind = "track_failure" if self.answer else "track_download"
            return {"items": [{"album_title": "another", "timestamp": time.time(), "type": "track_failure", "details": "not this one"},
                              {"album_title": self.name, "timestamp": time.time() - 900, "type": "track_failure", "details": "last time"},
                              {"album_title": self.name, "timestamp": time.time(), "type": kind, "details": self.answer}]}
        self.asked.append(body["entries"][0]["url"])
        self.name = body["album_title"]
        if isinstance(self.answer, int):
            raise urllib.error.HTTPError(path, self.answer, "", {}, io.BytesIO())
        folder = self.top / "downloads" / self.name
        folder.mkdir()
        if not self.answer:
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=2", "-c:a", "aac", folder / "01 - x.m4a"], check=True)
        return {"success": True}

    def go(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            yts.run(str(self.top / "downloads"))
        return out.getvalue()

    def page(self):
        return json.loads((self.top / "shown/songs.json").read_text())

    def test_one_at_a_time_into_the_library(self):
        self.assertIn("1 to go", self.go())
        song = self.top / "library/AC_DC/Al/A_B_ _C__.m4a"
        tags = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_format", "-of", "json", song], capture_output=True, check=True).stdout)
        self.assertEqual([tags["format"]["tags"][k] for k in ("title", "artist", "album")], [ONE["title"], ONE["artist"], ONE["album"]])
        self.assertEqual(os.listdir(self.top / "downloads"), [])
        during, after = self.seen[0], self.page()
        self.assertEqual((during["state"], during["now"]["title"], during["now"]["percent"], len(during["waiting"])), ("fetching", ONE["title"], 45, 1))
        self.assertEqual((after["state"], after["now"], [s["title"] for s in after["added"]]), ("waiting", None, [ONE["title"]]))
        self.go()
        self.go()
        self.assertEqual([url[-2:] for url in self.asked], ["v1", "v2"])
        self.assertEqual((self.page()["state"], len(self.page()["added"])), ("done", 2))

    def test_one_you_delete_isnt_fetched_again(self):
        self.list([ONE])
        self.go()
        (self.top / "library/AC_DC/Al/A_B_ _C__.m4a").unlink()
        self.go()
        self.assertEqual(len(self.asked), 1)

    def test_rests_when_youtube_refuses(self):
        self.answer = REFUSAL
        self.assertIn("resting", self.go())
        self.go()
        self.assertEqual(len(self.asked), 1)
        self.assertEqual((self.page()["state"], len(self.page()["waiting"]), self.page()["failed"]), ("resting", 2, []))
        self.assertAlmostEqual(self.page()["rest_until"], time.time() + 6 * 3600, delta=60)
        with mock.patch.object(yts.time, "time", lambda now=time.time() + 6 * 3600 + 60: now):
            self.go()
        self.assertEqual(len(self.asked), 2)

    def test_gives_up_after_three_tries(self):
        self.answer = "Video unavailable"
        for _ in range(8):
            self.go()
        self.assertEqual([url[-2:] for url in self.asked], ["v1", "v2"] * 3)
        self.assertEqual([s["why"] for s in self.page()["failed"]], ["Video unavailable"] * 2)
        self.assertEqual(self.page()["state"], "done")

    def test_what_cant_be_filed_counts_as_a_failure(self):
        (self.top / "library").rmdir()
        (self.top / "library").write_text("in the way")
        self.assertIn("couldn't be added to the library", self.go())
        self.assertEqual(os.listdir(self.top / "downloads"), [])

    def test_busy_or_gone_costs_no_try(self):
        for answer, state in ((409, "waiting"), (429, "waiting"), ("gone", "off")):
            self.answer = answer
            self.go()
            self.assertEqual((self.page()["state"], len(self.page()["waiting"])), (state, 2))
        self.assertEqual(yts.load("state.json", {"failed": {}})["failed"], {})

    def test_without_a_list(self):
        (self.top / "state/songs.json").unlink()
        self.assertEqual(self.go(), "")
        self.assertEqual((self.page()["state"], self.asked), ("done", []))


class Install(unittest.TestCase):
    def test_installed_and_switched_on(self):
        text = COMMON.read_text()
        body = text[text.index("\nconfigure_arr() {"):]
        body = body[:body.index("\n}\n")]
        self.assertIn('install -Dm755 "$assets_dir/khione-youtube-songs" /usr/local/lib/khione/khione-youtube-songs', body)
        self.assertIn("{khione-youtube-songs.service,khione-youtube-songs.timer} /etc/systemd/system/", body)
        self.assertLess(body.index("khione-youtube-songs.timer"), body.index("systemctl_live daemon-reload"))
        self.assertRegex(MODE.read_text(), r"(?m)^  khione-youtube-songs\.timer\b")
        self.assertTrue(os.access(ARR / "khione-youtube-songs", os.X_OK))

    def test_matches_its_units_the_stack_and_the_page(self):
        unit = (ARR / "khione-youtube-songs.service").read_text()
        self.assertIn("ExecStart=/usr/local/lib/khione/khione-youtube-songs\n", unit)
        self.assertIn("StateDirectory=khione-youtube-songs\n", unit)
        address = re.search(r"//([\d.]+):", yts.APP)[1]
        self.assertIn(f"IPAddressAllow={address}\n", unit)
        self.assertIn(f"ipv4_address: {address}\n", (ARR / "docker-compose.yml").read_text())
        self.assertIn(f"d {yts.SHOWN} 0755 ", (HOME / "khione-home.tmpfiles").read_text())
        self.assertIn(f"BindReadOnlyPaths={yts.SHOWN}:/usr/share/khione-home/youtube\n", (HOME / "khione-home.service").read_text())


if __name__ == "__main__":
    unittest.main()
