"""Tests for payload/editions/server/arr/khione-failed-imports, its units and how they're installed.

    python3 -I tools/tests/test_khione_failed_imports.py -v

Runs the command against a fake Lidarr on 127.0.0.1, with downloads in a temporary folder. Most
songs in them are small text files saying how long they are and what their tags say. Where one is
cut or unpacked it's real sound, with the real ffmpeg and 7-Zip.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
ARR = REPO / "payload/editions/server/arr"
MODE = REPO / "payload/editions/server/mode.sh"
COMMON = REPO / "payload/common/lib/common.sh"
sys.dont_write_bytecode = True
KEY = "l" * 32
HOUR, DAY = 3600, 86400
BROKEN = {"message": "Object reference not set to an instance of an object."}
TORRENTS, YOUTUBE = "qBittorrent", "YouTube (last resort)"
QUALITIES = ("Unknown", "MP3-128", "MP3-VBR-V2", "MP3-VBR-V0", "MP3-320", "AAC-VBR", "AAC-256", "OGG Vorbis Q6", "WMA",
             "FLAC", "FLAC 24bit", "ALAC", "APE", "WavPack", "WAV")
TEN = [(f"{word} Song", 180 + 7 * i) for i, word in enumerate(
    "Amber Birch Cedar Dune Ember Fjord Grove Harbour Island Juniper".split())]


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(ARR / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module  # dataclasses look their module up
    with mock.patch.object(sys, "path", [str(REPO / "payload/editions/server/lib"), *sys.path]):
        loader.exec_module(module)
    return module


imports = load("khione-failed-imports")
real_probe = imports.probe


def pretend_probe(path):
    """What a pretend song says about itself. ffprobe's answer for a real one."""
    with open(path, "rb") as f:
        raw = f.read()
    if not raw.startswith(b"{"):
        return real_probe(path)
    facts = json.loads(raw)
    codec = {".flac": "flac", ".mp3": "mp3", ".m4a": "aac"}[os.path.splitext(path)[1]]
    return {"length": facts["length"], "codec": codec, "rate": 44100, "bits": facts.get("bits", 16),
            "bitrate": facts.get("bitrate", 320_000), "tags": facts.get("tags", {})}


