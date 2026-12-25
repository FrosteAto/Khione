"""Tests for payload/editions/server/arr/khione-lidarr-search, its unit and how it's installed.

    python3 -I tools/tests/test_khione_lidarr_search.py -v

Runs the helper against a fake Prowlarr, Lidarr and Lidarr catalogue on 127.0.0.1. LIDARR_READS
is how Lidarr itself reads an upload's name (its Parser.cs), so the tests can check that what
the helper hands over ends up as the right artist and album.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import re
import sys
import tempfile
import threading
import time
import unicodedata
import unittest
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
ARR = REPO / "payload/editions/server/arr"
MODE = REPO / "payload/editions/server/mode.sh"
COMMON = REPO / "payload/common/lib/common.sh"
sys.dont_write_bytecode = True


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(ARR / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", [str(REPO / "payload/editions/server/lib"), *sys.path]):
        loader.exec_module(module)
    return module


search = load_script("khione-lidarr-search")
TORZNAB = "http://torznab.com/schemas/2015/feed"
KEY, LIDARR_KEY = "p" * 32, "l" * 32

LIDARR_READS = [re.compile(r, re.I) for r in (
    r"^(?P<artist>.+?)(?: - )(?:.+?)?(?P<disco>Discography|Discografia).+?(?P<end>\d{4})",
    r"^(?P<artist>.+?)\W*(?P<disco>Discography|Discografia)",
    r"^(?:\(.+?\))(?:\W*(?:\[(?P<source>.+?)\]))?\W*(?P<artist>.+?)(?: - )(?P<album>.+?)(?: - )(?P<year>\d{4})",
    r"^(?P<artist>.+?)[-](?P<album>.+?)[-](?:[\(|\[]?)(?P<version>.+?(?:Edition)?)(?:[\)|\]]?)[-](?P<source>\d?CD|WEB).+?(?P<year>\d{4})",
    r"^(?P<artist>.+?)[-](?P<album>.+?)[-](?P<source>\d?CD|WEB).+?(?P<year>\d{4})",
    r"^(?:(?P<artist>.+?)(?: - )+)(?P<album>.+?)\W*\([^\[\]]*?(?P<year>\d{4})",
    r"^(?:(?P<artist>.+?)(?: - )+)(?P<album>.+?)\W*(?: - )(?P<year>\d{4})\W*(?:\(|\[)",
    r"^(?:(?P<artist>.+?)(?: - )+)(?P<album>.+?)\W*(?:\(|\[)",
    r"^(?:(?P<artist>.+?)(?: - )+)(?P<album>.+?)\W*(?P<year>\d{4})",
    r"^(?:(?P<artist>.+?)(?:-)+)(?P<album>.+?)\W*(?:\(|\[)",
)]
A_DATE = re.compile(r"^(.*?)(?<!\d)((?:\d{4})[_.-](?:[0-1][0-9])[_.-](?:[0-3][0-9])|(?:[0-1][0-9])[_.-](?:[0-3][0-9])[_.-](?:\d{4}))(?!\d)")


def lidarr_clean(text):
    text = re.sub(r"((?:\b|_)(?<!^)([aà](?!$)|an|the|and|or|of)(?!$)(?:\b|_))|\W|_", "", text, flags=re.I).lower()
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def lidarr_reads(title):
    """(artist, album, year) the way Lidarr compares them, or None if it can't read the name."""
    title = re.sub(r"\.[a-z0-9]{2,4}$", "", title, flags=re.I)
    title = re.sub(r"(?:(480|720|1080|2160|320)[ip]|[xh][\W_]?26[45]|DD\W?5\W1|[<>*|]|(8|10)b(it)?)\s*", "", title, flags=re.I)
    if date := A_DATE.match(title):
        title = date[1] + date[2]
    for pattern in LIDARR_READS:
        if found := pattern.match(title):
            groups = found.groupdict()
            return lidarr_clean(groups["artist"]), lidarr_clean(groups.get("album") or "everything"), groups.get("year")
    return None


class Fake:
    def __init__(self, test):
        self.log = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                parts = urllib.parse.urlsplit(self.path)
                query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
                fake.log.append((parts.path, query, dict(self.headers)))
                status, headers, body = fake.handle(parts.path, query, self.headers)
                self.send_response(status)
                for name, value in {"Content-Length": str(len(body)), **headers}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        test.addCleanup(self.stop)

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


