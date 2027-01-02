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
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import xml.etree.ElementTree as ET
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
songs = load("youtube_songs.py")
sys.modules["khione_songs"] = songs
importer = load("khione-youtube-import")

# The downloader's code around each line that's changed, cut down to what decides something.
APP = {
    "download_client.py": '''import re
import time

_HISTORY_LIMIT = 200


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def caps():
    return (
        '    <search available="yes" supportedParams="q"/>\\n'
        '    <music-search available="yes"'
        ' supportedParams="q,artist,album,year"/>\\n'
        '    <audio-search available="yes"'
        ' supportedParams="q,artist,album,year"/>\\n'
    )


def prune(jobs):
    finished = [j for j in jobs if j == "completed"]
    while len(jobs) > _HISTORY_LIMIT and finished:
        jobs.remove(finished.pop(0))
    return jobs


def outcome(result):
    if result.get("success"):
        return "completed"
    elif result.get("error") == "Busy":
        return "queued"
    else:
        return "failed"
''',
    "downloader.py": '''import re
import yt_dlp


def _client_fallback_chain(config, is_music):
    return ["android", "web"]


def _fold(text):
    return (text or "").casefold()


def _is_official_channel(channel_name, artist_name):
    ch = _fold(channel_name)
    ar = _fold(artist_name)
    if ar and ar in ch:
        return True
    return False


def _is_topic_channel(channel_name, artist_name):
    ch = _fold(channel_name)
    ar = _fold(artist_name)
    return ch.endswith("- topic") and ar in ch


def pick_album(results, artist):
    artist_lower = artist.lower()
    for r in results:
        r_artist_field = r.get("artist") or ""
        r_artists_list = r.get("artists") or []
        r_artist_blob = (r_artist_field + " " + " ".join(a["name"] for a in r_artists_list)).lower()
        if artist_lower not in r_artist_blob:
            continue
        return r


def title_there(track_title_original, yt_title_raw):
    track_norm, yt_norm = _fold(track_title_original), _fold(yt_title_raw)
    if True:
        if track_norm and track_norm not in yt_norm:
            return False
    return True


def order(config=None, is_music=True):
    clients_to_try = _client_fallback_chain(config, is_music) + [None]
    return clients_to_try


def address(cfg):
    opts = {}
    if cfg.get("yt_force_ipv4", True):
        opts["source_address"] = "0.0.0.0"
    return opts


def give_up(vpn, abort_blocked):
    if abort_blocked:
        return "refused"


def candidate(base_artist, channel, entry_artists=(), uploader_field="", provisional=False,
              track_title_original="Song", yt_title_raw="Song"):
    if True:
        return {
            "provisional": provisional,
        }
''',
    "fingerprint.py": '''import requests


def _extract_best_match(results):
    return max(({"acoustid_score": r["score"], **x} for r in results for x in r["recordings"]),
               key=lambda x: x["acoustid_score"], default=None)


def verify_fingerprint(
    results,
    expected_release_group_id=None, accept_score_threshold=0.98,
):
    if expected_release_group_id:
        for result in results:
            for recording in result["recordings"]:
                rgs = recording.get("releasegroups") or []
                if any(
                    rg.get("id") == expected_release_group_id for rg in rgs
                ):
                    return "verified"
    best = _extract_best_match(results)
    if best.get("acoustid_score", 0.0) >= accept_score_threshold:
        return "verified"
    return "mismatch"
''',
    "vpn.py": '''import threading
import time

_state_lock = threading.Lock()
_state = {"block_seen": False, "blocks": 0, "failed_rotations": 0}
MAX_HOLD_FAILURES = 3
ADDRESS = ""
logger = __import__("logging").getLogger("vpn")


def load_config():
    return {}


def control_url(cfg=None):
    return ADDRESS


def note_block(message):
    if "not a bot" in message:
        if not control_url():
            return False  # nothing to rotate with: do not keep a stale flag
        with _state_lock:
            _state["block_seen"] = True
            _state["blocks"] += 1
        return True
    return False


def blocks_seen():
    with _state_lock:
        return _state["blocks"]


def rotates_on_block(cfg=None):
    cfg = cfg if cfg is not None else load_config()
    return bool(control_url(cfg)) and bool(cfg.get("vpn_rotate_on_block", True))


def block_pending(cfg=None):
    cfg = cfg if cfg is not None else load_config()
    if not rotates_on_block(cfg):
        return False
    with _state_lock:
        return (
            _state["block_seen"]
            and _state["failed_rotations"] < MAX_HOLD_FAILURES
        )
''',
    "processing.py": '''import models


def finish(vpn, shutil, client_grab, album_path):
    if True:
        vpn.note_album_finished()  # tracks were attempted: this run used the IP
        return {"error": "All tracks failed to download"}


def look(dedupe_plan, album, artist_name, album_title, search_artist_source, _resolve_track_artists, search):
    if True:
        _resolve_track_artists(
            dedupe_plan.download, artist_name, album_title,
            search_artist_source,
        )
    found = []
    for track in dedupe_plan.download:
        track_title, track_artist, banned_url_set = track["title"], track.get("artist") or artist_name, set()
        base_query = f"{track_artist} {track_title} official audio"

        track_duration_ms, _skip_check = track.get("duration"), None

        def search_youtube_candidates(query, *wanted, **more):
            return search(query)

        def _search_candidates():
            return search_youtube_candidates(
                base_query,
                track_title, track_duration_ms,
                skip_check=_skip_check, banned_urls=banned_url_set,
            )

        if True:
            if album.get("playlist"):
                print(
                    "   No album-playlist match for '%s';"
                    " falling back to per-track search", track_title,
                )
            candidates = _search_candidates()
        found.append(candidates)
    return found


def keep(vresult, candidate, album_ctx=None, track_title="", verify_fingerprint=dict):
    album_ctx, track, track_artist = album_ctx or {}, {}, "Someone"
    best_unverified_candidate = None

    def _drop_held_unverified():
        pass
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
    with mock.patch.dict(sys.modules, {"yt_dlp": mock.Mock(), "models": mock.Mock(), "requests": mock.Mock()}):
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

    def test_lidarr_asks_for_names_as_they_are(self):
        searches = ET.fromstring(f"<searching>{patched('download_client.py')['caps']()}</searching>")
        self.assertEqual([(s.tag, s.get("searchEngine"), s.get("supportedParams")) for s in searches],
                         [("search", "raw", "q"), ("music-search", None, "q,artist,album,year"),
                          ("audio-search", "raw", "q,artist,album,year")])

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

        # And only with the whole title: a video can leave out which version it is.
        self.assertFalse(candidate("X", "X", track_title_original="Song (extended mix)")["by_artist"])

    def test_knows_the_artist_by_other_names(self):
        self.enterContext(mock.patch.dict(songs._names, clear=True))
        app = patched("downloader.py")
        albums = [{"artist": "Someone"}, {"artists": [{"name": "Masaru Imada"}]}]
        self.assertIsNone(app["pick_album"](albums, "今田勝"))
        songs.learn(["今田勝", "Masaru Imada"])
        self.assertEqual(app["pick_album"](albums, "今田勝"), albums[1])
        self.assertTrue(app["_is_topic_channel"]("Masaru Imada - Topic", "今田勝"))
        self.assertTrue(app["_is_official_channel"]("Masaru Imada", "今田勝"))
        self.assertFalse(app["_is_official_channel"]("Masaru Imada fans", "今田勝"))
        self.assertTrue(app["candidate"]("今田勝", "Masaru Imada - Topic")["by_artist"])

    def test_a_title_in_two_languages(self):
        there = patched("downloader.py")["title_there"]
        self.assertTrue(there("青い影 = A Whiter Shade Of Pale", "Shigeo Sekito - 青い影"))
        self.assertTrue(there("Big in Japan (extended mix)", "ROBERT PATTON / BIG IN JAPAN"))
        self.assertFalse(there("青い影 = A Whiter Shade Of Pale", "Shigeo Sekito - Yesterday"))

    def test_the_catalogue_first_then_everyones_videos(self):
        track = {"title": "Hunter (extended mix)", "foreignRecordingId": "r"}
        album = {"tracks": [track]}
        plan = mock.Mock(download=[track])
        look = patched("processing.py")["look"]

        def credit(tracks, of):
            self.assertEqual((tracks, of), ([track], album))
            track.update(by=["Priscilla", "B"], artist="Priscilla & B")
        with mock.patch.object(songs, "credit_songs", credit), \
                mock.patch.object(songs, "from_catalogue", side_effect=[["found"], []]) as catalogue:
            args = (plan, album, "Various Artists", "Album", "album", lambda *a: None, lambda query: [query])
            self.assertEqual(look(*args), [["found"]])
            catalogue.assert_called_with(track, album, "Priscilla", set())
            self.assertEqual(look(*args), [["Priscilla Hunter (extended mix) official audio"]])

    def test_a_remake_isnt_the_song(self):
        verify = patched("fingerprint.py")["verify_fingerprint"]
        sound = [{"score": 1.0, "recordings": [{"title": "Spitfire 2024"}]}]
        self.assertEqual(verify(sound, expected_title="Spitfire"), "mismatch")
        self.assertEqual(verify(sound, expected_title="SPITFIRE (2024)"), "verified")
        self.assertEqual(verify([{"score": 1.0, "recordings": [{}]}], expected_title=""), "mismatch")

    def test_a_numbered_piece_needs_its_own_number(self):
        for a, b, same in (("Gnossienne No. 3", "Gnossienne no. 4", False), ("3 Gymnopédies, No. 1: Lent", "Gymnopédie no. 1", True),
                           ("Sonata, FP 8: II. Rustique", "2. Rustique", True), ("IV. Finale", "Part 4", True), ("IX. Largo", "No. 11", False),
                           ("Song (2016 remaster)", "Song 2", True), ("I Want You", "2 Hearts", True), ("Opening", "No. 3", True)):
            self.assertEqual(songs.same_number(a, b), same, (a, b))
        verify = patched("fingerprint.py")["verify_fingerprint"]
        sound = [{"score": 0.9, "recordings": [{"title": "Gnossienne No. 3", "releasegroups": [{"id": "g"}]}]}]
        for title, verdict in (("Gnossienne no. 3", "verified"), ("Gnossienne no. 4", "mismatch"), ("グノシエンヌ", "verified")):
            self.assertEqual(verify(sound, expected_title=title, expected_release_group_id="g"), verdict, title)

    def test_another_artists_song_of_the_same_name_isnt_the_song(self):
        self.enterContext(mock.patch.dict(songs._names, clear=True))
        verify = patched("fingerprint.py")["verify_fingerprint"]

        def heard(artists, *names, score=1.0):
            recordings = [{"title": "Get Away", "artists": [{"name": n} for n in name.split("+")]} for name in names]
            return verify([{"score": score, "recordings": recordings}], expected_title="GET AWAY", expected_artists=artists)
        self.assertEqual(heard(["松任谷由実"], "Kungs+Boys Noize"), "mismatch")
        self.assertEqual(heard(["松任谷由実"], "Yumi Matsutoya"), "mismatch")
        songs.learn(["松任谷由実", "Yumi Matsutoya"])
        self.assertEqual(heard(["松任谷由実"], "Yumi Matsutoya"), "verified")
        self.assertEqual(heard(["松任谷由実"], "Kungs", "松任谷由実"), "verified")    # one sound, filed under both
        self.assertEqual(heard(["松任谷由実"], "松任谷由実", score=0.9), "mismatch")
        self.assertEqual(heard(["BoA"], "倖田來未+BoA"), "verified")
        self.assertEqual(heard(["倖田來未 & BoA"], "BoA"), "verified")
        self.assertEqual(heard(["Various Artists"], "Kungs"), "verified")    # MusicBrainz didn't say who it's by

    def test_the_artists_own_channel_is_believed_about_who_it_is(self):
        # AcoustID has Dave Rodgers' "Space Boy" as Tsuko G.'s.
        keep, verify = patched("processing.py")["keep"], mock.Mock()
        for candidate, artists in (({"by_artist": True}, ()), ({"by_artist": False}, ["Someone"]), ({}, ["Someone"])):
            keep({"status": "verified"}, candidate, verify_fingerprint=verify)
            self.assertEqual(verify.call_args.kwargs["expected_artists"], artists, candidate)
        verify = patched("fingerprint.py")["verify_fingerprint"]
        sound = [{"score": 1.0, "recordings": [{"title": "Space Boy", "artists": [{"name": "Tsuko G."}]}]}]
        self.assertEqual(verify(sound, expected_title="Space Boy", expected_artists=()), "verified")
        self.assertEqual(verify(sound, expected_title="Other", expected_artists=()), "mismatch")

    def test_unknown_songs_only_from_the_artist_or_a_fans_copy(self):
        keep = patched("processing.py")["keep"]
        unknown = {"status": "unverified"}
        self.assertEqual(keep(unknown, {"by_artist": True}), "kept")
        self.assertFalse(keep(unknown, {"by_artist": False}))
        # The same while AcoustID can't be asked.
        self.assertEqual(keep(None, {"by_artist": True}), "kept")
        self.assertFalse(keep(None, {"by_artist": False}))
        self.assertEqual(keep(unknown, {"keep": 5}), "kept")
        self.assertEqual(keep({"status": "verified"}, {}), "verified")
        artists, named, last = {"by_artist": True}, {"keep": 1}, {"keep": 4}
        self.assertEqual([songs.rather(*pair) for pair in ((artists, named), (named, artists), (named, named), (named, last), (last, named),
                                                           ({}, last), ({}, None))], [True, False, False, True, False, False, False])

    def test_rests_when_youtube_refuses_this_connection(self):
        vpn = patched("vpn.py")
        self.assertTrue(vpn["rotates_on_block"]())  # which is what makes it stop asking
        self.assertTrue(vpn["note_block"]("Sign in to confirm you're not a bot"))
        self.assertFalse(vpn["block_pending"]())  # another way to ask may still work
        give_up = patched("downloader.py")["give_up"]
        give_up(mock.Mock(rest=vpn["rest"]), False)
        self.assertEqual((vpn["blocks_seen"](), vpn["block_pending"]()), (0, False))
        self.assertEqual(give_up(mock.Mock(rest=vpn["rest"]), True), "refused")
        self.assertEqual((vpn["blocks_seen"](), vpn["block_pending"]()), (1, True))
        now = time.time()
        for hours, resting in ((5.9, True), (6.1, False)):
            with mock.patch.object(time, "time", return_value=now + hours * 3600):
                self.assertEqual(vpn["block_pending"](), resting, hours)

    def test_a_vpn_still_gets_a_new_address(self):
        vpn = patched("vpn.py")
        vpn["ADDRESS"] = "http://gluetun"
        vpn["rest"]()
        self.assertEqual((vpn["blocks_seen"](), vpn["block_pending"]()), (0, False))
        vpn["note_block"]("Sign in to confirm you're not a bot")
        self.assertEqual((vpn["blocks_seen"](), vpn["block_pending"]()), (1, True))

    def test_an_album_it_was_refused_waits_its_turn_again(self):
        finish = patched("processing.py")["finish"]
        album = Path(self.enterContext(tempfile.TemporaryDirectory())) / "Album"
        for client, refused, waits in ((True, True, True), (True, False, False), (False, True, False)):
            album.mkdir(exist_ok=True)
            result = finish(mock.Mock(**{"block_pending.return_value": refused}), shutil, client, str(album))
            self.assertEqual((result["error"] == "Busy", album.exists()), (waits, not waits))

    def test_waits_for_lidarr_to_be_back(self):
        outcome = patched("download_client.py")["outcome"]
        with mock.patch.object(time, "sleep") as wait:
            self.assertEqual(outcome({"error": "Busy"}), "queued")
            self.assertEqual(outcome({"error": "Lidarr endpoint not found (404)", "retryable": False}), "failed")
            wait.assert_not_called()
            self.assertEqual(outcome({"error": "Cannot connect to Lidarr", "retryable": True}), "queued")
            wait.assert_called_once_with(60)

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


def credit(name, joined="", artist=None, sort=None, aliases=(), number="a1"):
    return {"name": name, "joinphrase": joined, "artist": {"id": number, "name": artist or name, "sort-name": sort or name,
                                                           "aliases": [{"name": a} for a in aliases]}}


def song(title, seconds, *artists, video="v1"):
    return {"title": title, "duration_seconds": seconds, "artists": [{"name": a} for a in artists], "videoId": video}


class Address(unittest.TestCase):
    """YouTube can refuse a home's IPv4 address while its IPv6 one works."""

    def setUp(self):
        self.tried = []
        for name, value in {"_ipv6": (False, 0)}.items():
            patch = mock.patch.object(songs, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def has_ipv6(self, works=True, name=True):
        def connect(where, timeout):
            self.tried.append(where)
            if not works:
                raise OSError("Network is unreachable")
            return mock.Mock()

        def look_up(*_):
            if not name:
                raise songs.socket.gaierror("no such name")
            return [(0, 0, 0, "", ("2a00::1", 443, 0, 0))]
        with mock.patch.object(songs.socket, "create_connection", connect), mock.patch.object(songs.socket, "getaddrinfo", look_up):
            return songs.has_ipv6()

    def test_whether_there_is_ipv6(self):
        self.assertTrue(self.has_ipv6())
        self.assertTrue(self.has_ipv6(works=False))  # not asked again for 10 minutes
        self.assertEqual(self.tried, [("2a00::1", 443)])
        for answers in ({"works": False}, {"name": False}):
            songs._ipv6 = (True, 0)
            self.assertFalse(self.has_ipv6(**answers))


class Titles(unittest.TestCase):
    def test_the_same_song(self):
        for wanted, found in (
                ("ダイヤルまわして……", "ダイヤルまわして… - Dial Mawashite..."),
                ("Hibi No Moyou", "ヒビノモヨウ - Hibi No Moyou (feat. Kasane Teto)"),
                ("風色メトロに乗って/ Riding the Wind-Colored Metro", "風色メトロに乗って - Kazeiro Metro ni Notte"),
                ("青い影 = A Whiter Shade Of Pale", "A Whiter Shade of Pale"),
                ("MINT BREEZE", "ＭＩＮＴ ＢＲＥＥＺＥ - MINT BREEZE"),
                ("Happy X'Mas (War Is Over) (extended mix)", "Happy X’mas (War is Over) (Extended mix)"),
                ("Rudolph the Red-Nosed Reindeer", "Rudolph The Red-Nosed Reindeer (Stereo LP Version)"),
                ("Heroes", "\"Heroes\" - 2017 Remaster"), ("Café", "Cafe"), ("(Intro)", "Intro"),
                ("Song (live)", "Song - Live"), ("Segu Blue (Poyi)", "Segu Blue"), ("!?", "!?")):
            self.assertEqual(songs.compare(wanted, found), "same", (wanted, found))

    def test_maybe_the_same_song(self):
        for wanted, found in (("Tabeli Te", "Tabali te"), ("Fly Away (extended mix)", "Fly Away")):
            self.assertEqual(songs.compare(wanted, found), "maybe", (wanted, found))

    def test_another_song_or_version(self):
        for wanted, found in (
                ("Song", "Song (Live)"), ("Song (live)", "Song"), ("Song", "Song (Instrumental)"), ("Song (instrumental)", "Song"),
                ("Song", "Song - Karaoke Version"), ("曲", "曲 (カラオケ)"), ("Song", "Song (feat. X) [Remix]"), ("Song", "Song (from Live 8)"),
                ("SEVEN DAYS WAR", "SEVEN DAYS WAR (FOUR PIECES BAND MIX)"), ("Dystopia (Japanese version)", "Dystopia"),
                ("Backstreets (beginning)", "Backstreets (conclusion)"), ("Suite, Part 1", "Suite, Part 2"),
                ("ザ・ワード I = The Word I", "ザ・ワード II = The Word II"), ("Bassekou", "Segu tonjon"),
                ("頓珍漢の宴 – MV edit –", "祭りだヘイカモン – MV edit –"), ("かき", "がき"), ("", "Song"), ("Song", "")):
            self.assertIsNone(songs.compare(wanted, found), (wanted, found))

    def test_not_a_song_that_fits_another_track_better(self):
        self.assertEqual(songs.best_fit("Last Dance (rooftop)", "Last Dance", ["Last Dance (rooftop)", "Else"]), "same")
        self.assertIsNone(songs.best_fit("Last Dance (rooftop)", "Last Dance", ["Last Dance (rooftop)", "Last Dance"]))
        self.assertEqual(songs.best_fit("Last Dance", "Last Dance", ["Last Dance (rooftop)", "Last Dance"]), "same")

    def test_in_a_videos_title(self):
        self.assertEqual(songs.in_title("Black Out", "OVERLOAD / BLACK OUT【頭文字D/INITIAL D】"), "same")
        self.assertEqual(songs.in_title("Black Out (extended mix)", "OVERLOAD / BLACK OUT"), "maybe")
        self.assertEqual(songs.in_title("愛", "愛"), "same")
        for wanted, video in (("Black Out", "Overload - Black Out (Live)"), ("Song (take two)", "Artist - Song"),
                              ("Song (live)", "Artist - Song"), ("愛 = Ai", "Pain"), ("もっと", "篠原涼子「もっと」カラオケ")):
            self.assertIsNone(songs.in_title(wanted, video), (wanted, video))


class Catalogue(unittest.TestCase):
    def setUp(self):
        for known in (songs._names, songs._shown):
            self.enterContext(mock.patch.dict(known, clear=True))
        self.enterContext(mock.patch.object(songs, "_client", None))
        self.asked, self.answers = [], {}
        client = mock.Mock(search=lambda query, filter, limit: self.asked.append((query, filter)) or self.answers.get(query, []))
        self.downloader = mock.Mock(_ytmusicapi_client=mock.Mock(return_value=client))
        self.metadata = mock.Mock()
        self.enterContext(mock.patch.dict(sys.modules, {"downloader": self.downloader, "metadata": self.metadata}))

    def musicbrainz(self, credits, album=()):
        """The answer for an album whose songs r1, r2... have these credits."""
        tracks = [{"recording": {"id": f"r{i}", "artist-credit": c}} for i, c in enumerate(credits, 1)]
        self.metadata._musicbrainz_get.return_value.json.return_value = {"artist-credit": list(album), "media": [{"tracks": tracks}]}

    def album(self, owner, *titles, seconds=200):
        return {"artist": {"artistName": owner}, "releases": [{"foreignReleaseId": "no"}, {"foreignReleaseId": "yes", "monitored": True}],
                "tracks": [{"title": t, "duration": seconds * 1000, "foreignRecordingId": f"r{i}"} for i, t in enumerate(titles, 1)]}

    def find(self, album, number=0, banned=()):
        track = album["tracks"][number]
        return songs.from_catalogue(track, album, (track.get("by") or [album["artist"]["artistName"]])[0], banned)

    def test_who_a_compilations_songs_are_by(self):
        album = self.album("Various Artists", "One", "Two", "Three")
        various = credit("Various Artists", number=songs.NOBODY, aliases=["V.A."])
        self.musicbrainz([[credit("Suzy Lazy", sort="Lazy, Suzy")], [credit("Koda Kumi", " & ", artist="倖田來未"), credit("BoA")]], [various])
        songs.credit_songs(album["tracks"], album)
        (url, query), _ = self.metadata._musicbrainz_get.call_args
        self.assertTrue(url.endswith("/release/yes"))
        self.assertEqual(query["inc"], "recordings+artist-credits+aliases")
        self.assertEqual([(t.get("artist"), t.get("by")) for t in album["tracks"]],
                         [("Suzy Lazy", ["Suzy Lazy"]), ("Koda Kumi & BoA", ["Koda Kumi", "BoA"]), (None, None)])
        self.assertTrue(songs.is_artist("倖田來未&BoA", "Koda Kumi"))
        self.assertFalse(songs.is_artist("V.A.", "Various Artists"))

    def test_the_albums_own_artist_stays_as_written(self):
        album = self.album("関藤繁生", "青い影 = A Whiter Shade Of Pale")
        self.musicbrainz([[credit("セキトオ・シゲオ", artist="関藤繁生", sort="Sekito, Shigeo")]])
        songs.credit_songs(album["tracks"], album)
        self.assertNotIn("artist", album["tracks"][0])
        self.assertTrue(songs.is_artist("Shigeo Sekito", "関藤繁生"))
        self.answers = {"Shigeo Sekito 青い影 = A Whiter Shade Of Pale": [song("A Whiter Shade of Pale", 201, "Shigeo Sekito")]}
        self.assertTrue(self.find(album)[0]["from_official_album"])
        self.assertEqual([q for q, _ in self.asked], ["セキトオ・シゲオ 青い影 = A Whiter Shade Of Pale", *self.answers])

    def test_without_an_answer_it_goes_on(self):
        album = self.album("Artist", "Song")
        self.enterContext(mock.patch.object(songs.time, "sleep"))
        for answer in ({"return_value": None}, {"side_effect": OSError("down")}):
            self.metadata._musicbrainz_get = mock.Mock(**answer)
            songs.credit_songs(album["tracks"], album)
        songs.credit_songs(album["tracks"], {"releases": []})
        self.assertEqual(set(album["tracks"][0]), {"title", "duration", "foreignRecordingId"})
        self.answers = {"Artist Song": [song("Song", 200, "Artist")]}
        self.assertEqual(len(self.find(album)), 1)

    def test_waits_for_musicbrainz_when_its_busy(self):
        album = self.album("Artist", "Song")
        self.musicbrainz([[credit("Artist")]])
        answer = self.metadata._musicbrainz_get.return_value
        self.metadata._musicbrainz_get = mock.Mock(side_effect=[None, None, answer])
        with mock.patch.object(songs.time, "sleep") as wait:
            songs.credit_songs(album["tracks"], album)
        self.assertEqual([c.args[0] for c in wait.call_args_list], [60, 180])
        self.assertEqual(album["tracks"][0]["by"], ["Artist"])

    def test_a_guests_song_under_the_albums_artist(self):
        album = self.album("TAMUSIC", "ナナイロボタン")
        album["tracks"][0]["by"] = ["美里"]
        self.answers = {"美里 ナナイロボタン": [song("ナナイロボタン (feat. Misato)", 200, "TAMUSIC")]}
        self.assertTrue(self.find(album)[0]["from_official_album"])
        album = self.album("Various Artists", "ナナイロボタン")
        album["tracks"][0]["by"] = ["美里"]
        self.answers = {"美里 ナナイロボタン": [song("ナナイロボタン", 200, "Various Artists")]}
        self.assertEqual(self.find(album), [])

    def test_surely_the_song(self):
        self.answers = {"Artist Song": [song("Song", 200, "Else", video="cover"), song("Song (Live)", 200, "Artist", video="live"),
                                        song("Song", 203, "Artist", video="near"), song("SONG", 201, "Someone", "Artist", video="it")]}
        [found] = self.find(self.album("Artist", "Song"))
        self.assertEqual((found["url"], found["channel"]), ("https://music.youtube.com/watch?v=it", "Someone / Artist"))
        self.assertEqual((found["from_official_album"], found["by_artist"], found["score"]), (True, True, 1.0))
        self.assertEqual(self.asked, [("Artist Song", "songs")])
        # Banned because AcoustID had another recording of it, which doesn't matter now.
        self.assertEqual(len(self.find(self.album("Artist", "Song"), banned={found["url"]})), 1)

    def test_its_sound_has_to_prove_it(self):
        self.answers = {"Artist Song": [song("Song", 206, "Artist", video="longer"), song("Songs", 200, "Artist", video="spelt")]}
        found = self.find(self.album("Artist", "Song"))
        self.assertEqual([(f["url"][-6:], f["from_official_album"], f["by_artist"]) for f in found],
                         [("longer", False, True), ("=spelt", False, False)])
        self.assertEqual(len(self.find(self.album("Artist", "Song"), banned={found[0]["url"]})), 1)

    def test_an_artist_with_no_letters_in_their_name(self):
        songs.learn(["・・・・・・・・・", "........."])
        self.assertTrue(songs.is_artist(".........", "・・・・・・・・・"))
        self.assertFalse(songs.is_artist("!!!", "・・・・・・・・・"))
        self.assertTrue(songs.own_channel(["......... - Topic"], "・・・・・・・・・"))
        self.assertFalse(songs.is_artist("", "・・・・・・・・・"))
        self.assertTrue(songs.is_artist("The London Philharmonic Orchestra", "London Philharmonic Orchestra"))

    def same_album(self, lengths=(242, 266, 341, 180), titles=("Thrill Is Gone", "Put It Where You Want It", "Funky Motion", "The Raven"),
                   by="Artist", called="In the Groove", ours=(242, 265, 341, 180), video="v"):
        """The catalogue has the album, its songs under other names; returns what's found for the first of ours."""
        lasting = ours
        ours = self.album("Artist", *("スリル・イズ・ゴーン", "プット・イット", "ファンキー・モーション", "大ガラス", "五", "六")[:len(lasting)])
        for number, (track, seconds) in enumerate(zip(ours["tracks"], lasting), 1):
            track.update(duration=seconds * 1000, mediumNumber=1, absoluteTrackNumber=number)
        ours.update(title="イン・ザ・グルーヴ", id=1)
        ours["tracks"].reverse()    # Lidarr lists them in any order
        self.answers = {"Artist スリル・イズ・ゴーン": [song("Something", 100, "Else")],
                        "Artist イン・ザ・グルーヴ": [{"title": called, "browseId": "MPRE1", "artists": [{"name": by}]}]}
        songs._albums.clear()
        client = self.downloader._ytmusicapi_client.return_value
        client.get_album = mock.Mock(return_value={"title": called, "tracks": [
            song(t, s, by, video=video and f"{video}{i}") for i, (t, s) in enumerate(zip(titles, lengths), 1)]})
        found = self.find(ours, number=-1)
        self.find(ours, number=-1)
        self.assertLessEqual(client.get_album.call_count, 1)    # asked once an album
        return [(f["url"][-2:], f["from_official_album"], f["by_artist"]) for f in found]

    def test_an_album_whose_titles_are_in_another_language(self):
        self.assertEqual(self.same_album(), [("v1", True, True)])
        # MusicBrainz doesn't know how long any of them is, but some have the same title.
        self.assertEqual(self.same_album(ours=(0, 0, 0, 0), titles=("スリル・イズ・ゴーン", "プット・イット", "ファンキー・モーション", "大ガラス")),
                         [("v1", True, True)])
        # Ours has songs theirs doesn't, and a few of the lengths are off.
        self.assertEqual(self.same_album(ours=(246, 265, 341, 180, 200, 99), lengths=(242, 266, 341, 180, 207), titles="ABCDE"),
                         [("v1", True, True)])

        # Every one is a few seconds longer: a gap after each song.
        self.assertEqual(self.same_album(ours=(246, 270, 345, 184, 211, 104), lengths=(242, 266, 341, 180, 207, 100), titles="ABCDEF"),
                         [("v1", True, True)])
        self.assertEqual(self.same_album(ours=(246, 270, 345, 184, 211), lengths=(242, 266, 341, 180, 207), titles="ABCDE"), [])

    def test_an_album_only_listed_in_english(self):
        songs.learn(["小久保隆", "Takashi Kokubo"])
        album = self.album("小久保隆", "春の渓谷", "梅と桜", "新緑散歩", "天の川", seconds=560)
        album.update(title="音のある風景", id=2)
        for number, track in enumerate(album["tracks"], 1):
            track["absoluteTrackNumber"] = number
        self.answers = {"小久保隆 春の渓谷": [song("Else", 9, "Else")],
                        "Takashi Kokubo": [{"title": "Sound Scapes", "browseId": "MPRE2", "artists": [{"name": "Takashi KOKUBO"}]}]}
        self.downloader._ytmusicapi_client.return_value.get_album = mock.Mock(return_value={
            "title": "Sound Scapes", "tracks": [song(t, 560, "Takashi KOKUBO", video=t) for t in ("Spring", "Plum", "Walk", "Milky")]})
        self.assertEqual([f["title"] for f in self.find(album)], ["Spring"])
        # The same when it's only the album's name that's Japanese.
        songs._albums.clear()
        album["artist"]["artistName"] = "MINEHAHA"
        self.answers = {"MINEHAHA 春の渓谷": [song("Else", 9, "Else")],
                        "MINEHAHA": [{"title": "Smile of Water", "browseId": "MPRE3", "artists": [{"name": "Minehaha"}]}]}
        self.assertEqual([f["title"] for f in self.find(album)], ["Spring"])

    def test_a_song_that_cant_be_played_here(self):
        self.assertEqual(self.same_album(video=None), [])

    def test_another_album_isnt_taken_for_it(self):
        self.assertEqual(self.same_album(lengths=(242, 300, 341, 90)), [])
        self.assertEqual(self.same_album(lengths=(253, 266, 341, 180)), [])
        self.assertEqual(self.same_album(lengths=(242, 266), titles=("One", "Two")), [])
        self.assertEqual(self.same_album(by="Else"), [])
        self.assertEqual(self.same_album(called="In the Groove (Instrumental)"), [])
        self.assertEqual(self.same_album(titles=("Thrill Is Gone (Karaoke)", "B", "C", "D")), [])

    def test_not_in_the_catalogue(self):
        self.answers = {"Artist Song": [song("Song", 230, "Artist"), song("Song", None, "Artist"), song("Song", 200, "Artist", video=None),
                                        song("Other", 200, "Artist"), {"title": None}]}
        self.assertEqual(self.find(self.album("Artist", "Song")), [])
        self.assertEqual(self.find(self.album("Artist", "Song", seconds=0)), [])

    def test_a_failed_search_is_tried_once_more_then_left(self):
        client = self.downloader._ytmusicapi_client.return_value
        client.search = mock.Mock(side_effect=OSError("down"))
        self.assertEqual(self.find(self.album("Artist", "Song")), [])
        self.assertEqual(client.search.call_count, 2)
        self.downloader._ytmusicapi_client.return_value = None
        self.assertEqual(self.find(self.album("Artist", "Song")), [])


class Fans(unittest.TestCase):
    def setUp(self):
        for names in (songs._names, songs._shown, songs._albums, songs._translated):
            self.enterContext(mock.patch.dict(names, clear=True))
        songs.learn(["溶けない名前", "Tokenai Namae"])

    def fits(self, title, seconds=201, channel="someone", wanted=("電気信号の妹",), artist="溶けない名前", **more):
        return songs.fan_copy({"title": title, "duration": seconds, "channel": channel}, wanted, [artist], 201, **more) == "named"

    def test_a_fans_copy(self):
        for title in ("溶けない名前 - 電気信号の妹", "Tokenai Namae 電気信号の妹 [Official Audio]", "【溶けない名前】電気信号の妹"):
            self.assertTrue(self.fits(title), title)
        self.assertTrue(self.fits("電気信号の妹", channel="溶けない名前 archive"))
        self.assertTrue(self.fits("溶けない名前 - 電気信号の妹", 206))
        self.assertTrue(self.fits("Tokenai Namae - Sister of Electric Signals", wanted=["電気信号の妹", "Sister of Electric Signals"]))
        self.assertTrue(self.fits("電気信号の妹 (Tokenai Namae / 溶けない名前, 2014)"))
        self.assertTrue(self.fits("溶けない名前 - Speed Lover", wanted=["Speed Lover (Extended Remastered)"]))
        self.assertTrue(self.fits("X JAPAN - Bass Lesson", artist="X JAPAN", wanted=["Bass Lesson"]))
        self.assertTrue(self.fits("電気信号の妹 by 溶けない名前"))
        self.assertTrue(self.fits("溶けない名前 - Stand by Me", wanted=["Stand by Me"]))

    def test_not_the_song_itself(self):
        for title in ("電気信号の妹", "溶けない名前 - 透明通信", "溶けない名前 - 電気信号の妹 (Live)", "溶けない名前 - 電気信号の妹 カラオケ",
                      "溶けない名前 - 電気信号の妹 弾いてみた", "溶けない名前 電気信号の妹 Drum Cover", "溶けない名前 電気信号の妹 guitar tabs",
                      "電気信号の妹 (溶けない名前)", "電気信号の妹（溶けない名前）", "溶けない名前 電気信号の妹 #guitarcover", "溶けない名前 電気信号の妹 空気録音",
                      "溶けない名前「電気信号の妹」歌いました＼(^o^)／", "溶けない名前 電気信号の妹 by koming", "溶けない名前 電気信号の妹 2014 Tour"):
            self.assertFalse(self.fits(title), title)
        self.assertFalse(self.fits("溶けない名前 - 電気信号の妹", 207))
        self.assertFalse(songs.fan_copy({"title": "溶けない名前 - 電気信号の妹", "duration": 201}, ["電気信号の妹"], ["溶けない名前"], 0))

    def test_a_title_written_as_it_sounds(self):
        for japanese, english in (("ペインテッド・パラダイス", "Painted Paradise"), ("ドント・ビー・シリー", "Don't Be Silly"),
                                  ("スリル・イズ・ゴーン", "Thrill Is Gone"), ("パーフェクト・ウォーター", "Perfect Water")):
            self.assertTrue(self.fits(f"Tokenai Namae - {english} [1975]", wanted=[japanese]), english)
            self.assertTrue(self.fits(f"{japanese} / 溶けない名前", wanted=[english]), japanese)
        self.assertFalse(self.fits("Tokenai Namae - Painted Paradise (Live)", wanted=["ペインテッド・パラダイス"]))
        self.assertFalse(self.fits("Tokenai Namae - Funky Motion", wanted=["ペインテッド・パラダイス"]))
        self.assertFalse(self.fits("Tokenai Namae - Painted Parade", wanted=["Painted Paradise"]))

    def test_not_another_song_of_the_album(self):
        album = {"artist": "Kazumi Watanabe", "album_title": "To Chi Ka", "others": ["Unicorn", "To Chi Ka", "Breeze", "Ocean Breeze"]}
        self.assertTrue(self.fits("Kazumi Watanabe - To Chi Ka - Unicorn", wanted=["Unicorn"], **album))
        self.assertTrue(self.fits("Kazumi Watanabe - To Chi Ka", wanted=["To Chi Ka"], **album))
        self.assertFalse(self.fits("Kazumi Watanabe - To Chi Ka - Unicorn", wanted=["To Chi Ka"], **album))
        self.assertFalse(self.fits("Kazumi Watanabe - Ocean Breeze", wanted=["Breeze"], **album))

    def search(self, found, videos, translated=(), banned=(), unheard=True, about={}):
        """What with_fans() makes of it, with these videos in the catalogue, by the query that finds them."""
        songs._translated.clear()
        track = {"title": "電気信号の妹", "duration": 201000, "foreignRecordingId": "r", "by": ["溶けない名前"]}
        album = {"id": 1, "title": "タイムマシンが壊れる前に", "foreignAlbumId": "a", "tracks": [track], "artist": {"artistName": "溶けない名前"}}
        answer = {"releases": [{"media": [{"tracks": [{"title": t, "recording": {"id": "r"}} for t in translated]}]}]}
        musicbrainz = mock.Mock(_musicbrainz_get=mock.Mock(return_value=mock.Mock(json=lambda: answer)))
        with mock.patch.object(songs, "_search", lambda query, kind: [v for t, v in videos if t in query]), \
                mock.patch.object(songs, "unheard", lambda recording: recording == "r" and unheard), \
                mock.patch.object(songs, "_about", lambda url: about.get(url[-1], "")), \
                mock.patch.dict(sys.modules, metadata=musicbrainz):
            result = songs.with_fans(found, track, album, "溶けない名前", banned)
        return [(c["url"][-1], c.get("keep")) for c in result], musicbrainz._musicbrainz_get.call_count

    def test_finds_the_best_among_what_the_downloader_found(self):
        found = [{"url": "1", "title": "Something", "duration": 201, "score": 0.9},
                 {"url": "2", "title": "溶けない名前 - 電気信号の妹", "duration": 202, "score": 0.5}]
        self.assertEqual(self.search(found, []), ([("2", 1), ("1", None)], 0))
        self.assertEqual(found[1]["score"], 1.0)    # or the downloader turns it away for its low score

    def test_the_artists_own_first_then_by_how_it_names_them(self):
        def video(url, channel, title="電気信号の妹", **more):
            return {"url": url, "title": title, "channel": channel, "duration": 201, "score": 0.5, **more}
        found = [video("4", "someone"), video("3", "anyone"), video("2", "fan", "溶けない名前 - 電気信号の妹"), video("1", "溶けない名前 - Topic")]
        about = {"3": "Artist: 溶けない名前"}
        self.assertEqual([url for url, _ in self.search(found, [], about=about)[0]], ["1", "2", "4", "3"])
        # Descriptions are only read if no title or channel has the artist.
        self.assertEqual(self.search(found[:2], [], about=about)[0], [("3", 2), ("4", None)])
        found = [video("4", "someone"), video("3", "anyone")]
        self.assertEqual(self.search(found, [], about={"3": "溶けない名前 covered by me"})[0], [("3", None), ("4", None)])

    def test_reads_only_a_few_descriptions(self):
        found = [{"url": f"{n}", "title": "電気信号の妹", "duration": 201, "score": 0.5} for n in range(9)]
        with mock.patch.object(songs, "READ", 2):
            self.assertEqual(self.search(found, [], about={str(n): "溶けない名前" for n in range(9)})[0][:3], [("0", 2), ("1", 2), ("2", None)])

    def test_one_acoustid_should_have_recognised_comes_last(self):
        found = [{"url": "2", "title": "溶けない名前 - 電気信号の妹", "duration": 202, "score": 0.5}]
        self.assertEqual(self.search(found, [], unheard=False)[0], [("2", 4)])
        for said in ("'96 KATHMANDU PILGRIM Tour", "My cover of 電気信号の妹", "歌ってみた", "#guitarcover", None):
            found[0].pop("keep", None)
            self.assertEqual(self.search(found, [], unheard=False, about={"2": said})[0], [("2", None)], said)
        for fine in ("Album cover art by someone", "Discover more music", "Released 2014"):
            self.assertEqual(self.search(found, [], unheard=False, about={"2": fine})[0], [("2", 4)], fine)

    def test_asks_acoustid_whether_it_has_the_song(self):
        fingerprint = mock.Mock(ACOUSTID_HEADERS={})
        for answer, new in (({"status": "ok", "tracks": []}, True), ({"status": "ok", "tracks": [{"id": "t"}]}, False),
                            ({"status": "error"}, False), (None, False)):
            requests = mock.Mock(get=mock.Mock(return_value=mock.Mock(json=lambda: answer)))
            with mock.patch.dict(sys.modules, requests=requests, fingerprint=fingerprint):
                self.assertEqual(songs.unheard("r"), new, answer)

    def test_looks_for_more_and_in_other_languages(self):
        def video(number, title, seconds=201):
            return {"videoId": number, "title": title, "duration_seconds": seconds, "artists": [{"name": "fan"}]}
        other = [{"url": "9", "title": "Something", "duration": 201}]
        native = [("電気信号の妹", video("1", "溶けない名前 - 電気信号の妹", 204)), ("電気信号の妹", video("2", "溶けない名前/電気信号の妹"))]
        self.assertEqual(self.search(other, native), ([("2", 1), ("1", 1), ("9", None)], 0))
        self.assertEqual(self.search(other, native, banned={"https://youtu.be/2"})[0], [("1", 1), ("9", None)])
        english = [("Electric", video("3", "Tokenai Namae - Electric Sister"))]
        self.assertEqual(self.search(other, english, ["Electric Sister"]), ([("3", 1), ("9", None)], 1))
        self.assertEqual(self.search(other, english)[0], [("9", None)])

    def test_goes_on_when_musicbrainz_is_out(self):
        with mock.patch.dict(sys.modules, metadata=mock.Mock(_musicbrainz_get=mock.Mock(side_effect=OSError))):
            self.assertEqual(songs._translations({"foreignRecordingId": "r"}, {"foreignAlbumId": "a"}), [])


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