class Lidarr:
    """The parts of Lidarr this uses, with a library in a folder."""

    def __init__(self, library):
        self.library = library
        self.albums, self.queue, self.history, self.deleted, self.commands, self.files = {}, [], [], [], [], {}
        self.clients = {TORRENTS: False, YOUTUBE: True}
        self.settings = {"autoRedownloadFailed": True, "autoRedownloadFailedFromInteractiveSearch": True}
        self.refuse, self.other_commands = set(), []

    def album(self, title, *editions, artist="The Pretenders of Khione", names=()):
        """An album, with the first edition the one Lidarr expects."""
        number = len(self.albums) + 1
        releases = []
        for e, songs in enumerate(editions):
            discs = songs if isinstance(songs[0], list) else [songs]
            tracks, absolute = [], 0
            for d, disc in enumerate(discs, 1):
                for n, (name, seconds) in enumerate(disc, 1):
                    absolute += 1
                    tracks.append({"id": number * 10000 + e * 1000 + absolute, "title": name, "duration": int(seconds * 1000), "mediumNumber": d,
                                   "trackNumber": str(n), "absoluteTrackNumber": absolute, "trackFileId": 0})
            releases.append({"id": number * 100 + e, "title": names[e] if e < len(names) else title, "disambiguation": "",
                             "monitored": e == 0, "tracks": tracks})
        self.albums[number] = {"id": number, "title": title, "artistId": 7, "artist": {"artistName": artist}, "anyReleaseOk": True,
                               "releaseDate": "1999-05-01T00:00:00Z", "releases": releases}
        return self.albums[number]

    def own(self, album, quality="FLAC", only=None):
        """Put the expected edition's songs in the library."""
        for track in album["releases"][0]["tracks"][:only]:
            self.link(album, track, quality)

    def link(self, album, track, quality):
        track["trackFileId"] = len(self.files) + 1
        self.files[track["trackFileId"]] = {"id": track["trackFileId"], "albumId": album["id"], "quality": {"quality": {"name": quality}}}

    def failed(self, path, *albums, title=None, client=TORRENTS, picked=True, state="importFailed", status="warning"):
        download = f"D{len(self.queue) + len(self.deleted) + len(self.commands):03d}{Path(path).name}"
        for album in albums or [None]:
            self.queue.append({"id": 500 + len(self.queue), "downloadId": download, "title": title or Path(path).name, "downloadClient": client,
                               "outputPath": str(path), "trackedDownloadState": state, "trackedDownloadStatus": status,
                               **({"albumId": album["id"]} if album else {})})
            if picked and album:
                self.history.append({"downloadId": download, "eventType": "grabbed", "albumId": album["id"]})
        return download

    def edition(self, number):
        return next((a, r) for a in self.albums.values() for r in a["releases"] if r["id"] == number)

    def bring_in(self, command):
        for f in command["files"]:
            album, release = self.edition(f["albumReleaseId"])
            track = next(t for t in release["tracks"] if t["id"] == f["trackIds"][0])
            if track["title"] in self.refuse:
                continue
            for other in album["releases"]:
                other["monitored"] = other is release
            to = self.library / f"{album['title']} {track['mediumNumber']}-{track['trackNumber']}{Path(f['path']).suffix}"
            (shutil.move if command["importMode"] == "move" else shutil.copyfile)(f["path"], to)
            self.link(album, track, f["quality"]["quality"]["name"])
        for download in {f["downloadId"] for f in command["files"]}:
            for entry in [e for e in self.queue if e["downloadId"] == download]:
                expected = next(r for r in self.albums[entry["albumId"]]["releases"] if r["monitored"]) if entry.get("albumId") else None
                if expected and len([f for f in command["files"] if f["downloadId"] == download]) >= len(expected["tracks"]):
                    self.queue = [e for e in self.queue if e["downloadId"] != download]

    def handle(self, method, path, query, body):
        if path == "/queue":  # what it can't tie to an artist is only there when asked for
            return {"records": [e for e in self.queue if e.get("albumId") or query.get("includeUnknownArtistItems") == "true"]}
        if path == "/history":
            return {"records": [h for h in self.history if h["downloadId"] == query["downloadId"]]}
        if path == "/downloadclient":
            return [{"name": n, "removeCompletedDownloads": r} for n, r in self.clients.items()]
        if path == "/config/downloadclient":
            return self.settings
        if path == "/qualitydefinition":
            return [{"quality": {"id": i, "name": n}} for i, n in enumerate(QUALITIES)]
        if path == "/trackfile":
            return [f for f in self.files.values() if f["albumId"] == int(query["albumId"])]
        if path == "/track":
            return self.edition(int(query["albumReleaseId"]))[1]["tracks"]
        if path == "/command" and method == "GET":
            return self.other_commands
        if path == "/command":
            self.commands.append(body)
            self.bring_in(body)
            return {"id": len(self.commands), "status": "started"}
        if path.startswith("/command/"):
            return {"id": 1, "status": "completed"}
        kind, _, number = path[1:].partition("/")
        if kind == "album":
            return self.albums.get(int(number))
        if kind == "queue" and method == "DELETE":
            entry = next(e for e in self.queue if e["id"] == int(number))
            if not entry.get("albumId") and query["removeFromClient"] == query["blocklist"] == "false":
                return BROKEN  # Lidarr 3.1.6 can't ignore what it can't tie to an artist
            self.deleted.append((entry["title"], query))
            self.queue = [e for e in self.queue if e["downloadId"] != entry["downloadId"]]
            return {}
        raise AssertionError(f"{method} {path}")

    def there(self, album):
        """The songs of the edition Lidarr goes by now, that are in the library: {title: quality}."""
        release = next(r for r in album["releases"] if r["monitored"])
        return {t["title"]: self.files[t["trackFileId"]]["quality"]["quality"]["name"] for t in release["tracks"] if t["trackFileId"]}