class FakeProwlarr(Fake):
    """One site, which finds an upload when every word asked for is in its name."""

    def __init__(self, test):
        super().__init__(test)
        self.uploads, self.raw, self.music, self.slow, self.broken = [], False, True, {}, set()

    def add(self, title, categories=(3000, 3040), **more):
        self.uploads.append({"title": title, "guid": f"https://site.example/{len(self.uploads)}", "categories": categories, **more})

    def words(self, query):
        return " ".join(filter(None, (query.get(k) for k in ("q", "artist", "album"))))

    def searches(self):
        return [self.words(query) for path, query, _ in self.log if query.get("t") in ("music", "search")]

    def handle(self, path, query, headers):
        if path.endswith("/download"):
            return 301, {"Location": "magnet:?xt=urn:btih:abc"}, b""
        if query.get("apikey") != KEY:
            return 401, {}, b"<error/>"
        if query["t"] == "caps":
            engine = ' searchEngine="raw"' if self.raw else ""
            audio = f'<audio-search available="yes" supportedParams="q,artist,album"{engine}/>' if self.music else '<audio-search available="no"/>'
            return 200, {}, (f'<caps><limits default="100" max="100"/><searching><search available="yes" supportedParams="q"{engine}/>'
                             f"{audio}</searching></caps>").encode()
        asked = self.words(query)
        time.sleep(self.slow.get(asked, 0))
        if asked in self.broken:
            return 429, {"Retry-After": "60"}, b'<error code="429" description="too many"/>'
        fold = lambda s: unicodedata.normalize("NFKC", s).lower()
        found = [u for u in self.uploads if all(w in fold(u["title"]) for w in fold(asked).split())]
        channel = "".join(
            f'<item><title>{u["title"].replace("&", "&amp;").replace("<", "&lt;")}</title><guid>{u["guid"]}</guid>'
            f'<link>http://{headers["Host"]}/5/download?link=x</link>' + "".join(f"<category>{c}</category>" for c in u["categories"])
            + f'<torznab:attr name="seeders" value="3"/><torznab:attr name="infohash" value="{u.get("hash", "")}" /></item>' for u in found)
        return 200, {"Content-Type": "application/rss+xml; charset=utf-8"}, (
            f'<?xml version="1.0" encoding="UTF-8"?><rss version="1.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:torznab="{TORZNAB}">'
            f"<channel><title>Prowlarr</title>{channel}</channel></rss>").encode()


class FakeLidarr(Fake):
    def __init__(self, test):
        super().__init__(test)
        self.artists, self.albums = [], {}

    def add(self, name, titles, mbid=None):
        artist = {"id": len(self.artists) + 1, "artistName": name, "foreignArtistId": mbid or f"mbid-{len(self.artists) + 1}"}
        self.artists.append(artist)
        self.albums[artist["id"]] = [
            {"title": t[0], "releaseDate": f"{t[1]}-03-01T00:00:00Z" if t[1] else None, "disambiguation": t[2] if len(t) > 2 else "",
             "releases": [{"title": other} for other in (t[0], *t[3:])]} for t in titles]
        return artist

    def handle(self, path, query, headers):
        if headers["X-Api-Key"] != LIDARR_KEY:
            return 401, {}, b"{}"
        payload = self.artists if path.endswith("/artist") else self.albums[int(query["artistId"])]
        return 200, {}, json.dumps(payload).encode()


class FakeCatalogue(Fake):
    def __init__(self, test):
        super().__init__(test)
        self.names, self.down = {}, False

    def handle(self, path, query, headers):
        mbid = path.rsplit("/", 1)[1]
        if self.down or mbid not in self.names:
            return 429, {}, b""
        return 200, {}, json.dumps({"artistname": "x", "artistaliases": self.names[mbid], "Albums": []}).encode()


