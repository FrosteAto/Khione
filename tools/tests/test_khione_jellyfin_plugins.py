"""Tests for payload/editions/server/jellyfin-plugins/khione-jellyfin-plugins.

    python3 -I tools/tests/test_khione_jellyfin_plugins.py -v

Runs the command against a fake Jellyfin on 127.0.0.1, with systemctl, aide and ip replaced
by stubs and the questions answered by the test. The fake follows the shapes of Jellyfin
12.4's API (PascalCase keys, GUIDs without dashes, /Packages straight from the repo
manifests) and of the Trakt and Ani-Sync plugins' own endpoints.
"""
import builtins
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "payload/editions/server/jellyfin-plugins/khione-jellyfin-plugins"


def load_script():
    loader = importlib.machinery.SourceFileLoader("khione_jellyfin_plugins", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


jp = load_script()

OFFICIAL = "https://repo.jellyfin.org/files/plugin/manifest.json"
ANISYNC_REPO = jp.REPOS["Ani-Sync"]
INTRO_REPO = jp.REPOS["Intro Skipper"]
ADMIN = "1111aaaa2222bbbb3333cccc4444dddd"
GUEST = "5555eeee6666ffff7777000088889999"
ANIME = "f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3"


def package(name, guid, version, abi="12.1.0.0"):
    return {"name": name, "guid": guid, "versions": [{"version": version, "targetAbi": abi}]}


MANIFESTS = {
    OFFICIAL: [
        package("Trakt", "4fe3201e-d6ae-4f2e-8917-e12bda571281", "33.0.0.0"),
        package("TheTVDB", "a677c0da-fac5-4cde-941a-7134223f14c8", "24.0.0.0", "12.0.0.0"),
        package("AniList", "1bd22884-44be-40f3-ad95-fc4a7834ba2c", "15.0.0.0"),
        package("Fanart", "170a157f-ac6c-437a-abdd-ca9c25cebd39", "15.0.0.0"),
    ],
    ANISYNC_REPO: [package("Ani-Sync", "c78f11cf-93e6-4423-8c42-d2c255b70e47", "4.7.0.0", "12.4.0.0")],
    INTRO_REPO: [package("Intro Skipper", "c83d86bb-a1e0-4c35-a113-e2101cf4ee6b", "12.0.8.0", "12.4.0.0")],
}


def type_options(kind, fetchers, order=None):
    return {"Type": kind, "MetadataFetchers": fetchers, "MetadataFetcherOrder": order or fetchers,
            "ImageFetchers": ["TheMovieDb"], "ImageFetcherOrder": ["TheMovieDb"], "ImageOptions": []}


class FakeJellyfin:
    def __init__(self):
        self.lock = threading.Lock()
        self.log = []
        self.tokens = set()
        self.down_until = 0
        self.mal_completes = True  # whether the person finishes signing in to MAL in the browser
        self.users = [
            {"Id": ADMIN, "Name": "admin", "Policy": {"IsAdministrator": True, "IsDisabled": False}},
            {"Id": GUEST, "Name": "guest", "Policy": {"IsAdministrator": False, "IsDisabled": False}},
        ]
        self.passwords = {"admin": "pw", "guest": "gpw"}
        self.repos = [{"Name": "Jellyfin Stable", "Url": OFFICIAL, "Enabled": True}]
        self.installed = {}
        self.configs = {}
        self.folders = [
            {"Name": "Shows", "CollectionType": "tvshows", "ItemId": "f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1",
             "LibraryOptions": {"PathInfos": [{"Path": "/mnt/media/Shows"}], "TypeOptions": [
                 type_options("Series", ["TheMovieDb", "The Open Movie Database"]),
                 type_options("Season", ["TheMovieDb"]),
                 type_options("Episode", ["TheMovieDb", "The Open Movie Database"])]}},
            {"Name": "Films", "CollectionType": "movies", "ItemId": "f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2",
             "LibraryOptions": {"PathInfos": [{"Path": "/mnt/media/Films"}], "TypeOptions": [
                 type_options("Movie", ["TheMovieDb", "The Open Movie Database"])]}},
            # Only Series has its own settings, so Season and Episode start from Jellyfin's defaults.
            {"Name": "Anime", "CollectionType": "tvshows", "ItemId": ANIME,
             "LibraryOptions": {"PathInfos": [{"Path": "/mnt/media/Anime"}], "TypeOptions": [
                 type_options("Series", ["TheMovieDb"], ["TheMovieDb", "The Open Movie Database"])]}},
            {"Name": "Music", "CollectionType": "music", "ItemId": "f4f4f4f4f4f4f4f4f4f4f4f4f4f4f4f4",
             "LibraryOptions": {"TypeOptions": []}},
        ]

    def active(self, plugin_id):
        plugin = self.installed.get(plugin_id)
        return bool(plugin and plugin["Status"] == "Active")

    def available_options(self, content_type):
        def fetcher(name, default=False):
            return {"Name": name, "DefaultEnabled": default}
        tvdb, anilist = self.active(jp.TVDB), self.active(jp.ANILIST)
        base = [fetcher("TheMovieDb", True), fetcher("The Open Movie Database", True)]
        if content_type == "tvshows":
            kinds = {"Series": base + [fetcher("TheTVDB")] * tvdb + [fetcher("AniList")] * anilist,
                     "Season": base[:1] + [fetcher("TheTVDB")] * tvdb,
                     "Episode": base + [fetcher("TheTVDB")] * tvdb + [fetcher("AniList")] * anilist}
        else:
            kinds = {"Movie": base + [fetcher("AniList")] * anilist + [fetcher("TheTVDB")] * tvdb}
        return {"TypeOptions": [{"Type": kind, "MetadataFetchers": fetchers,
                                 "ImageFetchers": [fetcher("TheMovieDb", True), fetcher("Screen Grabber")],
                                 "DefaultImageOptions": [{"Type": "Primary", "Limit": 1}]}
                                for kind, fetchers in kinds.items()]}

    def packages(self):
        return [copy.deepcopy(p) for r in self.repos if r["Enabled"] for p in MANIFESTS.get(r["Url"], [])]

    def handle(self, method, path, query, body, token):
        """Returns (status, body)."""
        if path == "/__restart":
            for plugin in self.installed.values():
                if plugin["Status"] == "Restart":
                    plugin["Status"] = "Active"
            self.down_until = time.monotonic() + 1.5
            return 204, None
        if time.monotonic() < self.down_until:
            return 503, None
        if path == "/System/Info/Public":
            return 200, {"Version": "12.4.0", "StartupWizardCompleted": True}
        if path == "/Users/AuthenticateByName":
            if self.passwords.get(body["Username"]) != body["Pw"]:
                return 401, "Invalid username or password entered."
            new = f"token-{len(self.log)}"
            self.tokens.add(new)
            return 200, {"AccessToken": new, "User": next(u for u in self.users if u["Name"] == body["Username"])}
        if token not in self.tokens:
            return 401, None
        if path == "/Sessions/Logout":
            self.tokens.discard(token)
            return 204, None
        if path == "/Repositories":
            if method == "GET":
                return 200, self.repos
            self.repos = body
            return 204, None
        if path == "/Plugins":
            return 200, list(self.installed.values())
        if path == "/Packages":
            return 200, self.packages()
        if path.startswith("/Packages/Installed/"):
            name = urllib.parse.unquote(path.rsplit("/", 1)[1])
            found = next((p for p in self.packages() if p["name"] == name and jp.guid(p["guid"]) == jp.guid(query["assemblyGuid"])), None)
            if found is None:
                return 404, "Package not found"
            plugin_id = jp.guid(found["guid"])
            self.installed[plugin_id] = {"Id": plugin_id, "Name": name, "Version": found["versions"][0]["version"], "Status": "Restart"}
            self.configs.setdefault(plugin_id, {
                jp.TRAKT: {"TraktUsers": []},
                jp.ANISYNC: {"UserConfig": None, "ProviderApiAuth": None, "callbackUrl": None,
                             "authenticationLinkExpireTimeMinutes": 0},
            }.get(plugin_id, {}))
            return 204, None
        if path.startswith("/Plugins/") and path.endswith("/Configuration"):
            plugin_id = jp.guid(path.split("/")[2])
            if not self.active(plugin_id):
                return 404, None
            if method == "GET":
                return 200, self.configs[plugin_id]
            self.configs[plugin_id] = body
            return 204, None
        if path == "/Users":
            return 200, self.users
        if path == "/Library/VirtualFolders":
            return 200, self.folders
        if path == "/Libraries/AvailableOptions":
            return 200, self.available_options(query["libraryContentType"])
        if path == "/Library/VirtualFolders/LibraryOptions":
            next(f for f in self.folders if f["ItemId"] == body["Id"])["LibraryOptions"] = body["LibraryOptions"]
            return 204, None
        if path.startswith("/Items/") and path.endswith("/Refresh"):
            return 204, None
        if path.startswith("/Trakt/Users/") and self.active(jp.TRAKT):
            user_id = jp.guid(path.split("/")[3])
            users = self.configs[jp.TRAKT]["TraktUsers"]
            entry = next((t for t in users if jp.guid(t["LinkedMbUserId"]) == user_id), None)
            if path.endswith("/Authorize"):
                if entry is None:
                    users.append({"LinkedMbUserId": user_id, "AccessToken": None, "RefreshToken": None,
                                  "SynchronizeCollections": True, "Scrobble": True})
                return 200, {"userCode": "ABCD1234"}
            if path.endswith("/PollAuthorizationStatus"):
                entry["AccessToken"], entry["RefreshToken"] = "trakt-access", "trakt-refresh"
                return 200, {"isAuthorized": True}
        if path == "/AniSync/buildAuthorizeRequestUrl" and self.active(jp.ANISYNC):
            config = self.configs[jp.ANISYNC]
            entry = next((u for u in config.get("UserConfig") or [] if jp.guid(u["UserId"]) == jp.guid(query["user"])), None)
            # Ani-Sync drops the token for a user it has no settings for, or for a link that
            # has already expired, which is every link while the expiry is 0 minutes.
            if self.mal_completes and entry is not None and config.get("authenticationLinkExpireTimeMinutes"):
                entry.setdefault("UserApiAuth", []).append({"Name": "Mal", "AccessToken": "mal-access"})
            return 200, (f"https://myanimelist.net/v1/oauth2/authorize?client_id={query['clientId']}"
                         f"&redirect_uri={query['url']}/AniSync/authCallback&state=s")
        return 404, f"fake: no route for {method} {path}"


def serve(fake, test):
    """Start the fake on a free port; the test stops it when it ends."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self, method):
            parts = urllib.parse.urlsplit(self.path)
            query = dict(urllib.parse.parse_qsl(parts.query))
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            auth = self.headers.get("Authorization", "")
            token = auth.split('Token="', 1)[1].split('"', 1)[0] if 'Token="' in auth else None
            with fake.lock:
                fake.log.append((method, parts.path, query, copy.deepcopy(body)))
                status, reply = fake.handle(method, parts.path, query, body, token)
            raw = b"" if reply is None else json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self.answer("GET")

        def do_POST(self):
            self.answer("POST")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return server


REPORT_HEAD = """Start timestamp: 2026-12-23 01:00:00 +0000 (AIDE 0.19.5)
AIDE found differences between database and filesystem!!
New AIDE database written to /var/lib/aide/aide.db.new.gz

Summary:
  Total number of entries:\t317380
  Added entries:\t\t3
  Removed entries:\t\t0
  Changed entries:\t\t3

---------------------------------------------------
Added entries:
---------------------------------------------------

d++++++++++++++++: /var/lib/jellyfin/plugins/Trakt_33.0.0.0
f++++++++++++++++: /var/lib/jellyfin/plugins/Trakt_33.0.0.0/Trakt.dll
f++++++++++++++++: /var/lib/jellyfin/plugins/configurations/Trakt.xml

---------------------------------------------------
Changed entries:
---------------------------------------------------

d = ... mc..     : /var/lib/jellyfin/plugins
d = ... mc..     : /etc/jellyfin
f = ... mci.H    : /etc/jellyfin/system.xml
"""
REPORT_TAIL = """
---------------------------------------------------
Detailed information about changes:
---------------------------------------------------

Directory: /var/lib/jellyfin/plugins
  Mtime     : 2026-12-22 19:49:35 +0000            | 2026-12-23 01:10:00 +0000

---------------------------------------------------
The attributes of the (uncompressed) database(s):
---------------------------------------------------

/var/lib/aide/aide.db.gz
  SHA256    : abc
"""
OURS_ONLY = REPORT_HEAD + REPORT_TAIL
WITH_OTHERS = (REPORT_HEAD + "f = ... mci..    : /usr/local/bin/khione-jellyfin-plugins\n"
               "f = ... mci..    : /etc/jellyfin/jellyfin.env\n" + REPORT_TAIL)

STUBS = {
    "systemctl": """#!/bin/sh
echo "systemctl $*" >> "$STUB_LOG"
if [ "$1" = restart ]; then
  python3 -I -c 'import os, urllib.request; urllib.request.urlopen(urllib.request.Request(os.environ["FAKE_URL"] + "/__restart", method="POST"))'
fi
""",
    "aide": """#!/bin/sh
echo "aide $*" >> "$STUB_LOG"
cat "$AIDE_REPORT"
: > "$AIDE_NEW_DB"
exit "$AIDE_RC"
""",
    "ip": """#!/bin/sh
case "$*" in
  *wg0*) echo "5: wg0    inet 10.73.0.1/24 scope global wg0" ;;
  *) echo "1.1.1.1 via 192.168.1.1 dev eth0 src 192.168.1.50 uid 0" ;;
