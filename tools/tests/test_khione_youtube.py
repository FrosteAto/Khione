"""Tests for payload/editions/server/arr/youtube-fixes.py and khione-youtube-import, its units and
how they're installed.

    python3 -I tools/tests/test_khione_youtube.py -v

The fixes are tried on small files with the same lines as Lidarr YouTube Downloader 2.0.2. The
import runs against a fake Lidarr on 127.0.0.1 and a downloads list like the downloader's.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
ARR = REPO / "payload/editions/server/arr"
MODE = REPO / "payload/editions/server/mode.sh"
COMMON = REPO / "payload/common/lib/common.sh"
sys.dont_write_bytecode = True


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_").removesuffix(".py"), str(ARR / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", [str(REPO / "payload/editions/server/lib"), *sys.path]):
        loader.exec_module(module)
    return module


fixes = load("youtube-fixes.py")
importer = load("khione-youtube-import")

# The downloader's code around each line that's changed, cut down to what decides something.
APP = {
    "download_client.py": '''import re

_HISTORY_LIMIT = 200


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def prune(jobs):
    finished = [j for j in jobs if j == "completed"]
    while len(jobs) > _HISTORY_LIMIT and finished:
        jobs.remove(finished.pop(0))
    return jobs
''',
    "downloader.py": '''import re


def _client_fallback_chain(config, is_music):
    return ["android", "web"]


def _fold(text):
    return (text or "").casefold()


def _is_topic_channel(channel_name, artist_name):
    return False


def order(config=None, is_music=True):
    clients_to_try = _client_fallback_chain(config, is_music) + [None]
    return clients_to_try


def candidate(base_artist, channel, entry_artists=(), uploader_field="", provisional=False):
    if True:
        return {
            "provisional": provisional,
        }
''',
    "fingerprint.py": '''def verify_fingerprint(
    best, accept_unused=None,
    expected_release_group_id=None, accept_score_threshold=0.98,
):
    if best.get("acoustid_score", 0.0) >= accept_score_threshold:
        return "verified"
    return "mismatch"
''',
    "processing.py": '''def keep(vresult, candidate, album_ctx=None, track_title="", verify_fingerprint=dict):
    album_ctx = album_ctx or {}
    best_unverified_candidate = None
    if True:
        if True:
            if True:
                asked = verify_fingerprint(
                    expected_release_group_id=album_ctx.get("album_mbid"),
                )
                if vresult is None:
                    pass
                elif vresult["status"] == "verified":
                    return "verified"
                elif vresult["status"] == "unverified":
                    if best_unverified_candidate is None:
                        best_unverified_candidate = candidate
                    return best_unverified_candidate and "kept"
    return "kept", asked
''',
}


def patched(name):
    module = {}
    exec(fixes.fixed(name, APP[name]), module)
    return module


class Fixes(unittest.TestCase):
    def test_titles_in_any_alphabet_stay_apart(self):
        norm = patched("download_client.py")["_norm"]
        self.assertEqual(norm("The Last  Soul!"), "the last soul")
        self.assertNotEqual(norm("おくりもの"), norm("キャット"))
        self.assertTrue(norm("おくりもの"))
        self.assertEqual(norm("ＡＢＣ"), "abc")
        self.assertEqual(norm("!!!"), "!!!")

    def test_a_long_queue_doesnt_push_finished_albums_out(self):
        jobs = ["completed"] * 5 + ["queued"] * 1700
        self.assertEqual(patched("download_client.py")["prune"](list(jobs)), jobs)

    def test_youtubes_own_player_choice_first(self):
        self.assertEqual(patched("downloader.py")["order"](), [None, "android", "web"])

    def test_knows_the_artists_own_channel(self):
        candidate = patched("downloader.py")["candidate"]
        for channel in ("Solar Fields - Topic", "SolarFieldsVEVO", "Solar Fields Official", "solar fields", "Someone / Solar Fields"):
            self.assertTrue(candidate("Solar Fields", channel)["by_artist"], channel)
        self.assertTrue(candidate("ウワノソラ", "ウワノソラ公式チャンネル")["by_artist"])
        self.assertTrue(candidate("X", "Label", [{"name": "X"}, {"name": None}])["by_artist"])
        self.assertTrue(candidate("X", "Label", ["X"])["by_artist"])
        self.assertTrue(candidate("X", "", uploader_field="X")["by_artist"])
        for artist, channel in (("中原めいこ", "Karaoke Channel"), ("中原めいこ", "中原めいこ Meiko Nakahara lovers"),
                                ("Queen", "Queen Karaoke"), ("", "Anyone"), ("Official", "Channel")):
            self.assertFalse(candidate(artist, channel)["by_artist"], channel)

    def test_a_remake_isnt_the_song(self):
        verify = patched("fingerprint.py")["verify_fingerprint"]
        sound = {"acoustid_score": 1.0, "acoustid_recording_title": "Spitfire 2024"}
        self.assertEqual(verify(sound, expected_title="Spitfire"), "mismatch")
        self.assertEqual(verify(sound, expected_title="SPITFIRE (2024)"), "verified")
        self.assertEqual(verify({"acoustid_score": 1.0}, expected_title=""), "mismatch")

    def test_unknown_songs_only_from_the_artist(self):
        keep = patched("processing.py")["keep"]
        unknown = {"status": "unverified"}
        self.assertEqual(keep(unknown, {"by_artist": True}), "kept")
        self.assertFalse(keep(unknown, {"by_artist": False}))
        # The same while AcoustID can't be asked.
        self.assertEqual(keep(None, {"by_artist": True}), "kept")
        self.assertFalse(keep(None, {"by_artist": False}))
        self.assertEqual(keep({"status": "verified"}, {}), "verified")

    def run_it(self, app):
        code = (ARR / "youtube-fixes.py").read_text().replace('APP = "/app"', f"APP = {str(app)!r}")
        return subprocess.run([sys.executable, "-I", "-c", code, "echo", "the image's own start"], capture_output=True, text=True)

    def test_goes_on_once_then_starts_the_app(self):
        app = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, text in APP.items():
            (app / name).write_text(text)
        for _ in range(2):  # the second is a restart of the same container
            result = self.run_it(app)
            self.assertEqual((result.returncode, result.stdout), (0, "youtube-fixes: applied\nthe image's own start\n"), result.stderr)
        self.assertEqual({n: (app / n).read_text() for n in APP}, {n: fixes.fixed(n, t) for n, t in APP.items()})

    def test_another_version_is_left_alone_and_not_started(self):
        app = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, text in APP.items():
            (app / name).write_text(text)
        (app / "processing.py").write_text("something = 'else'\n")
        result = self.run_it(app)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("processing.py isn't the version", result.stderr)
        self.assertEqual((app / "download_client.py").read_text(), APP["download_client.py"])


class FakeLidarr:
    KEY = "l" * 32

    def __init__(self, folder):
        self.folder = folder
        self.albums, self.tracks, self.queue, self.calls = {}, {}, [], []
        self.wont_import = set()
        self.commands, self.busy = [], False

    def album(self, number, titles, there=()):
        self.albums[number] = {"id": number, "artistId": 7, "title": f"Album {number}", "artist": {"artistName": "Artist"},
                               "releases": [{"id": 1, "monitored": False}, {"id": number * 10, "monitored": True}]}
        self.tracks[number * 10] = [{"id": number * 100 + i, "title": t, "absoluteTrackNumber": i, "trackFileId": int(t in there)}
                                    for i, t in enumerate(titles, 1)]

    def entry(self, number, state="importFailed", client="YouTube (last resort)"):
        self.queue.append({"id": 900 + len(self.queue), "albumId": number, "downloadClient": client, "trackedDownloadState": state})

    def handle(self, method, path, query, body):
        if method != "GET":
            self.calls.append((method, path, body or query))
        if path == "/queue":
            return {"records": self.queue}
        if path.startswith("/album/"):
            return self.albums[int(path.rsplit("/", 1)[1])]
        if path == "/track":
            return self.tracks[int(query["albumReleaseId"])]
        if path == "/qualitydefinition":
            return [{"quality": {"id": 4, "name": "MP3-320"}}, {"quality": {"id": 12, "name": "AAC-VBR"}}]
        if path == "/command" and method == "GET":
            return self.commands
        if path == "/command" and self.busy:
            self.commands.append({"id": 5, "name": body["name"], "status": "queued"})
            return self.commands[-1]
        if path == "/command":
            for f in body["files"]:
                [track] = [t for tracks in self.tracks.values() for t in tracks if [t["id"]] == f["trackIds"]]
                if track["title"] not in self.wont_import:
                    track["trackFileId"] = 1
                    os.remove(f["path"])
            return {"id": 5, "status": "queued"}
        if path == "/command/5":
            return {"id": 5, "status": "queued" if self.busy else "completed"}
        if path.startswith("/queue/") and method == "DELETE":
            self.queue = [e for e in self.queue if e["id"] != int(path.rsplit("/", 1)[1])]
            return {}
        raise AssertionError(f"{method} {path}")


class Import(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fake = fake = FakeLidarr(self.tmp)

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                parts = urllib.parse.urlsplit(self.path)
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.headers.get("X-Api-Key") != FakeLidarr.KEY:
                    self.send_error(401)
                    return
                data = json.dumps(fake.handle(self.command, parts.path.removeprefix("/api/v1"),
                                              dict(urllib.parse.parse_qsl(parts.query)), json.loads(raw) if raw else None)).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_DELETE = answer

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"
        self.db = sqlite3.connect(self.tmp / "list.db")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE track_downloads (id INTEGER PRIMARY KEY, album_id, track_number, track_title, success, file_path)")

    def fetched(self, album, number, title, success=1, name=None):
        path = self.tmp / (name or f"{album}-{number}.m4a")
        if success:
            path.write_text("sound")
        self.db.execute("INSERT INTO track_downloads (album_id, track_number, track_title, success, file_path) VALUES (?,?,?,?,?)",
                        (album, number, title, success, str(path) if success else ""))
        self.db.commit()
        return str(path)

    def run_it(self, key=FakeLidarr.KEY):
        out = io.StringIO()
        env = {"LIDARR_URL": self.url, "LIDARR_API_KEY": key, "PUID": "1234", "PGID": "2345"}
        with mock.patch.dict(os.environ, env), mock.patch.object(importer, "DATABASE", str(self.tmp / "list.db")), \
                mock.patch.object(importer, "POLL_SECONDS", 0), mock.patch("os.setgroups") as groups, \
                mock.patch("os.setgid") as gid, mock.patch("os.setuid") as uid, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.rc = importer.main()
        self.dropped = (groups.call_args.args, gid.call_args.args, uid.call_args.args)
        return out.getvalue()

    def test_brings_in_what_there_is_and_clears_the_entry(self):
        self.fake.album(1, ["Sinnerman", "Ngoni Fola", "Missing"])
        self.fake.entry(1)
        a, b = self.fetched(1, 1, "SINNERMAN"), self.fetched(1, 2, "Ngoni Fola")
        self.fetched(1, 3, "Missing", success=0)
        out = self.run_it()
        self.assertEqual(self.rc, 0, out)
        (_, _, command), (method, path, query) = self.fake.calls
        self.assertEqual((command["name"], command["importMode"], command["replaceExistingFiles"]), ("ManualImport", "move", False))
        self.assertEqual([(f["path"], f["trackIds"], f["albumReleaseId"], f["quality"]["quality"]["name"]) for f in command["files"]],
                         [(a, [101], 10, "AAC-VBR"), (b, [102], 10, "AAC-VBR")])
        self.assertEqual((method, path), ("DELETE", "/queue/900"))
        # Not blocked and not searched for again: that would only find the same thing.
        self.assertEqual(query, {"removeFromClient": "true", "blocklist": "false", "skipRedownload": "true"})
        self.assertIn("2 songs imported; 2 of 3 are in the library", out)
        self.assertEqual(self.dropped, (([],), (2345,), (1234,)))

    def test_only_youtubes_refused_downloads(self):
        self.fake.album(1, ["A"])
        self.fetched(1, 1, "A")
        self.fake.entry(1, client="qBittorrent")
        self.fake.entry(1, state="importPending")
        self.fake.entry(1, state="downloading")
        self.assertEqual((self.run_it(), self.fake.calls), ("", []))

    def test_nothing_new_just_clears_the_entry(self):
        self.fake.album(1, ["A", "B"], there=["A"])
        self.fetched(1, 1, "A")
        self.fake.entry(1)
        self.run_it()
        self.assertEqual([c[0] for c in self.fake.calls], ["DELETE"])

    def test_a_song_with_no_single_place_stays_to_import_by_hand(self):
        self.fake.album(1, ["Intro", "B", "Intro"])
        self.fetched(1, 9, "Intro")
        self.fetched(1, 2, "B")
        self.fake.entry(1)
        self.assertIn("left in Lidarr's queue, because these didn't go in: Intro", self.run_it())
        self.assertEqual([c[0] for c in self.fake.calls], ["POST"])
        self.assertEqual(len(self.fake.queue), 1)

    def test_the_track_number_tells_two_alike_apart(self):
        self.fake.album(1, ["Intro", "B", "Intro"])
        self.fetched(1, 3, "Intro")
        self.fake.entry(1)
        self.run_it()
        self.assertEqual(self.fake.calls[0][2]["files"][0]["trackIds"], [103])

    def test_what_lidarr_wont_take_stays(self):
        self.fake.album(1, ["A", "B"])
        self.fetched(1, 1, "A")
        self.fake.wont_import.add("A")
        self.fake.entry(1)
        self.assertIn("didn't go in: 1-1.m4a", self.run_it())
        self.assertEqual(len(self.fake.queue), 1)

    def test_a_busy_lidarr_is_asked_once(self):
        for number in (1, 2):
            self.fake.album(number, ["A"])
            self.fetched(number, 1, "A")
            self.fake.entry(number)
        self.fake.busy = True
        with mock.patch.object(importer, "IMPORT_TIMEOUT", 0):
            self.assertIn("Artist - Album 1: Lidarr is busy and will import its 1 songs", self.run_it())
            self.assertEqual(self.run_it(), "")
        self.assertEqual(([c[0] for c in self.fake.calls], len(self.fake.queue)), (["POST"], 2))

    def test_finished_imports_dont_hold_it_up(self):
        self.fake.album(1, ["A"])
        self.fetched(1, 1, "A")
        self.fake.entry(1)
        self.fake.commands = [{"id": 4, "name": "ManualImport", "status": "completed"}, {"id": 3, "name": "RescanFolders", "status": "queued"}]
        self.run_it()
        self.assertEqual([c[0] for c in self.fake.calls], ["POST", "DELETE"])

    def test_the_latest_try_wins(self):
        self.fake.album(1, ["A"])
        os.remove(self.fetched(1, 1, "A", name="old.m4a"))
        new = self.fetched(1, 1, "A", name="new.m4a")
        self.fake.entry(1)
        self.run_it()
        self.assertEqual(self.fake.calls[0][2]["files"][0]["path"], new)

    def test_says_so_when_lidarr_wont_answer(self):
        self.assertIn("Lidarr answered 401 to /api/v1/queue", self.run_it(key="wrong"))
        self.assertEqual(self.rc, 1)


class Install(unittest.TestCase):
    def test_installed_and_switched_on(self):
        text = COMMON.read_text()
        body = text[text.index("\nconfigure_arr() {"):]
        body = body[:body.index("\n}\n")]
        self.assertIn('"$assets_dir/khione-youtube-import" /usr/local/lib/khione/khione-youtube-import', body)
        self.assertIn("{khione-youtube-import.service,khione-youtube-import.timer} /etc/systemd/system/", body)
        self.assertLess(body.index("khione-youtube-import.timer"), body.index("systemctl_live daemon-reload"))
        self.assertRegex(MODE.read_text(), r"(?m)^  khione-youtube-import\.timer\b")

    def test_matches_set_up_downloads_and_the_stack(self):
        setup = load("khione-arr-setup")
        self.assertEqual((importer.CLIENT, importer.QUALITY), (setup.YOUTUBE, setup.YOUTUBE_QUALITY))
        unit = (ARR / "khione-youtube-import.service").read_text()
        self.assertIn("StandardInput=file:/usr/local/lib/khione/khione-youtube-import\n", unit)
        self.assertIn("exec -T youtube python3 -I -\n", unit)
        self.assertIn("--status running --quiet youtube 2>/dev/null", unit)
        compose = (ARR / "docker-compose.yml").read_text()
        self.assertIn(f"ipv4_address: {setup.YOUTUBE_IP}\n", compose)
        for name in setup.YOUTUBE_SERVICES:
            self.assertRegex(compose, rf"(?m)^  {name}:\n    image: \S+@sha256:[^\n]+\n    profiles: \[{setup.YOUTUBE_PROFILE}\]$")


if __name__ == "__main__":
    unittest.main()