SUISEI = "星街すいせい"
ALBUMS = [("Specter", 2023), ("Still Still Stellar", 2021), ("Stellar Stellar", 2024), ("ビビデバ", 2024), ("ビビデバ (Instrumental)", 2024),
          ("GHOST", 2021), ("新星目録", 2025, "", "Shinsei Mokuroku"), ("彗星", 2025), ("駆けろ / 天球、彗星は夜を跨いで", 2021),
          ("もうどうなってもいいや - Movie edition -", 2025), ("もうどうなってもいいや", 2025), ("月陽-ツキアカリ-", 2020), ("KING", 2021)]


class Case(unittest.TestCase):
    def setUp(self):
        self.prowlarr, self.lidarr, self.catalogue = FakeProwlarr(self), FakeLidarr(self), FakeCatalogue(self)
        self.lidarr.add(SUISEI, ALBUMS, "suisei")
        self.lidarr.add("David Bowie", [("Low", 1977), ("“Heroes”", 1977)], "bowie")
        self.catalogue.names = {"suisei": ["Suisei Hoshimachi", "Suisei Hosimati", SUISEI, "星街 すいせい", "星街彗星", "Hoshimachi Suisei"],
                                "bowie": ["デヴィッド・ボウイ", "Bowie"]}
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.state = Path(state.name)
        for name, value in {"PROWLARR": self.prowlarr.url, "LIDARR": f"{self.lidarr.url}/api/v1",
                            "CATALOGUE": f"{self.catalogue.url}/artist/", "PATIENCE": 5}.items():
            patch = mock.patch.object(search, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.start()

    def start(self):
        helper = search.make_server(("127.0.0.1", 0), LIDARR_KEY, str(self.state))
        threading.Thread(target=helper.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(helper.server_close)
        self.addCleanup(helper.shutdown)
        self.url = f"http://127.0.0.1:{helper.server_port}"

    def get(self, path="/5/api", **query):
        class Stay(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Stay)
        query = {"apikey": KEY, **query}
        try:
            with opener.open(f"{self.url}{path}?{urllib.parse.urlencode(query)}", timeout=20) as answer:
                return answer.status, answer.headers, answer.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def titles(self, **query):
        status, _, body = self.get(cat="3000,3040", extended="1", offset="0", limit="100", **query)
        self.assertEqual(status, 200)
        return [item.findtext("title") for item in ET.fromstring(body).iter("item")]

    def album(self, album, artist=SUISEI, **more):
        return self.titles(t="music", q="", artist=artist, album=album, **more)

    def assertReads(self, titles, album, artist=SUISEI):
        self.assertTrue(titles)
        for title in titles:
            found = lidarr_reads(title)
            self.assertIsNotNone(found, title)
            self.assertEqual(found[:2], (lidarr_clean(artist), lidarr_clean(album)), title)


class HowLidarrReads(unittest.TestCase):
    """What's wrong without the helper, so the tests below mean something."""

    def test_names_it_reads_and_ones_it_doesnt(self):
        self.assertEqual(lidarr_reads("David Bowie - Low (1977) [FLAC]"), ("davidbowie", "low", "1977"))
        self.assertIsNone(lidarr_reads("[2023.01.25] hololive 星街すいせい - Specter [FLAC]"))
        self.assertNotEqual(lidarr_reads("hololive 星街すいせい - Specter [FLAC]")[0], lidarr_clean(SUISEI))


class Names(Case):
    def test_the_ways_uploads_are_named(self):
        for title, album in {
                "[2023.01.25] hololive 星街すいせい 2ndアルバム「Specter」[FLAC 96kHz/24bit]": "Specter",
                "Hoshimachi Suisei - Specter [FLAC]": "Specter",
                "[230125] 星街すいせい (Hoshimachi Suisei) - Specter [WEB-FLAC-2023]": "Specter",
                "[Hi-Res] Suisei Hoshimachi – Still Still Stellar (2021) [24bit/48kHz]": "Still Still Stellar",
                "星街すいせい - ビビデバ [FLAC]": "ビビデバ",
                "(J-Pop) [WEB] 星街すいせい - ビビデバ (Instrumental) - 2024, FLAC": "ビビデバ (Instrumental)",
                "hololive 星街すいせい - 新星目録": "新星目録",
                "Hoshimachi Suisei – Shinsei Mokuroku [MP3 320]": "新星目録",
                "星街すいせい - 駆けろ/天球、彗星は夜を跨いで [FLAC]": "駆けろ / 天球、彗星は夜を跨いで",
                "星街すいせい - もうどうなってもいいや (Movie Edition) [FLAC]": "もうどうなってもいいや - Movie edition -",
                "HOSHIMACHI SUISEI - 月陽-ツキアカリ- [FLAC]": "月陽-ツキアカリ-",
                "星街すいせい／Ｓｔｅｌｌａｒ　Ｓｔｅｌｌａｒ [FLAC]": "Stellar Stellar"}.items():
            with self.subTest(title):
                self.prowlarr.uploads.clear()
                self.prowlarr.add(title)
                self.start()
                self.assertReads(self.album(album), album)

    def test_the_year_and_quality_stay(self):
        self.prowlarr.add("[2023.01.25] hololive 星街すいせい - Specter [FLAC 96kHz/24bit]")
        (title,) = self.album("Specter")
        self.assertEqual(title, "星街すいせい - Specter (2023) [2023.01.25] hololive [FLAC 96kHz/24bit]")
        self.assertEqual(lidarr_reads(title)[2], "2023")

    def test_not_mistaken_for_another_album(self):
        # A single whose name is part of another's, and one that's a word inside a longer title.
        self.prowlarr.add("星街すいせい - Still Still Stellar [FLAC]")
        self.prowlarr.add("星街すいせい - 天球、彗星は夜を跨いで [FLAC]")
        self.prowlarr.add("星街すいせい - GHOSTLY [FLAC]")
        self.prowlarr.add("星街すいせい - Specter + GHOST [FLAC]")
        for title in self.album("彗星") + self.album("GHOST") + self.album("Stellar Stellar"):
            read = lidarr_reads(title)
            self.assertNotIn(read and read[1], (lidarr_clean("彗星"), "ghost", "stellarstellar"), title)

    def test_a_song_that_shares_its_name_with_a_later_release(self):
        self.prowlarr.add("[Hi-Res][210929]星街すいせい 1stアルバム「Stellar Stellar」[FLAC]")
        self.prowlarr.add("[2021.09.29] 星街すいせい - Stellar Stellar [FLAC]")
        for title in self.album("Stellar Stellar"):
            self.assertNotIn("(2024)", title)

    def test_an_older_album_uploaded_later(self):
        self.prowlarr.add("[2025.10.17] 星街すいせい - GHOST [FLAC]")
        self.assertReads(self.album("GHOST"), "GHOST")

    def test_a_video_isnt_music(self):
        self.prowlarr.add("[MV] Stellar Stellar - Hoshimachi Suisei (HEVC 1080p) (FLAC)")
        self.assertEqual(self.album("Stellar Stellar"), ["[MV] Stellar Stellar - Hoshimachi Suisei (HEVC 1080p) (FLAC)"])

    def test_nothing_is_left_of_a_titles_brackets(self):
        self.prowlarr.add("[2024.03.23] hololive 星街すいせい - ビビデバ (Instrumental) [FLAC]")
        self.assertEqual(self.album("ビビデバ (Instrumental)"), ["星街すいせい - ビビデバ Instrumental (2024) [2024.03.23] hololive [FLAC]"])

    def test_the_artists_own_name_isnt_an_album(self):
        self.prowlarr.add("星街彗星 [FLAC]")
        self.assertEqual(self.album("彗星"), ["星街彗星 [FLAC]"])

    def test_albums_named_after_the_artist(self):
        name = "放課後ティータイム"
        self.lidarr.add(name, [(name, 2009), (f"{name}II", 2010), (f"{name} in MOVIE", 2012), ("Listen!!", 2010)], "htt")
        self.catalogue.names["htt"] = ["Houkago Tea Time"]
        for title, album in {f"[2009.07.22] {name} - {name} [FLAC]": name, f"[TV] {name}「{name} II」[FLAC]": f"{name}II",
                             f"Houkago Tea Time - {name} in MOVIE [FLAC]": f"{name} in MOVIE",
                             f"{name} (Houkago Tea Time) - Listen!! [FLAC]": "Listen!!"}.items():
            with self.subTest(title):
                self.prowlarr.uploads.clear()
                self.prowlarr.add(title)
                self.start()
                self.assertReads(self.album(album, artist=name), album, name)

    def test_a_discography_is_left_alone(self):
        self.prowlarr.add("Hoshimachi Suisei Discography, with Specter [FLAC]")
        self.assertEqual(self.album("Specter"), ["Hoshimachi Suisei Discography, with Specter [FLAC]"])


class Searching(Case):
    def test_every_name_is_searched_once(self):
        self.album("Specter")
        self.assertEqual(sorted(self.prowlarr.searches()), sorted([
            "星街すいせい Specter", "星街すいせい", "Suisei Hoshimachi", "Suisei Hosimati", "星街彗星"]))
        self.prowlarr.log.clear()
        self.album("GHOST")
        self.assertEqual(self.prowlarr.searches(), ["星街すいせい GHOST"])

    def test_japanese_isnt_garbled(self):
        self.album("ビビデバ")
        self.assertIn("星街すいせい ビビデバ", self.prowlarr.searches())
        self.assertNotIn("ヒヒテハ", " ".join(self.prowlarr.searches()))

    def test_a_long_list_is_searched_for_the_album_too(self):
        for n in range(30):
            self.prowlarr.add(f"Hoshimachi Suisei Live {n}")
        self.album("Specter")
        self.assertIn("Suisei Hoshimachi Specter", self.prowlarr.searches())
        self.assertNotIn("星街彗星 Specter", self.prowlarr.searches())

    def test_only_what_was_searched_for(self):
        self.prowlarr.add("Hoshimachi Suisei - Specter [FLAC]")
        self.prowlarr.add("Hoshimachi Suisei - GHOST [FLAC]")
        self.prowlarr.add("Hoshimachi Suisei - Bibbidiba [FLAC]")
        titles = self.album("Specter")
        self.assertEqual(len(titles), 2)
        self.assertReads(titles[:1], "Specter")
        self.assertEqual(titles[1], "Hoshimachi Suisei - Bibbidiba [FLAC]")  # shown, in case it's the one

    def test_no_upload_twice(self):
        self.prowlarr.add("星街すいせい (Hoshimachi Suisei) - Specter [FLAC]")
        self.assertEqual(len(self.album("Specter")), 1)

    def test_a_search_for_the_artist(self):
        self.prowlarr.add("Hoshimachi Suisei - Specter [FLAC]")
        self.prowlarr.add("星街すいせい - ビビデバ [FLAC]")
        titles = self.titles(t="music", q="", artist=SUISEI)
        self.assertEqual({lidarr_reads(t)[1] for t in titles}, {"specter", lidarr_clean("ビビデバ")})

    def test_a_site_with_only_a_plain_search(self):
        self.prowlarr.music = False
        self.prowlarr.add("Hoshimachi Suisei - Specter [FLAC]")
        self.assertReads(self.titles(t="search", q=f"{SUISEI} Specter"), "Specter")
        self.assertIn("Suisei Hoshimachi", self.prowlarr.searches())

    def test_an_album_with_a_note_on_which_one(self):
        self.lidarr.albums[1][0]["disambiguation"] = "deluxe"
        self.prowlarr.add("Hoshimachi Suisei - Specter [FLAC]")
        self.assertReads(self.album("Specter deluxe"), "Specter")

    def test_later_pages_are_the_sites_own(self):
        self.titles(t="music", q="", artist=SUISEI, album="Specter")
        self.prowlarr.log.clear()
        self.get(t="music", q="", artist=SUISEI, album="Specter", offset="100", limit="100")
        self.assertEqual(self.prowlarr.searches(), ["星街すいせい Specter"])

    def test_an_artist_added_a_moment_ago(self):
        self.album("Specter")
        self.lidarr.add("常闇トワ", [("Aster", 2023)], "towa")
        self.catalogue.names["towa"] = ["Tokoyami Towa"]
        self.prowlarr.add("Tokoyami Towa - Aster [FLAC]")
        self.assertReads(self.album("Aster", artist="常闇トワ"), "Aster", "常闇トワ")

    def test_a_latin_name_with_japanese_releases(self):
        self.lidarr.add("Ninomae Ina'nis", [("VIOLET", 2022), ("記憶の海", 2023)], "ina")
        self.catalogue.names["ina"] = ["一伊那尓栖"]
        self.prowlarr.add("[2022.03.01] hololive 一伊那尓栖 - VIOLET [FLAC]")
        self.assertReads(self.album("VIOLET", artist="Ninomae Ina'nis"), "VIOLET", "Ninomae Ina'nis")


class LeftAlone(Case):
    def test_artists_lidarr_can_read(self):
        self.prowlarr.add("[2023.01.25] David Bowie - Low [FLAC]")
        self.assertEqual(self.album("Low", artist="David Bowie"), ["[2023.01.25] David Bowie - Low [FLAC]"])
        self.assertEqual(self.prowlarr.searches(), ["David Bowie Low"])

    def test_searched_the_way_lidarr_would(self):
        self.lidarr.add("The Beyoncé’s", [("Don’t  Stop! (Live)", 2001)])
        self.album("Don’t  Stop! (Live)", artist="The Beyoncé’s")
        self.assertEqual(self.prowlarr.searches(), ["Beyonce's Don't Stop Live"])

    def test_a_site_that_asks_for_raw_names_gets_them(self):
        self.prowlarr.raw = True
        self.album("“Heroes”", artist="David Bowie")
        self.assertEqual(self.prowlarr.searches(), ["David Bowie “Heroes”"])

    def test_new_uploads(self):
        self.prowlarr.add("Somebody - Something [FLAC]")
        self.assertEqual(self.titles(t="music", q=""), ["Somebody - Something [FLAC]"])
        self.assertEqual(len(self.prowlarr.searches()), 1)

    def test_an_artist_lidarr_doesnt_have(self):
        self.prowlarr.add("Nobody - Nothing [FLAC]")
        self.assertEqual(self.titles(t="search", q="Nobody Nothing"), ["Nobody - Nothing [FLAC]"])

    def test_downloads_and_links(self):
        self.prowlarr.add("Hoshimachi Suisei - Specter [FLAC]")
        _, _, body = self.get(t="music", q="", artist=SUISEI, album="Specter", cat="3000")
        self.assertIn(b"http://172.31.73.2:9696/5/download?link=x", body)  # Prowlarr's own address
        status, headers, _ = self.get("/5/download", link="x", file="y")
        self.assertEqual((status, headers["Location"]), (301, "magnet:?xt=urn:btih:abc"))

    def test_nothing_else_is_reachable(self):
        self.assertEqual(self.get("/api/v1/indexer")[0], 404)
        self.assertEqual(self.prowlarr.log, [])

    def test_seeders_are_still_readable(self):
        self.prowlarr.add("Hoshimachi Suisei - Specter [FLAC]")
        _, _, body = self.get(t="music", q="", artist=SUISEI, album="Specter", cat="3000")
        self.assertEqual(ET.fromstring(body).find(f".//{{{TORZNAB}}}attr").get("value"), "3")

    def test_a_blocked_torrent_is_recognised_again(self):
        # Lidarr 3.1.6 writes its blocks down in capitals and compares them letter for letter.
        self.prowlarr.add("Hoshimachi Suisei - abcdef [FLAC]", hash="abcdef0123")
        self.prowlarr.add("David Bowie - abcdef [FLAC]", hash="ABCdef0123")
        for query in ({"t": "music", "q": "", "artist": SUISEI}, {"t": "search", "q": "David Bowie"}, {"t": "music", "q": ""}):
            _, _, body = self.get(cat="3000", **query)
            found = [a.get("value") for a in ET.fromstring(body).iter(f"{{{TORZNAB}}}attr") if a.get("name") == "infohash"]
            self.assertEqual(set(found), {"ABCDEF0123"}, query)
            self.assertIn(b"abcdef [FLAC]", body)

    def test_lidarr_is_told_to_send_names_untouched(self):
        _, _, body = self.get(t="caps")
        caps = ET.fromstring(body)
        self.assertEqual({caps.find(f"searching/{kind}").get("searchEngine") for kind in ("search", "audio-search")}, {"raw"})


class Trouble(Case):
    def setUp(self):
        super().setUp()
        self.prowlarr.add("星街すいせい - Specter [FLAC]")
        self.prowlarr.add("Hoshimachi Suisei - Specter [MP3]")

    def test_a_refusal_reaches_lidarr(self):
        self.prowlarr.broken.add("星街すいせい Specter")
        status, headers, _ = self.get(t="music", q="", artist=SUISEI, album="Specter")
        self.assertEqual((status, headers["Retry-After"]), (429, "60"))

    def test_another_name_refused(self):
        self.prowlarr.broken.add("Suisei Hoshimachi")
        self.assertEqual(len(self.album("Specter")), 1)
        self.prowlarr.broken.clear()
        self.assertEqual(len(self.album("Specter")), 2)  # it's asked again

    def test_a_slow_site(self):
        self.prowlarr.slow["Suisei Hoshimachi"] = 1.5
        with mock.patch.object(search, "PATIENCE", .5):
            self.assertEqual(len(self.album("Specter")), 1)
        time.sleep(1.5)
        self.prowlarr.log.clear()
        self.assertEqual(len(self.album("Specter")), 2)  # it had finished in the meantime
        self.assertEqual(self.prowlarr.searches(), ["星街すいせい Specter"])

    def test_the_catalogue_down(self):
        self.catalogue.down = True
        self.assertEqual(len(self.album("Specter")), 1)

    def test_names_are_remembered(self):
        self.album("Specter")
        self.catalogue.down = True
        self.start()
        self.assertEqual(len(self.album("Specter")), 2)
        self.assertEqual(len(self.catalogue.log), 1)

    def test_a_damaged_state_file(self):
        (self.state / "names.json").write_text("{")
        self.start()
        self.assertEqual(len(self.album("Specter")), 2)

    def test_lidarr_off(self):
        self.lidarr.stop()
        self.assertEqual(self.album("Specter"), ["星街すいせい - Specter [FLAC]"])

    def test_prowlarr_off(self):
        self.prowlarr.stop()
        self.assertEqual(self.get(t="music", q="", artist=SUISEI, album="Specter")[0], 502)

    def test_keys_stay_out_of_the_log(self):
        out = io.StringIO()
        with contextlib.redirect_stderr(out), contextlib.redirect_stdout(out):
            self.album("Specter")
            self.lidarr.stop()
            self.catalogue.down = True
            self.start()
            self.album("GHOST")
            self.prowlarr.stop()
            self.get(t="music", q="", artist=SUISEI, album="Specter")
        self.assertNotIn(KEY, out.getvalue())
        self.assertNotIn(LIDARR_KEY, out.getvalue())


class Install(unittest.TestCase):
    def test_installed_switched_on_and_let_through(self):
        text = COMMON.read_text()
        body = text[text.index("\nconfigure_arr() {"):]
        body = body[:body.index("\n}\n")]
        self.assertIn('"$assets_dir/khione-lidarr-search" /usr/local/bin/khione-lidarr-search', body)
        self.assertIn("khione-lidarr-search.service", body)
        self.assertLess(body.index("khione-lidarr-search.service"), body.index("systemctl_live daemon-reload"))
        self.assertIn("ufw allow from 172.31.73.0/24 to any port 9697 proto tcp", body)
        self.assertRegex(MODE.read_text(), r"(?m)^  khione-lidarr-search\.service\b")

    def test_the_addresses_match_set_up_downloads(self):
        setup = load_script("khione-arr-setup")
        self.assertEqual(search.LISTEN, (setup.GATEWAY, setup.LIDARR_SEARCH_PORT))
        self.assertEqual(search.PROWLARR_HOST, f"{setup.GLUETUN_IP}:{setup.PROWLARR_PORT}")
        self.assertEqual(search.PROWLARR, setup.URLS["prowlarr"])
        self.assertEqual(search.LIDARR, setup.URLS["lidarr"] + setup.ARRS["lidarr"]["api"])

    def test_the_unit_gives_it_what_it_reads(self):
        unit = (ARR / "khione-lidarr-search.service").read_text()
        self.assertIn("LoadCredential=arr.env:/etc/arr/.env\n", unit)
        self.assertIn("StateDirectory=khione-lidarr-search\n", unit)
        self.assertIn("DynamicUser=yes\n", unit)
        self.assertIn("Restart=always\n", unit)


if __name__ == "__main__":
    unittest.main()