esac
""",
}


class Run:
    """One run of the command: fake Jellyfin, stub commands, scripted answers."""

    def __init__(self, test, answers=(), secrets=(), report=OURS_ONLY, aide_rc=4, fake=None, server=None):
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        if server is None:
            fake = FakeJellyfin()
            server = serve(fake, test)
        self.fake, self.server = fake, server
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        (self.tmp / "bin").mkdir()
        for name, text in STUBS.items():
            (self.tmp / "bin" / name).write_text(text)
            (self.tmp / "bin" / name).chmod(0o755)
        (self.tmp / "report").write_text(report)
        (self.tmp / "stub.log").write_text("")
        self.env = {"PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "STUB_LOG": str(self.tmp / "stub.log"),
                    "FAKE_URL": self.url, "AIDE_REPORT": str(self.tmp / "report"),
                    "AIDE_NEW_DB": str(self.tmp / "aide.db.new.gz"), "AIDE_RC": str(aide_rc)}
        self.answers, self.secrets = list(answers), list(secrets)
        self.prompts = []

    def input(self, prompt):
        self.prompts.append(prompt)
        return next((value for key, value in self.answers if key in prompt), "")

    def getpass(self, prompt):
        self.prompts.append(prompt)
        return next(value for key, value in self.secrets if key in prompt)

    def patches(self):
        return [
            mock.patch.dict(os.environ, self.env),
            mock.patch.object(jp, "JELLYFIN", self.url),
            mock.patch.object(jp, "AIDE_DB", str(self.tmp / "aide.db.gz")),
            mock.patch.object(jp, "AIDE_NEW_DB", str(self.tmp / "aide.db.new.gz")),
            mock.patch.object(jp, "AIDE_REPORT_DIR", str(self.tmp)),
            mock.patch("os.geteuid", return_value=0),
            mock.patch.object(builtins, "input", self.input),
            mock.patch.object(jp.getpass, "getpass", self.getpass),
            mock.patch.object(sys, "argv", ["khione-jellyfin-plugins"]),
        ]

    def __call__(self, function=None):
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            for patch in self.patches():
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stdout(output))
            self.rc = (function or jp.main)()
        self.output = output.getvalue()
        self.stub_calls = (self.tmp / "stub.log").read_text().splitlines()
        return self

    def calls(self, method, prefix):
        return [c for c in self.fake.log if c[0] == method and c[1].startswith(prefix)]


SIGN_IN = [("admin username", "admin")]
SECRETS = [("Password", "pw"), ("Client Secret", "mal-secret")]


class FirstRun(unittest.TestCase):
    def setUp(self):
        self.run = Run(self, SIGN_IN + [("Client ID", "mal-client")], SECRETS)()
        self.fake = self.run.fake

    def test_finishes(self):
        self.assertEqual(self.run.rc, 0, self.run.output)
        self.assertIn("Done.", self.run.output)
        self.assertIn("Intro Skipper: finds intros", self.run.output)

    def test_pauses_before_closing(self):
        self.assertIn("Press Enter to close", self.run.prompts[-1])

    def test_adds_both_repositories_once(self):
        posts = self.run.calls("POST", "/Repositories")
        self.assertEqual(len(posts), 1)
        self.assertEqual([r["Url"] for r in posts[0][3]], [OFFICIAL, ANISYNC_REPO, INTRO_REPO])

    def test_installs_all_five_then_restarts(self):
        self.assertEqual(len(self.run.calls("POST", "/Packages/Installed/")), 5)
        self.assertEqual(sorted(p["Name"] for p in self.fake.installed.values()),
                         ["Ani-Sync", "AniList", "Intro Skipper", "TheTVDB", "Trakt"])
        self.assertTrue(all(p["Status"] == "Active" for p in self.fake.installed.values()))
        self.assertEqual(self.run.stub_calls.count("systemctl restart jellyfin.service"), 1)

    def test_anime_library_gets_tvdb_then_anilist(self):
        anime = next(f for f in self.fake.folders if f["ItemId"] == ANIME)
        kinds = {t["Type"]: t for t in anime["LibraryOptions"]["TypeOptions"]}
        self.assertEqual(kinds["Series"]["MetadataFetchers"], ["TheTVDB", "AniList", "TheMovieDb"])
        self.assertEqual(kinds["Series"]["MetadataFetcherOrder"], ["TheTVDB", "AniList", "TheMovieDb", "The Open Movie Database"])
        self.assertEqual(kinds["Season"]["MetadataFetchers"], ["TheTVDB", "TheMovieDb"])
        self.assertEqual(kinds["Episode"]["MetadataFetchers"], ["TheTVDB", "AniList", "TheMovieDb", "The Open Movie Database"])
        self.assertEqual(kinds["Episode"]["ImageOptions"], [{"Type": "Primary", "Limit": 1}])
        self.assertEqual(anime["LibraryOptions"]["PathInfos"], [{"Path": "/mnt/media/Anime"}])
        refreshes = self.run.calls("POST", "/Items/")
        self.assertEqual([c[1] for c in refreshes], [f"/Items/{ANIME}/Refresh"])
        self.assertEqual(refreshes[0][2]["replaceAllMetadata"], "false")

    def test_other_libraries_untouched(self):
        shows = next(f for f in self.fake.folders if f["Name"] == "Shows")
        self.assertEqual(shows["LibraryOptions"]["TypeOptions"][0]["MetadataFetchers"], ["TheMovieDb", "The Open Movie Database"])

    def test_anisync_set_up_and_linked(self):
        port = self.run.server.server_address[1]
        config = self.fake.configs[jp.ANISYNC]
        self.assertEqual(config["ProviderApiAuth"], [{"Name": "Mal", "ClientId": "mal-client", "ClientSecret": "mal-secret"}])
        self.assertEqual(config["callbackUrl"], f"http://10.73.0.1:{port}")
        self.assertEqual(config["authenticationLinkExpireTimeMinutes"], jp.LINK_EXPIRY_MINUTES)
        [entry] = config["UserConfig"]
        self.assertEqual(entry["UserId"], ADMIN)
        self.assertEqual(entry["LibraryToCheck"], [ANIME])
        self.assertTrue(entry["PlanToWatchOnly"])
        self.assertEqual(entry["UserApiAuth"][0]["Name"], "Mal")
        self.assertIn(f"App Redirect URL: http://10.73.0.1:{port}/AniSync/authCallback", self.run.output)
        self.assertIn(f"redirect_uri=http://10.73.0.1:{port}/AniSync/authCallback", self.run.output)
        self.assertIn("admin: linked to MyAnimeList", self.run.output)
        self.assertNotIn("mal-secret", self.run.output)

    def test_trakt_linked_with_collection_sync_off(self):
        [entry] = self.fake.configs[jp.TRAKT]["TraktUsers"]
        self.assertEqual(entry["AccessToken"], "trakt-access")
        self.assertFalse(entry["SynchronizeCollections"])
        self.assertIn("enter this code: ABCD1234", self.run.output)

    def test_signs_out(self):
        self.assertEqual(self.fake.tokens, set())

    def test_accepts_aide_baseline(self):
        self.assertTrue((self.run.tmp / "aide.db.gz").exists())
        self.assertFalse((self.run.tmp / "aide.db.new.gz").exists())
        self.assertIn("systemctl start --no-block aidecheck.service", self.run.stub_calls)
        [report] = self.run.tmp.glob("khione-jellyfin-plugins-aide-*.log")
        self.assertEqual(report.stat().st_mode & 0o777, 0o600)
        self.assertIn("Accepted 6 changes", self.run.output)

    def test_second_run_changes_nothing(self):
        start = len(self.fake.log)
        again = Run(self, SIGN_IN, SECRETS, report=WITH_OTHERS, fake=self.fake, server=self.run.server)()
        self.assertEqual(again.rc, 0, again.output)
        writes = [(m, p) for m, p, _, _ in self.fake.log[start:]
                  if m == "POST" and p not in ("/Users/AuthenticateByName", "/Sessions/Logout")]
        self.assertEqual(writes, [])
        self.assertNotIn("systemctl restart jellyfin.service", again.stub_calls)
        self.assertFalse(any("Client ID" in p for p in again.prompts))
        self.assertIn("Anime: already set up", again.output)
        self.assertIn("admin: already linked to MyAnimeList", again.output)
        self.assertIn("admin: already linked to Trakt", again.output)

    def test_second_run_saves_a_changed_answer(self):
        again = Run(self, SIGN_IN + [("Only anime already on my list", "n")], SECRETS,
                    fake=self.fake, server=self.run.server)()
        self.assertEqual(again.rc, 0, again.output)
        self.assertEqual(len(again.calls("POST", f"/Plugins/{jp.ANISYNC}/Configuration")), 2)
        self.assertFalse(self.fake.configs[jp.ANISYNC]["UserConfig"][0]["PlanToWatchOnly"])

    def test_second_run_leaves_aide_alone_when_something_else_changed(self):
        again = Run(self, SIGN_IN, SECRETS, report=WITH_OTHERS, fake=self.fake, server=self.run.server)()
        self.assertIn("2 changes this didn't make (in /etc, /usr)", again.output)
        self.assertFalse((again.tmp / "aide.db.gz").exists())
        self.assertFalse((again.tmp / "aide.db.new.gz").exists())


class Choices(unittest.TestCase):
    def test_mal_sign_in_not_finished_and_trakt_skipped(self):
        fake = FakeJellyfin()
        fake.mal_completes = False
        server = serve(fake, self)
        run = Run(self, SIGN_IN + [("Client ID", "mal-client"), ("to a Trakt account", "n")], SECRETS,
                  fake=fake, server=server)()
        self.assertEqual(run.rc, 0, run.output)
        self.assertIn("admin: not linked yet", run.output)
        self.assertIn("MyAnimeList: admin isn't linked", run.output)
        self.assertIn("Trakt: admin skipped", run.output)
        self.assertEqual(run.calls("POST", "/Trakt/"), [])

    def test_no_anime_library_leaves_anisync_off(self):
        run = Run(self, SIGN_IN + [("hold anime", "none")], SECRETS)()
        self.assertEqual(run.rc, 0, run.output)
        self.assertIn("MyAnimeList sync stays off", run.output)
        self.assertEqual(run.calls("POST", "/Items/"), [])
        self.assertIsNone(run.fake.configs[jp.ANISYNC]["UserConfig"])

    def test_bad_password_then_non_admin_stops_without_changes(self):
        run = Run(self)
        names, passwords = iter(["admin", "guest", "admin", ""]), iter(["wrong", "gpw", "wrong"])
        run.input = lambda prompt: (run.prompts.append(prompt), next(names))[1]
        run.getpass = lambda prompt: next(passwords)
        run()
        self.assertEqual(run.rc, 1)
        self.assertIn("Press Enter to close", run.prompts[-1])
        self.assertIn("didn't accept that username and password", run.output)
        self.assertIn("guest isn't an administrator", run.output)
        self.assertIn("nothing was changed", run.output)
        self.assertEqual(run.calls("POST", "/Repositories"), [])
        self.assertEqual(run.fake.tokens, set())


class Aide(unittest.TestCase):
    def test_reads_entry_lists_only(self):
        self.assertEqual(jp.aide_changed_paths(OURS_ONLY), [
            "/var/lib/jellyfin/plugins/Trakt_33.0.0.0", "/var/lib/jellyfin/plugins/Trakt_33.0.0.0/Trakt.dll",
            "/var/lib/jellyfin/plugins/configurations/Trakt.xml", "/var/lib/jellyfin/plugins",
            "/etc/jellyfin", "/etc/jellyfin/system.xml"])

    def test_made_by_us(self):
        for path in ("/var/lib/jellyfin/plugins", "/var/lib/jellyfin/plugins/x/y.dll", "/etc/jellyfin", "/etc/jellyfin/system.xml"):
            self.assertTrue(jp.made_by_us(path), path)
        for path in ("/var/lib/jellyfin/plugins-evil", "/etc/jellyfin/jellyfin.env", "/etc", "/var/lib/jellyfin"):
            self.assertFalse(jp.made_by_us(path), path)

    def test_failure_nothing_and_unreadable_keep_the_baseline(self):
        for rc, report, expected in ((18, "", "AIDE failed (exit 18)"), (0, "", "Nothing changed"),
                                     (4, "garbage\n", "Couldn't read AIDE's report")):
            with self.subTest(rc=rc):
                run = Run(self, report=report, aide_rc=rc)(jp.accept_aide_baseline)
                self.assertIn(expected, run.output)
                self.assertFalse((run.tmp / "aide.db.gz").exists())
                self.assertFalse((run.tmp / "aide.db.new.gz").exists())


class PickNumbers(unittest.TestCase):
    def test_asks_again_until_the_numbers_are_on_the_list(self):
        answers = iter(["9", "two", "2, 1 2", "none"])
        with mock.patch.object(builtins, "input", lambda prompt: next(answers)), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(jp.pick_numbers("Which?", 3, "1"), [0, 1])
            self.assertEqual(jp.pick_numbers("Which?", 3, "1"), [])
        self.assertEqual(output.getvalue().count("Type numbers from the list"), 2)

    def test_empty_answer_takes_the_default(self):
        with mock.patch.object(builtins, "input", lambda prompt: ""):
            self.assertEqual(jp.pick_numbers("Which?", 3, "3"), [2])


class PutFetchersFirst(unittest.TestCase):
    AVAILABLE = {"TypeOptions": [{"Type": "Movie", "MetadataFetchers": [
        {"Name": "TheMovieDb", "DefaultEnabled": True}, {"Name": "AniList", "DefaultEnabled": False}],
        "ImageFetchers": []}]}

    def test_moves_an_enabled_fetcher_to_the_front(self):
        options = {"TypeOptions": [{"Type": "Movie", "MetadataFetchers": ["TheMovieDb", "AniList"],
                                    "MetadataFetcherOrder": ["TheMovieDb", "AniList"]}]}
        self.assertTrue(jp.put_fetchers_first(options, self.AVAILABLE, ["AniList"]))
        self.assertEqual(options["TypeOptions"][0]["MetadataFetchers"], ["AniList", "TheMovieDb"])
        self.assertFalse(jp.put_fetchers_first(options, self.AVAILABLE, ["AniList"]))

    def test_skips_fetchers_this_type_lacks(self):
        options = {"TypeOptions": []}
        self.assertFalse(jp.put_fetchers_first(options, self.AVAILABLE, ["TheTVDB"]))
        self.assertEqual(options["TypeOptions"], [])


if __name__ == "__main__":
    unittest.main()