class Case(unittest.TestCase):
    def setUp(self):
        self.media = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.downloads, library, self.state = self.media / "downloads/music", self.media / "music", self.media / "state"
        for folder in (self.downloads, library, self.state):
            folder.mkdir(parents=True)
        self.lidarr = lidarr = Lidarr(library)

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                url = urllib.parse.urlsplit(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.headers.get("X-Api-Key") != KEY:
                    code, answer = 401, {}
                else:
                    answer = lidarr.handle(self.command, url.path.removeprefix("/api/v1"), dict(urllib.parse.parse_qsl(url.query)),
                                           json.loads(body) if body else None)
                    code = 404 if answer is None else 500 if answer is BROKEN else 200
                data = json.dumps(answer).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_DELETE = do_POST = answer

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}/api/v1"
        (self.media / ".env").write_text(f"# keys\nOTHER=a=b\nMEDIA_DIR={self.media}\nLIDARR_API_KEY={KEY}\n")
        self.now = 1_000_000.0

    def run_it(self, expect=0):
        out = io.StringIO()
        with mock.patch.object(imports, "ENV_FILE", str(self.media / ".env")), mock.patch.object(imports, "LIDARR", self.base), \
                mock.patch.object(imports, "probe", pretend_probe), mock.patch.object(imports, "POLL_SECONDS", 0), \
                mock.patch.object(imports, "SPARE", 0), mock.patch.object(imports.time, "time", lambda: self.now), \
                mock.patch.object(imports.os, "geteuid", lambda: 1000), \
                mock.patch.dict(os.environ, {"STATE_DIRECTORY": str(self.state)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(imports.main(), expect, out.getvalue())
        self.assertFalse((self.media / imports.WORK).exists(), "the folder to work in is still there")
        return out.getvalue()

    def songs(self, name, songs, kind=".flac", tags=True, artist="The Pretenders of Khione", file="{n:02d} - {title}", **facts):
        """A download with a pretend file for each song."""
        folder = self.downloads / name
        folder.mkdir(parents=True, exist_ok=True)
        for n, (title, length) in enumerate(songs, 1):
            says = {"title": title, "track": str(n), "artist": artist} if tags else {}
            (folder / (file.format(n=n, title=title.replace("/", "-")) + kind)).write_text(json.dumps({"length": length, "tags": says, **facts}))
        return folder

    def files(self, folder):
        return {f.relative_to(folder): f.read_bytes() for f in folder.rglob("*") if f.is_file()}

    def cleared(self, title, remove="false"):
        self.assertIn((title, {"removeFromClient": remove, "blocklist": "false", "skipRedownload": "true"}), self.lidarr.deleted)

    def searched_again(self, title, remove="false"):
        self.assertIn((title, {"removeFromClient": remove, "blocklist": "true", "skipRedownload": "false"}), self.lidarr.deleted)


class Fitting(Case):
    def test_another_edition_with_other_words_in_the_titles(self):
        album = self.lidarr.album("Night Trees", [*TEN, ("Bonus One", 200), ("Bonus Two", 210)], TEN)
        folder = self.songs("Night Trees (1999) FLAC", [(f"{t} (2011 Remaster)", s + 1) for t, s in TEN])
        before = self.files(folder)
        self.lidarr.failed(folder, album)
        self.assertIn("10 songs imported; 10 of 10 are in the library.", self.run_it())
        self.assertEqual(self.lidarr.there(album), {t: "FLAC" for t, _ in TEN})
        self.assertTrue(album["releases"][1]["monitored"])
        self.assertEqual(self.lidarr.queue, [])
        self.assertEqual(self.files(folder), before)
        self.assertEqual({c["importMode"] for c in self.lidarr.commands}, {"auto"})
        self.assertEqual(self.run_it(), "")

    def test_one_lidarr_no_longer_ties_to_an_artist(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.failed(self.songs("yoru_no_ki [FLAC]", TEN), album)
        del self.lidarr.queue[0]["albumId"]  # its name says nothing to Lidarr, but the history knows
        self.assertIn("10 songs imported; 10 of 10 are in the library.", self.run_it())
        self.assertEqual(self.lidarr.deleted, [("yoru_no_ki [FLAC]", {"removeFromClient": "false", "blocklist": "true", "skipRedownload": "true"})])

    def test_titles_in_another_alphabet_go_by_length_and_place(self):
        album = self.lidarr.album("よるのき", [(f"うた{'あいうえお'[i]}", 200 + 11 * i) for i in range(5)], artist="ケオネ")
        self.lidarr.failed(self.songs("Yoru no Ki", [(f"Uta {'aiueo'[i]}", 201 + 11 * i) for i in range(5)]), album)
        self.assertIn("5 songs imported", self.run_it())

    def test_files_that_only_have_a_number(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.failed(self.songs("Night Trees", TEN, tags=False, file="Track{n:02d}"), album)
        self.assertIn("10 songs imported", self.run_it())
        # ffmpeg can't copy a pretend song to give it a title, so it goes in as it is.
        self.assertEqual({c["importMode"] for c in self.lidarr.commands}, {"auto"})

    def test_flac_and_mp3_side_by_side(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.songs("Night Trees/MP3", TEN, kind=".mp3")
        self.songs("Night Trees/FLAC", TEN)
        self.lidarr.failed(self.downloads / "Night Trees", album)
        self.run_it()
        self.assertEqual(set(self.lidarr.there(album).values()), {"FLAC"})

    def test_two_discs(self):
        album = self.lidarr.album("Night Trees", [TEN[:5], TEN[5:]])
        self.songs("Night Trees/CD1", TEN[:5])
        self.songs("Night Trees/CD2", TEN[5:], bits=24)
        self.lidarr.failed(self.downloads / "Night Trees", album)
        self.run_it()
        self.assertEqual(sorted(self.lidarr.there(album).values()), ["FLAC"] * 5 + ["FLAC 24bit"] * 5)

    def test_a_song_and_its_instrumental(self):
        single = [("Aurora", 200), ("Aurora (Instrumental)", 200), ("Borealis", 230), ("Borealis (Instrumental)", 230)]
        album = self.lidarr.album("Aurora", single)
        # The other way round, so only the titles can tell them apart.
        self.lidarr.failed(self.songs("Aurora", [single[i] for i in (3, 2, 1, 0)]), album)
        self.run_it()
        tracks = {t["id"]: t["title"] for t in album["releases"][0]["tracks"]}
        went = {tracks[f["trackIds"][0]]: Path(f["path"]).stem.split(" - ")[1] for f in self.lidarr.commands[0]["files"]}
        self.assertEqual(went, {title: title for title, _ in single})

    def test_several_albums_in_one_download(self):
        one, two = self.lidarr.album("Night Trees", TEN), self.lidarr.album("Day Trees", [(f"Sunny {t}", s + 40) for t, s in TEN])
        self.songs("Both/1999 - Night Trees", TEN)
        self.songs("Both/2001 - Day Trees", [(f"Sunny {t}", s + 40) for t, s in TEN])
        self.lidarr.failed(self.downloads / "Both", one, two)
        self.run_it()
        self.assertEqual((len(self.lidarr.there(one)), len(self.lidarr.there(two))), (10, 10))

    def test_most_of_an_album(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.failed(self.songs("Night Trees", TEN[:8]), album)
        self.assertIn("8 songs imported; 8 of 10 are in the library.", self.run_it())
        self.cleared("Night Trees")


class NotTheAlbum(Case):
    def test_another_one_is_looked_for(self):
        album = self.lidarr.album("Night Trees", TEN)
        folder = self.songs("Night Terrors", [(f"Scary {i}", 100 + 31 * i) for i in range(9)])
        self.lidarr.failed(folder, album)
        self.assertIn("its songs don't fit any edition of the album, so Lidarr is looking for another.", self.run_it())
        self.searched_again("Night Terrors")
        self.assertEqual((self.lidarr.there(album), self.lidarr.commands), ({}, []))
        self.assertTrue(folder.is_dir())

    def test_too_little_of_it(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.failed(self.songs("Night Trees", TEN[:3]), album)
        self.run_it()
        self.searched_again("Night Trees")

    def test_a_tribute_with_every_song_on_it(self):
        # An edition Lidarr has no lengths for, which every version would fit.
        album = self.lidarr.album("Night Trees", TEN, [(t, 0) for t, _ in TEN])
        for i in range(4):
            self.songs(f"Various/CD{i}", [(t, s + 20 + i * 9) for t, s in TEN], artist=f"Band {i}")
        self.lidarr.failed(self.downloads / "Various", album)
        self.run_it()
        self.searched_again("Various")

    def test_the_instrumentals(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.failed(self.songs("Night Trees (Instrumentals)", TEN), album)
        self.assertIn("it's another recording (instrumental)", self.run_it())
        self.searched_again("Night Trees (Instrumentals)")

    def test_no_music_or_no_files(self):
        album = self.lidarr.album("Night Trees", TEN)
        (self.downloads / "Pictures").mkdir()
        (self.downloads / "Pictures/cover.jpg").write_text("x")
        self.lidarr.failed(self.downloads / "Pictures", album)
        self.lidarr.failed(self.downloads / "Gone", album)
        out = self.run_it()
        self.assertIn("Pictures: there's no music in it", out)
        self.assertIn("Gone: its files are gone", out)

    def test_not_when_another_download_brought_the_album_in(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.failed(self.songs("Wrong", TEN[:2]), album)
        self.lidarr.failed(self.songs("Right", TEN), album)
        self.assertIn("Wrong: nothing to import, because its songs don't fit any edition of the album. "
                      "The album is in the library already.", self.run_it())
        self.cleared("Wrong")

    def test_ten_searches_at_a_time(self):
        for i in range(12):
            self.lidarr.failed(self.downloads / f"Gone {i}", self.lidarr.album(f"Album {i}", TEN))
        self.run_it()
        self.assertEqual((len(self.lidarr.deleted), len(self.lidarr.queue)), (10, 2))
        self.run_it()
        self.assertEqual(self.lidarr.queue, [])


class AlreadyThere(Case):
    def test_what_the_library_has_stays(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.own(album, only=4)
        had = [t["trackFileId"] for t in album["releases"][0]["tracks"][:4]]
        self.lidarr.failed(self.songs("Night Trees", TEN, bits=24), album)
        self.assertIn("6 songs imported; 10 of 10", self.run_it())
        self.assertEqual([t["trackFileId"] for t in album["releases"][0]["tracks"][:4]], had)
        self.cleared("Night Trees")

    def test_lossless_replaces_lossy_and_nothing_else_does(self):
        for quality, kind, expected in (("AAC-VBR", ".flac", "FLAC"), ("AAC-VBR", ".mp3", "AAC-VBR"), ("FLAC", ".mp3", "FLAC")):
            with self.subTest(quality=quality, kind=kind):
                album = self.lidarr.album(f"Night Trees {quality}{kind}", TEN)
                self.lidarr.own(album, quality)
                self.lidarr.failed(self.songs(f"{quality}{kind}", TEN, kind=kind), album)
                self.run_it()
                self.assertEqual(set(self.lidarr.there(album).values()), {expected})
                self.assertEqual(self.lidarr.queue, [])

    def test_no_second_copy_for_the_mono_disc(self):
        album = self.lidarr.album("Night Trees", [TEN, [(t, s + 1) for t, s in TEN]])
        self.lidarr.own(album, "AAC-VBR", only=10)
        self.lidarr.failed(self.songs("Night Trees", TEN, kind=".m4a"), album)
        self.assertIn("0 songs imported; 10 of 20", self.run_it())
        self.assertEqual(self.lidarr.commands, [])


class LeftAlone(Case):
    def test_what_lidarr_didnt_pick_waits_a_week(self):
        album = self.lidarr.album("Night Trees", TEN)
        folder = self.songs("Mine", TEN[:2])
        self.lidarr.failed(folder, album, picked=False)
        self.assertIn("Mine: left in Lidarr's queue, because its songs don't fit any edition of the album.", self.run_it())
        self.assertEqual(self.run_it(), "")
        self.assertEqual(self.lidarr.deleted, [])
        self.songs("Mine", TEN)
        self.now += 7 * DAY
        self.assertIn("10 songs imported", self.run_it())

    def test_an_album_lidarr_doesnt_know(self):
        self.lidarr.failed(self.songs("Mystery", TEN))
        self.assertIn("because Lidarr doesn't know which album it is.", self.run_it())
        self.assertEqual(len(self.lidarr.queue), 1)

    def test_when_lidarr_is_told_not_to_search_again(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.failed(self.downloads / "Gone", album)
        self.lidarr.settings["autoRedownloadFailed"] = False
        self.assertIn("left in Lidarr's queue", self.run_it())
        self.assertEqual(self.lidarr.deleted, [])

    def test_when_lidarr_refuses_a_song(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.refuse.add("Dune Song")
        self.lidarr.failed(self.songs("Night Trees", TEN[:9]), album)
        self.assertIn("because Lidarr didn't import Dune Song.", self.run_it())
        self.assertEqual((len(self.lidarr.queue), self.lidarr.deleted), (1, []))

    def test_other_downloads(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.failed(self.songs("Night Trees", TEN), album, state="downloading", status="ok")
        self.lidarr.failed(self.songs("Waiting", TEN), album, state="importPending", status="ok")
        self.assertEqual(self.run_it(), "")
        self.assertEqual(len(self.lidarr.queue), 2)

    def test_while_lidarr_still_has_an_import_to_get_to(self):
        self.lidarr.failed(self.songs("Night Trees", TEN), self.lidarr.album("Night Trees", TEN))
        self.lidarr.other_commands = [{"name": "ManualImport", "status": "queued"}]
        self.assertEqual(self.run_it(), "")
        self.lidarr.other_commands = [{"name": "ManualImport", "status": "completed"}, {"name": "RefreshArtist", "status": "started"}]
        self.assertIn("10 songs imported", self.run_it())

    def test_while_the_drive_is_away(self):
        self.lidarr.failed(self.downloads / "Night Trees", self.lidarr.album("Night Trees", TEN))
        shutil.rmtree(self.media / "downloads")
        self.assertIn("The media drive isn't there.", self.run_it(expect=1))
        self.assertEqual(self.lidarr.deleted, [])

    def test_a_wrong_key_is_never_shown(self):
        (self.media / ".env").write_text(f"MEDIA_DIR={self.media}\nLIDARR_API_KEY=wrong-one\n")
        out = self.run_it(expect=1)
        self.assertEqual(out, "Lidarr answered 401 to GET /queue\n")


class FromYouTube(Case):
    def test_waits_for_khiones_own_import_then_takes_whatever_there_is(self):
        album = self.lidarr.album("Night Trees", TEN)
        self.lidarr.failed(self.songs("Night Trees", TEN[:3], kind=".m4a", bitrate=130_000), album, client=YOUTUBE)
        self.assertEqual(self.run_it(), "")
        self.now += HOUR
        self.assertIn("3 songs imported; 3 of 10", self.run_it())
        self.assertEqual(set(self.lidarr.there(album).values()), {"AAC-VBR"})
        self.cleared("Night Trees", remove="true")  # as Lidarr is set to for this one


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg isn't installed")
class RealSound(Case):
    """Songs of a few seconds, and files ffmpeg and 7-Zip have to deal with."""
    SHORT = [("Amber Song", 21), ("Birch Song", 33.5), ("Cedar Song", 17), ("Dune Song", 28)]

    def sound(self, path, seconds, *options):
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=300:sample_rate=44100:duration={seconds}",
                        *options, str(path)], check=True)

    def cue(self, *files):
        lines, n = ['PERFORMER "The Pretenders of Khione"', 'TITLE "Night Trees"'], 0
        for file, songs in files:
            lines.append(f'FILE "{file}" WAVE')
            at = 0
            for title, seconds in songs:
                n += 1
                frames = round(at * 75)
                lines += [f"  TRACK {n:02d} AUDIO", f'    TITLE "{title}"', f"    INDEX 01 {frames // 4500:02d}:{frames // 75 % 60:02d}:{frames % 75:02d}"]
                at += seconds
        return "\r\n".join(lines)

    def right_lengths(self, songs):
        for song, (title, seconds) in zip(songs.values(), self.SHORT, strict=True):
            self.assertAlmostEqual(song["length"], seconds, delta=.02, msg=title)  # a cue sheet counts in 75ths of a second

    def in_library(self):
        return {f.name: real_probe(str(f)) for f in sorted(self.lidarr.library.iterdir())}

    def test_one_long_file_is_cut_by_its_cue_sheet(self):
        album = self.lidarr.album("Night Trees", self.SHORT)
        folder = self.downloads / "Night Trees"
        self.sound(folder / "image.flac", 99.5)
        (folder / "image.cue").write_text(self.cue(("image.wav", self.SHORT)))
        before = self.files(folder)
        self.lidarr.failed(folder, album)
        self.assertIn("4 songs imported; 4 of 4", self.run_it())
        self.assertEqual(self.files(folder), before)
        self.assertEqual([c["importMode"] for c in self.lidarr.commands], ["move"])
        songs = self.in_library()
        self.right_lengths(songs)
        first = songs["Night Trees 1-1.flac"]["tags"]
        self.assertEqual((first["title"], first["track"], first["album"], first["album_artist"], first["date"]),
                         ("Amber Song", "1/4", "Night Trees", "The Pretenders of Khione", "1999"))

    def test_a_file_for_each_side_of_a_record(self):
        album = self.lidarr.album("Night Trees", self.SHORT)
        folder = self.downloads / "Night Trees"
        self.sound(folder / "Side A.flac", 54.5)
        self.sound(folder / "Side B.flac", 45)
        (folder / "Night Trees.cue").write_text(self.cue(("Side A.flac", self.SHORT[:2]), ("Side B.flac", self.SHORT[2:])))
        self.lidarr.failed(folder, album)
        self.assertIn("4 songs imported", self.run_it())
        self.right_lengths(self.in_library())

    def test_the_cue_sheet_inside_the_file(self):
        album = self.lidarr.album("Night Trees", self.SHORT)
        self.sound(self.downloads / "Night Trees/image.flac", 99.5, "-metadata", "cuesheet=" + self.cue(("image.flac", self.SHORT)))
        self.lidarr.failed(self.downloads / "Night Trees", album)
        self.assertIn("4 songs imported", self.run_it())

    def test_a_lossy_file_is_cut_without_calling_it_flac(self):
        album = self.lidarr.album("Night Trees", self.SHORT)
        folder = self.downloads / "Night Trees"
        self.sound(folder / "image.m4a", 99.5, "-c:a", "aac")
        (folder / "image.cue").write_text(self.cue(("image.m4a", self.SHORT)))
        self.lidarr.failed(folder, album)
        self.run_it()
        self.assertEqual(set(self.lidarr.there(album).values()), {"AAC-VBR"})
        self.assertEqual({s["codec"] for s in self.in_library().values()}, {"aac"})

    def test_songs_without_titles_get_them(self):
        album = self.lidarr.album("Night Trees", self.SHORT)
        folder = self.downloads / "Night Trees"
        for n, (_, seconds) in enumerate(self.SHORT, 1):
            self.sound(folder / f"Track{n:02d}.flac", seconds)
        before = self.files(folder)
        self.lidarr.failed(folder, album)
        self.assertIn("4 songs imported", self.run_it())
        self.assertEqual([s["tags"].get("title") for s in self.in_library().values()], [t for t, _ in self.SHORT])
        self.assertEqual(self.files(folder), before)

    @unittest.skipUnless(shutil.which("7z"), "7-Zip isn't installed")
    def test_packed_downloads(self):
        for kind in ("zip", "7z"):
            with self.subTest(kind):
                album = self.lidarr.album(f"Night Trees {kind}", TEN)
                folder = self.songs("Night Trees", TEN)
                (folder / "cover.jpg").write_text("x")
                packed = self.downloads / f"Night Trees.{kind}"
                subprocess.run(["7z", "a", "-bd", str(packed), str(folder)], check=True, capture_output=True)
                shutil.rmtree(folder)
                self.lidarr.failed(packed, album)
                self.assertIn("10 songs imported", self.run_it())
                self.assertEqual({c["importMode"] for c in self.lidarr.commands}, {"move"})
                self.assertTrue(packed.exists())

    def test_a_zip_with_names_the_drive_refuses(self):
        """7-Zip writes names in an old Japanese encoding as they are, which exFAT refuses."""
        names = ("よる/01 - うた.flac", "よる/02 - Café: what?.flac", "../out.flac", "よる/cover.jpg")
        packed, to = self.downloads / "yoru.zip", self.downloads / "to"
        with zipfile.ZipFile(packed, "w") as z:
            for i, name in enumerate(names):
                raw = name.encode("cp932", "ignore")
                z.writestr("x" * (len(raw) - 1) + str(i), name)
        data = packed.read_bytes()
        for i, name in enumerate(names):
            raw = name.encode("cp932", "ignore")
            data = data.replace(b"x" * (len(raw) - 1) + str(i).encode(), raw)
        packed.write_bytes(data)
        with mock.patch.object(imports, "need_room"), \
                mock.patch.object(imports, "run", side_effect=["", imports.Unusable("7z: Cannot open output file")]):
            found = imports.unpack([str(packed)], str(to))
        self.assertEqual([os.path.relpath(f, to) for f in found], ["0/out.flac", "0/よる/01 - うた.flac", "0/よる/02 - Caf_ what_.flac"])

    @unittest.skipUnless(shutil.which("7z"), "7-Zip isn't installed")
    def test_a_broken_archive(self):
        album = self.lidarr.album("Night Trees", TEN)
        (self.downloads / "Night Trees.zip").write_bytes(b"PK\x03\x04nothing else")
        self.lidarr.failed(self.downloads / "Night Trees.zip", album)
        self.assertIn("so Lidarr is looking for another.", self.run_it())

    @unittest.skipUnless(shutil.which("7z"), "7-Zip isn't installed")
    def test_no_room_to_unpack(self):
        folder = self.songs("Night Trees", TEN)
        subprocess.run(["7z", "a", "-bd", f"{folder}.zip", str(folder)], check=True, capture_output=True)
        self.lidarr.failed(f"{folder}.zip", self.lidarr.album("Night Trees", TEN))
        self.lidarr.failed(self.songs("Day Trees", TEN), self.lidarr.album("Day Trees", TEN))
        with mock.patch.object(imports.shutil, "disk_usage", lambda _: mock.Mock(free=10)):
            said = self.run_it()
        self.assertIn("left in Lidarr's queue, because there isn't enough room", said)
        self.assertIn("10 songs imported", said, "the one after it has nothing to unpack")


class Small(unittest.TestCase):
    def test_what_lidarr_calls_the_sound(self):
        for codec, kbps, bits, expected in (("flac", 900, 16, "FLAC"), ("flac", 2900, 24, "FLAC 24bit"), ("alac", 900, 16, "ALAC"),
                                            ("mp3", 320, 16, "MP3-320"), ("mp3", 128.4, 16, "MP3-128"), ("mp3", 245, 16, "MP3-VBR-V0"),
                                            ("mp3", 200, 16, "MP3-VBR-V2"), ("aac", 256, 16, "AAC-256"), ("aac", 131, 16, "AAC-VBR"),
                                            ("vorbis", 190, 16, "OGG Vorbis Q6"), ("ape", 800, 16, "APE"), ("wavpack", 800, 16, "WavPack"),
                                            ("pcm_s16le", 1411, 16, "WAV"), ("wmav2", 192, 16, "WMA"), ("dsd_lsbf", 5000, 1, "Unknown")):
            song = imports.Song("x", 1, "", "", 1, 1, codec=codec, bits=bits, bitrate=int(kbps * 1000))
            self.assertEqual(imports.quality(song), expected, codec)

    def test_later_parts_of_an_archive_arent_opened(self):
        opened = []
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(imports, "run", lambda *args: opened.append(args[-1]) or ""), mock.patch.object(imports, "SPARE", 0):
            imports.unpack(["a.part01.rar", "a.part02.rar", "a.part10.rar", "b.part1.rar", "b.part2.rar", "c.rar", "c.r00", "d.zip"], folder)
        self.assertEqual(list(dict.fromkeys(opened)), ["a.part01.rar", "b.part1.rar", "c.rar", "d.zip"])

    def test_a_cue_sheet_with_a_file_per_song_cuts_nothing(self):
        text = "".join(f'FILE "{n}.wav" WAVE\n  TRACK {n:02d} AUDIO\n    INDEX 01 00:00:00\n' for n in (1, 2, 3))
        self.assertEqual(imports.read_cue(text), {})


class Install(unittest.TestCase):
    def test_installed_and_switched_on(self):
        text = COMMON.read_text()
        body = text[text.index("\nconfigure_arr() {"):]
        body = body[:body.index("\n}\n")]
        self.assertIn('install -Dm755 "$assets_dir/khione-failed-imports" /usr/local/bin/khione-failed-imports', body)
        self.assertIn("{khione-failed-imports.service,khione-failed-imports.timer} /etc/systemd/system/", body)
        self.assertLess(body.index("khione-failed-imports.timer"), body.index("systemctl_live daemon-reload"))
        self.assertRegex(MODE.read_text(), r"(?m)^  khione-failed-imports\.timer\b")
        self.assertRegex(MODE.read_text(), r"(?s)OFFICIAL_PACKAGES=\([^)]*\b7zip\b[^)]*\bffmpeg\b")
        self.assertTrue(os.access(ARR / "khione-failed-imports", os.X_OK))

    def test_matches_the_units_and_set_up_downloads(self):
        unit = (ARR / "khione-failed-imports.service").read_text()
        self.assertIn("ExecStart=/usr/local/bin/khione-failed-imports\n", unit)
        self.assertIn("StateDirectory=khione-failed-imports\n", unit)
        # The condition asks systemd, which answers on a Unix socket.
        self.assertRegex(unit, r"(?m)^ExecCondition=/usr/bin/systemctl ")
        self.assertRegex(unit, r"(?m)^RestrictAddressFamilies=.*\bAF_UNIX\b")
        self.assertIn("OnUnitActiveSec=30min\n", (ARR / "khione-failed-imports.timer").read_text())
        self.assertIn(f'"{imports.YOUTUBE}"', (ARR / "khione-arr-setup").read_text())
        self.assertEqual(imports.YOUTUBE, load("khione-youtube-import").CLIENT)


if __name__ == "__main__":
    unittest.main()
