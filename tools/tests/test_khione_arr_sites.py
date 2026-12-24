"""Tests for payload/editions/server/arr/khione-arr-sites, its units and how they're installed.

    python3 -I tools/tests/test_khione_arr_sites.py -v

Runs the command against a fake Prowlarr, Sonarr, Radarr and Lidarr on 127.0.0.1. The fakes
follow the real ones where it matters: an app tests a site that's switched on and refuses it if
none of its newest uploads fit, saves one that's switched off untested, and doesn't test bulk
edits. Prowlarr's sync finds its own sites in an app by their address.
"""
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import re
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


def load_script():
    loader = importlib.machinery.SourceFileLoader("khione_arr_sites", str(ARR / "khione-arr-sites"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


sites = load_script()

KEYS = {"SONARR_API_KEY": "s" * 32, "RADARR_API_KEY": "r" * 32, "LIDARR_API_KEY": "l" * 32, "PROWLARR_API_KEY": "p" * 32}
WG_KEY = "wireguard-secret"
PROWLARR_URL = "http://172.31.73.2:9696"
MASK = "********"
SHOWS, FILMS, MUSIC, ANIME = 5040, 2040, 3040, 5070
SWITCHES = ("enableRss", "enableAutomaticSearch", "enableInteractiveSearch")
REFUSAL = ("Query successful, but no results in the configured categories were returned from your indexer. "
           "This may be an issue with the indexer or your indexer category settings.")


def fields(item):
    return {f["name"]: f.get("value") for f in item["fields"]}


def field_list(**values):
    return [{"name": k, "value": v} for k, v in values.items()]


class Fake:
    def __init__(self, test, key):
        self.key, self.log = key, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                parts = urllib.parse.urlsplit(self.path)
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw) if raw else None
                query = urllib.parse.parse_qs(parts.query)
                path = re.sub(r"^/api/v\d", "", parts.path)
                fake.log.append((self.command, path, query, body))
                if self.headers.get("X-Api-Key") != fake.key:
                    status, payload = 401, {"error": "Unauthorized"}
                else:
                    status, payload = fake.handle(self.command, path, query, body)
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        test.addCleanup(self.stop)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def calls(self, method, path):
        return [entry for entry in self.log if entry[:2] == (method, path)]


class FakeApp(Fake):
    """Sonarr, Radarr or Lidarr: only its list of sites."""

    def __init__(self, test, key, world, anime=False):
        super().__init__(test, key)
        self.world, self.anime, self.entries, self.refuse_bulk = world, anime, [], False

    def schema(self, implementation):
        extra = {"animeCategories": []} if self.anime else {}
        return {"implementation": implementation, "configContract": f"{implementation}Settings", "name": "", "priority": 25,
                "presets": [{"name": "preset"}], **dict.fromkeys(SWITCHES, True),
                "fields": field_list(baseUrl=None, apiPath="/api", apiKey=None, categories=[], minimumSeeders=1, **extra)}

    def test_site(self, entry):
        """What the app does before it saves a site that's switched on."""
        values = fields(entry)
        site = int(values["baseUrl"].rstrip("/").rsplit("/", 1)[1])
        wanted = {*values["categories"], *(values.get("animeCategories") or [])}
        return any(c in wanted for c, _ in self.world.uploads[site][:100])

    def add(self, entry):
        if any(e["name"].lower() == entry["name"].lower() for e in self.entries):
            return 400, [{"propertyName": "Name", "errorMessage": "Should be unique", "attemptedValue": entry["name"]}]
        values = fields(entry)
        if not values["baseUrl"] or values["apiKey"] != KEYS["PROWLARR_API_KEY"]:
            return 400, [{"propertyName": "ApiKey", "errorMessage": "Invalid API Key", "attemptedValue": values["apiKey"]}]
        if any(entry[s] for s in SWITCHES) and not self.test_site(entry):
            return 400, [{"propertyName": "", "errorMessage": REFUSAL}]
        entry = dict(copy.deepcopy(entry), id=len(self.entries) + 100)
        self.entries.append(entry)
        return 201, entry

    def handle(self, method, path, query, body):
        if (method, path) == ("GET", "/indexer"):
            shown = copy.deepcopy(self.entries)
            for entry in shown:
                for f in entry["fields"]:
                    if f["name"] == "apiKey":
                        f["value"] = MASK
            return 200, shown
        if (method, path) == ("GET", "/indexer/schema"):
            return 200, [self.schema("Newznab"), self.schema("Torznab")]
        if (method, path) == ("POST", "/indexer"):
            return self.add(body)
        if method == "PUT" and path.removeprefix("/indexer/").isdigit():
            entry = next(e for e in self.entries if e["id"] == int(path.removeprefix("/indexer/")))
            if any(body[s] for s in SWITCHES) and not self.test_site(body):
                return 400, [{"propertyName": "", "errorMessage": REFUSAL}]
            entry.update(copy.deepcopy(body))
            return 202, entry
        if (method, path) == ("PUT", "/indexer/bulk"):
            if self.refuse_bulk:
                return 500, {"message": "database is locked"}
            for entry in self.entries:
                if entry["id"] in body["ids"]:
                    entry.update({s: body[s] for s in SWITCHES})
            return 202, []
        return 404, {"message": "NotFound"}

    def names(self):
        return sorted(e["name"] for e in self.entries)


class FakeProwlarr(Fake):
    def __init__(self, test, key):
        super().__init__(test, key)
        self.sites, self.uploads, self.applications, self.apps = [], {}, [], {}
        self.broken = set()
        self.profiles = [{"id": 1, "name": "Standard", "minimumSeeders": 1, **dict.fromkeys(SWITCHES, True)}]

    def add_site(self, name, uploads, categories=(SHOWS, FILMS, MUSIC), **extra):
        site = {"id": len(self.uploads) + 1, "name": name, "enable": True, "protocol": "torrent", "priority": 25,
                "appProfileId": 1, "tags": [], "fields": [{"name": "baseUrl", "value": "https://site.example/", "privacy": "normal"}],
                "capabilities": {"categories": [{"id": c // 1000 * 1000, "name": "kind", "subCategories": [{"id": c, "name": "sub"}]}
                                                for c in categories]}, **extra}
        self.sites.append(site)
        self.uploads[site["id"]] = uploads
        return site

    def sync(self):
        """Prowlarr's ApplicationIndexerSync, for the parts that matter here."""
        for application in self.applications:
            app, settings = self.apps[application["implementation"]], fields(application)
            for site in self.sites:
                url = f"{settings['prowlarrUrl']}/{site['id']}/"
                profile = next(p for p in self.profiles if p["id"] == site["appProfileId"])
                known = {c["id"] for top in site["capabilities"]["categories"] for c in (top, *top["subCategories"])}
                entry = app.schema("Torznab")
                entry.update(name=f"{site['name']} (Prowlarr)", priority=site["priority"], **{s: profile[s] for s in SWITCHES})
                for f in entry["fields"]:
                    f["value"] = {"baseUrl": url, "apiKey": self.key, "minimumSeeders": profile["minimumSeeders"],
                                  "categories": sorted(known & set(settings["syncCategories"])),
                                  "animeCategories": sorted(known & set(settings.get("animeSyncCategories") or []))
                                  }.get(f["name"], f["value"])
                there = next((e for e in app.entries if fields(e)["baseUrl"] == url), None)
                if there:
                    there.update({k: v for k, v in entry.items() if k != "id"})
                elif site["enable"]:
                    app.add(entry)

    def handle(self, method, path, query, body):
        if path == "/applications":
            shown = copy.deepcopy(self.applications)
            for application in shown:
                for f in application["fields"]:
                    if f["name"] == "apiKey":
                        f["value"] = MASK
            return 200, shown
        if path == "/indexer":
            return 200, self.sites
        if path == "/appprofile":
            return 200, self.profiles
        if path == "/search":
            [site], word = map(int, query["indexerIds"]), query["query"][0]
            if site in self.broken:
                return 400, {"message": "Search failed"}
            wanted = set(map(int, query["categories"]))
            return 200, [{"title": title, "categories": [{"id": c, "name": "x"}]} for c, title in self.uploads[site]
                         if word.lower() in title.lower() and c in wanted]
        if (method, path) == ("POST", "/command"):
            self.sync()
            return 201, {"id": 1, "name": body["name"]}
        return 404, {"message": "NotFound"}


# 100 new uploads of another kind, then something old of each kind.
BURIED = [(6000, "something else")] * 100
SHOW, FILM, ALBUM = (SHOWS, "Some.Show.S01.1080p"), (FILMS, "Some.Film.1080p"), (MUSIC, "Some Band - Album [FLAC]")


class Case(unittest.TestCase):
    def setUp(self):
        self.prowlarr = FakeProwlarr(self, KEYS["PROWLARR_API_KEY"])
        self.apps, table = {}, {}
        for address, app in sites.APPS.items():
            fake = FakeApp(self, KEYS[app["key"]], self.prowlarr, anime=app["name"] == "Sonarr")
            self.apps[app["name"]] = fake
            table[address] = dict(app, api=fake.url + urllib.parse.urlsplit(app["api"]).path)
            settings = {"prowlarrUrl": PROWLARR_URL, "baseUrl": address, "apiKey": KEYS[app["key"]],
                        "syncCategories": {"Sonarr": [5000, SHOWS], "Radarr": [2000, FILMS], "Lidarr": [3000, MUSIC]}[app["name"]]}
            if app["name"] == "Sonarr":
                settings["animeSyncCategories"] = [ANIME]
            self.prowlarr.applications.append({"id": len(table), "name": app["name"], "implementation": app["name"],
                                               "syncLevel": "fullSync", "tags": [], "fields": field_list(**settings)})
        self.prowlarr.apps = self.apps
        self.sonarr, self.radarr, self.lidarr = (self.apps[n] for n in ("Sonarr", "Radarr", "Lidarr"))
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.tmp / "arr.env").write_text("# Managed by Khione\nMEDIA_DIR=/mnt/x\n" + f"WIREGUARD_PRIVATE_KEY={WG_KEY}\n"
                                          + "".join(f"{k}={v}\n" for k, v in KEYS.items()))
        self.clock = 1_000_000.0
        self.enterContext(mock.patch.multiple(sites, APPS=table, PROWLARR=self.prowlarr.url + "/api/v1"))
        self.enterContext(mock.patch.object(sites.time, "time", lambda: self.clock))
        self.enterContext(mock.patch.dict(sites.os.environ, {"CREDENTIALS_DIRECTORY": str(self.tmp),
                                                             "STATE_DIRECTORY": str(self.tmp / "state")}))
        (self.tmp / "state").mkdir()

    def run_it(self, expect=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = sites.main()
        text = out.getvalue()
        for secret in (*KEYS.values(), WG_KEY):
            self.assertNotIn(secret, text)
        self.assertEqual(code, expect, text)
        return text

    def searches(self):
        return len(self.prowlarr.calls("GET", "/search"))


class HandsOver(Case):
    def test_a_refused_site_ends_up_switched_on_in_every_app(self):
        site = self.prowlarr.add_site("Example Site", [*BURIED, SHOW, FILM, ALBUM])
        self.prowlarr.sync()
        self.assertEqual([a.names() for a in self.apps.values()], [[], [], []], "the fakes refuse it, as the real ones do")
        text = self.run_it()
        for name, app in self.apps.items():
            [entry] = app.entries
            self.assertEqual(entry["name"], "Example Site (Prowlarr)")
            self.assertTrue(all(entry[s] for s in SWITCHES), name)
            self.assertEqual(fields(entry)["baseUrl"], f"{PROWLARR_URL}/{site['id']}/")
            self.assertEqual(fields(entry)["apiKey"], KEYS["PROWLARR_API_KEY"])
            self.assertIn(f"Example Site: added to {name}", text)
        self.assertEqual(fields(self.lidarr.entries[0])["categories"], [3000, MUSIC])
        self.assertEqual(len(self.prowlarr.calls("POST", "/command")), 1, "one sync, so Prowlarr takes them over")

    def test_it_is_complete_before_prowlarr_syncs(self):
        """Prowlarr's "add and remove only" level never corrects an entry."""
        self.prowlarr.profiles[0].update(minimumSeeders=5, enableRss=False)
        self.prowlarr.add_site("Example Site", [*BURIED, ALBUM], priority=10)
        with mock.patch.object(self.prowlarr, "sync"):
            self.run_it()
        [entry] = self.lidarr.entries
        self.assertEqual([entry[s] for s in SWITCHES], [False, True, True])
        self.assertEqual((entry["priority"], fields(entry)["minimumSeeders"], fields(entry)["apiPath"]), (10, 5, "/api"))
        self.assertNotIn("presets", entry)

    def test_anime_counts_as_shows(self):
        self.prowlarr.add_site("Anime Site", [*BURIED, (ANIME, "[Group] Some Anime - 01 [1080p]")], categories=(ANIME,))
        with mock.patch.object(self.prowlarr, "sync"):
            self.run_it()
        [entry] = self.sonarr.entries
        self.assertEqual((fields(entry)["categories"], fields(entry)["animeCategories"]), ([5000], [ANIME]))
        self.assertEqual((self.radarr.entries, self.lidarr.entries), ([], []))

    def test_music_without_flac(self):
        self.prowlarr.add_site("MP3 Site", [*BURIED, (MUSIC, "Some Band - Album [MP3 320]")])
        self.run_it()
        self.assertEqual(self.lidarr.names(), ["MP3 Site (Prowlarr)"])

    def test_left_switched_off_by_a_failure_prowlarr_switches_it_on(self):
        self.prowlarr.add_site("Example Site", [*BURIED, ALBUM])
        self.lidarr.refuse_bulk = True
        text = self.run_it()
        self.assertIn("Lidarr", text)
        self.assertTrue(self.lidarr.entries[0]["enableRss"])


class Moves(Case):
    """Set Up Downloads gives Lidarr another address for Prowlarr: its search helper's."""
    NEW = "http://172.31.73.1:9697"

    def change_address(self):
        settings = next(a for a in self.prowlarr.applications if a["name"] == "Lidarr")["fields"]
        next(f for f in settings if f["name"] == "prowlarrUrl")["value"] = self.NEW

    def test_a_site_the_app_would_refuse_again(self):
        site = self.prowlarr.add_site("Example Site", [*BURIED, ALBUM], categories=(MUSIC,))
        self.prowlarr.profiles[0]["enableRss"] = False
        self.run_it()
        [entry] = self.lidarr.entries
        self.change_address()
        searches = self.searches()
        with mock.patch.object(self.prowlarr, "sync"):
            text = self.run_it()
        self.assertEqual([e["id"] for e in self.lidarr.entries], [entry["id"]], "moved, not added again")
        self.assertEqual(fields(entry)["baseUrl"], f"{self.NEW}/{site['id']}/")
        self.assertEqual(fields(entry)["apiKey"], KEYS["PROWLARR_API_KEY"])
        self.assertEqual([entry[s] for s in SWITCHES], [False, True, True])
        self.assertIn("Example Site: Lidarr has Prowlarr's new address for it", text)
        self.assertEqual(self.searches(), searches)
        self.assertEqual(self.run_it(), "")

    def test_only_the_app_whose_address_changed(self):
        self.prowlarr.add_site("Example Site", [*BURIED, SHOW, ALBUM])
        self.run_it()
        self.change_address()
        self.run_it()
        self.assertTrue(fields(self.sonarr.entries[0])["baseUrl"].startswith(PROWLARR_URL))
        self.assertTrue(fields(self.lidarr.entries[0])["baseUrl"].startswith(self.NEW))

    def test_a_site_added_by_hand_stays(self):
        self.lidarr.entries.append(dict(self.lidarr.schema("Torznab"), id=7, name="By hand",
                                        fields=field_list(baseUrl="http://192.168.1.9:9696/1/", apiKey="x")))
        self.prowlarr.add_site("Example Site", [*BURIED, ALBUM], categories=(MUSIC,))
        self.change_address()
        self.run_it()
        self.assertEqual(self.lidarr.names(), ["By hand", "Example Site (Prowlarr)"])
        self.assertEqual(fields(self.lidarr.entries[0])["baseUrl"], "http://192.168.1.9:9696/1/")


class LeavesAlone(Case):
    def test_sites_the_apps_have(self):
        self.prowlarr.add_site("Good Site", [SHOW, FILM, ALBUM])
        self.prowlarr.sync()
        self.assertEqual(self.run_it(), "")
        self.assertEqual(self.searches(), 0)
        self.assertEqual(self.prowlarr.calls("POST", "/command"), [])

    def test_apps_a_site_has_nothing_for(self):
        self.prowlarr.add_site("Music Site", [*BURIED, ALBUM])
        text = self.run_it()
        self.assertEqual([a.names() for a in self.apps.values()], [[], [], ["Music Site (Prowlarr)"]])
        self.assertIn("Music Site: a search found no films, so Radarr doesn't get it", text)

    def test_what_prowlarr_leaves_out_on_purpose(self):
        everything = [*BURIED, SHOW, FILM, ALBUM]
        self.prowlarr.add_site("Off Site", everything, enable=False)
        self.prowlarr.add_site("Book Site", everything, categories=(7020,))
        self.prowlarr.add_site("Tagged Site", everything, tags=[4], categories=(MUSIC,))
        self.prowlarr.add_site("Untagged Site", everything, categories=(MUSIC,))
        self.prowlarr.applications[2]["tags"] = [4]
        self.run_it()
        self.assertEqual([a.names() for a in self.apps.values()], [[], [], ["Tagged Site (Prowlarr)"]])

    def test_apps_it_shouldnt_touch(self):
        self.prowlarr.add_site("Example Site", [*BURIED, SHOW, FILM, ALBUM])
        self.prowlarr.applications[0]["syncLevel"] = "disabled"
        elsewhere = next(f for f in self.prowlarr.applications[1]["fields"] if f["name"] == "baseUrl")
        elsewhere["value"] = "http://192.168.1.50:7878"
        with mock.patch.object(self.prowlarr, "sync"):
            self.run_it()
        self.assertEqual([a.names() for a in self.apps.values()], [[], [], ["Example Site (Prowlarr)"]])


class Retries(Case):
    def test_waits_longer_each_time_up_to_a_day(self):
        self.prowlarr.add_site("Empty Site", BURIED, categories=(FILMS,))
        looks = []
        for _ in range(6 * 24 * 3):  # three days of runs, 10 minutes apart
            before = self.searches()
            self.run_it()
            if self.searches() > before:
                looks.append(self.clock)
            self.clock += 600
        gaps = [b - a for a, b in zip(looks, looks[1:])]
        self.assertEqual(gaps, sorted(gaps))
        self.assertLessEqual(gaps[0], 1200)
        self.assertEqual(gaps[-1], 86400)
        self.assertLess(len(looks), 12)

    def test_looks_again_at_once_when_the_site_changes(self):
        site = self.prowlarr.add_site("Fixed Site", BURIED, categories=(FILMS,))
        self.run_it()
        self.run_it()
        self.assertEqual(self.searches(), 1)
        self.prowlarr.uploads[site["id"]] = [*BURIED, FILM]
        site["tags"] = [7]  # the flaresolverr tag, say
        self.run_it()
        self.assertEqual(self.radarr.names(), ["Fixed Site (Prowlarr)"])

    def test_one_broken_site_doesnt_stop_the_rest(self):
        broken = self.prowlarr.add_site("Broken Site", BURIED, categories=(MUSIC,))
        self.prowlarr.broken.add(broken["id"])
        self.prowlarr.add_site("Example Site", [*BURIED, ALBUM], categories=(MUSIC,))
        self.assertIn("Broken Site", self.run_it())
        self.assertEqual(self.lidarr.names(), ["Example Site (Prowlarr)"])

    def test_a_refusal_says_why_without_the_key(self):
        self.prowlarr.add_site("Example Site", [*BURIED, ALBUM], categories=(MUSIC,))
        with mock.patch.object(self.lidarr, "add", lambda entry: (400, [{"errorMessage": "Invalid API Key", "attemptedValue": KEYS["PROWLARR_API_KEY"]}])):
            self.assertIn("Invalid API Key", self.run_it())

    def test_one_app_down_doesnt_stop_the_rest(self):
        self.prowlarr.add_site("Example Site", [*BURIED, SHOW, ALBUM])
        self.sonarr.stop()
        with mock.patch.object(self.prowlarr, "sync"):
            self.assertIn("Sonarr", self.run_it())
        self.assertEqual(self.lidarr.names(), ["Example Site (Prowlarr)"])

    def test_forgets_sites_that_are_gone(self):
        self.prowlarr.add_site("Empty Site", BURIED, categories=(FILMS,))
        self.run_it()
        state = self.tmp / "state/tries.json"
        self.assertEqual(len(json.loads(state.read_text())), 1)
        self.prowlarr.sites.clear()
        self.run_it()
        self.assertEqual(json.loads(state.read_text()), {})

    def test_a_damaged_state_file(self):
        (self.tmp / "state/tries.json").write_text("{")
        self.prowlarr.add_site("Example Site", [*BURIED, ALBUM], categories=(MUSIC,))
        self.run_it()
        self.assertEqual(self.lidarr.names(), ["Example Site (Prowlarr)"])


class NotSetUp(Case):
    def test_quiet_while_the_apps_are_off(self):
        self.prowlarr.stop()
        self.assertEqual(self.run_it(), "")

    def test_a_wrong_key_is_an_error(self):
        self.prowlarr.key = "changed"
        self.assertIn("Prowlarr", self.run_it(expect=1))


class Install(unittest.TestCase):
    def test_installed_and_switched_on(self):
        text = COMMON.read_text()
        body = text[text.index("\nconfigure_arr() {"):]
        body = body[:body.index("\n}\n")]
        self.assertIn('"$assets_dir/khione-arr-sites" /usr/local/bin/khione-arr-sites', body)
        self.assertIn("{khione-arr-sites.service,khione-arr-sites.timer} /etc/systemd/system/", body)
        self.assertLess(body.index("khione-arr-sites.timer"), body.index("systemctl_live daemon-reload"))
        self.assertRegex(MODE.read_text(), r"(?m)^  khione-arr-sites\.timer\b")

    def test_the_apps_match_set_up_downloads(self):
        loader = importlib.machinery.SourceFileLoader("khione_arr_setup", str(ARR / "khione-arr-setup"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        setup = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "path", [str(REPO / "payload/editions/server/lib"), *sys.path]):
            loader.exec_module(setup)
        expected = {f"http://{a['ip']}:{a['port']}": (a["name"], setup.URLS[app] + a["api"], f"{app.upper()}_API_KEY", a["kind"])
                    for app, a in setup.ARRS.items()}
        self.assertEqual({k: (a["name"], a["api"], a["key"], a["kind"]) for k, a in sites.APPS.items()}, expected)
        self.assertEqual(sites.PROWLARR, setup.URLS["prowlarr"] + "/api/v1")
        self.assertEqual(sites.ADDRESSES, (f"http://{setup.GLUETUN_IP}:{setup.PROWLARR_PORT}",
                                           f"http://{setup.GATEWAY}:{setup.LIDARR_SEARCH_PORT}"))

    def test_the_unit_gives_it_what_it_reads(self):
        unit = (ARR / "khione-arr-sites.service").read_text()
        self.assertIn("LoadCredential=arr.env:/etc/arr/.env\n", unit)
        self.assertIn("StateDirectory=khione-arr-sites\n", unit)
        self.assertIn("DynamicUser=yes\n", unit)
        self.assertIn("IPAddressDeny=any\nIPAddressAllow=localhost\n", unit)


if __name__ == "__main__":
    unittest.main()
