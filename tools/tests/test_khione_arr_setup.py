"""Tests for payload/editions/server/arr/khione-arr-setup (Set Up Downloads).

    python3 -I tools/tests/test_khione_arr_setup.py -v

Runs the command against fake apps on 127.0.0.1: Jellyfin, Gluetun's control server,
qBittorrent, Sonarr, Radarr, Lidarr, Prowlarr, Bazarr, Seerr and the YouTube downloader (with
AcoustID, which checks its songs), with docker, systemctl,
aide and ip replaced by stubs and the questions answered by the test. The fakes follow the
shapes of the apps' APIs: the *arr apps' provider schemas with masked secrets, qBittorrent's
form posts and PBKDF2 login, Bazarr's settings-<section>-<key> form, Seerr's first sign-in.
"""
import base64
import builtins
import contextlib
import copy
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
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
SCRIPT = REPO / "payload/editions/server/arr/khione-arr-setup"
sys.path.insert(0, str(REPO / "payload/editions/server/lib"))
import khione_setup as ks


def load_script():
    loader = importlib.machinery.SourceFileLoader("khione_arr_setup", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


arr = load_script()

WG_KEY = base64.b64encode(bytes(range(32))).decode()
JF_PASSWORD = "jf-secret-1"
DL_PASSWORD = "dl-secret-22"
VPN_IP, HOME_IP = "185.65.1.2", "81.2.3.4"
KEYS = {"sonarr": "s" * 32, "radarr": "r" * 32, "lidarr": "l" * 32, "prowlarr": "p" * 32}
GLUETUN_KEY = "g" * 32
BAZARR_KEY = "b" * 32
SEERR_KEY = "seerr-key-1"
MASK = "********"
ACOUSTID_KEY = "acoustid01"


class Fake:
    """Base for the fake apps: a request log, and the writes worth counting."""

    def __init__(self):
        self.lock = threading.Lock()
        self.log = []

    def writes(self, start=0, ignore=()):
        return [(m, p) for m, p, _ in self.log[start:] if m in ("POST", "PUT", "DELETE") and p not in ignore]


def serve(fake, test):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self, method):
            parts = urllib.parse.urlsplit(self.path)
            query = dict(urllib.parse.parse_qsl(parts.query))
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.headers.get("Content-Type", "").startswith("application/json"):
                body = json.loads(raw) if raw else None
            else:
                body = urllib.parse.parse_qs(raw.decode()) if raw else {}
            with fake.lock:
                fake.log.append((method, parts.path, body))
                status, payload, headers = fake.handle(method, parts.path, query, self.headers, body)
            data = b""
            if isinstance(payload, (dict, list)):
                data = json.dumps(payload).encode()
            elif isinstance(payload, str):
                data = payload.encode()
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.answer("GET")

        def do_POST(self):
            self.answer("POST")

        def do_PUT(self):
            self.answer("PUT")

        def do_DELETE(self):
            self.answer("DELETE")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    test.addClassCleanup(server.server_close)
    test.addClassCleanup(server.shutdown)
    return f"http://127.0.0.1:{server.server_address[1]}"


class FakeJellyfin(Fake):
    def __init__(self, media, music=True):
        super().__init__()
        self.tokens = set()
        self.keys = []
        self.libraries = [
            {"Name": "Shows", "CollectionType": "tvshows", "Locations": [str(media / "Shows")]},
            {"Name": "Films", "CollectionType": "movies", "Locations": [str(media / "Films A"), str(media / "Films B")]},
            {"Name": "Home videos", "CollectionType": "homevideos", "Locations": [str(media / "Home")]},
        ]
        if music:
            self.libraries.append({"Name": "Music", "CollectionType": "music", "Locations": [str(media / "Music")]})

    def handle(self, method, path, query, headers, body):
        if path == "/System/Info/Public":
            return 200, {"Version": "12.4.0", "StartupWizardCompleted": True}, None
        if path == "/Users/AuthenticateByName":
            if (body["Username"], body["Pw"]) != ("admin", JF_PASSWORD):
                return 401, "Invalid username or password entered.", None
            self.tokens.add("jf-token")
            return 200, {"AccessToken": "jf-token", "User": {"Id": "a1", "Name": "admin",
                                                              "Policy": {"IsAdministrator": True}}}, None
        if 'Token="jf-token"' not in headers.get("Authorization", ""):
            return 401, None, None
        if path == "/Sessions/Logout":
            self.tokens.discard("jf-token")
            return 204, None, None
        if path == "/Library/VirtualFolders":
            return 200, self.libraries, None
        if path == "/Auth/Keys" and method == "GET":
            return 200, {"Items": self.keys}, None
        if path == "/Auth/Keys" and method == "POST":
            self.keys.append({"AccessToken": f"jf-api-key-{len(self.keys) + 1}", "AppName": query["app"]})
            return 204, None, None
        return 404, None, None


class FakeGluetun(Fake):
    def __init__(self):
        super().__init__()
        self.status, self.port, self.ip = "running", 51413, VPN_IP

    def handle(self, method, path, query, headers, body):
        if path == "/__trace":
            return 200, f"fl=1\nh=1.1.1.1\nip={HOME_IP}\nts=1\n", None
        if headers.get("X-API-Key") != GLUETUN_KEY:
            return 401, None, None
        if path == "/v1/vpn/status":
            return 200, {"status": self.status}, None
        if path == "/v1/portforward":
            return 200, {"port": self.port if self.status == "running" else 0}, None
        if path == "/v1/publicip/ip":
            return 200, {"public_ip": self.ip, "country": "Netherlands", "city": "Amsterdam"}, None
        return 404, None, None


def pbkdf2_matches(stored, password):
    salt, key = re.fullmatch(r'"@ByteArray\(([^:]+):([^)]+)\)"', stored).groups()
    return hashlib.pbkdf2_hmac("sha512", password.encode(), base64.b64decode(salt), 100000, 64) == base64.b64decode(key)


class FakeQbittorrent(Fake):
    def __init__(self, conf):
        super().__init__()
        self.conf = conf
        self.user, self.temp_password, self.hash = "admin", "temporary1", None
        # As qBittorrent 5.3.1 answers (checked live): a good login is 204 with no body and a
        # QBT_SID_<port> cookie, a wrong one 401. 4.x answered 200 "Ok." and 200 "Fails.".
        self.good_login = (204, None)
        self.wrong_login = (401, "Unauthorized", None)
        self.sids = set()
        self.categories = {}
        self.prefs = {"save_path": "/config/Downloads", "temp_path_enabled": False, "auto_tmm_enabled": False,
                      "torrent_changed_tmm_enabled": True, "category_changed_tmm_enabled": False,
                      "max_ratio_enabled": False, "max_ratio": -1, "max_ratio_act": 0,
                      "max_seeding_time_enabled": False, "bypass_local_auth": True, "upnp": True,
                      "random_port": False, "listen_port": 6881, "current_network_interface": "",
                      # 5.3.2's defaults (sessionimpl.cpp).
                      "temp_path": "/config/Downloads/temp", "queueing_enabled": False, "dont_count_slow_torrents": False,
                      "max_active_downloads": 3, "max_active_torrents": 5, "max_active_uploads": 3,
                      "max_connec": 500, "max_uploads": 20, "max_uploads_per_torrent": 4}

    def reload(self):
        """What qBittorrent reads from its settings file when it starts. 5.3 keeps the WebUI
        settings in a [WebUI] section and ignores the older [Preferences] WebUI\\ keys."""
        sections, current = {}, None
        for line in self.conf.read_text().splitlines():
            if line.startswith("[") and line.endswith("]"):
                current = sections.setdefault(line[1:-1], {})
            elif current is not None and "=" in line:
                key, value = line.split("=", 1)
                current[key] = value
        if "WebUI" in sections:
            webui = sections["WebUI"]
        else:
            webui = {k[6:]: v for k, v in sections.get("Preferences", {}).items() if k.startswith("WebUI\\")}
        self.user = webui.get("Username", "admin")
        self.hash = webui.get("Password_PBKDF2")
        self.prefs["bypass_local_auth"] = webui.get("LocalHostAuth") == "false"
        self.sids.clear()

    def handle(self, method, path, query, headers, body):
        if path == "/__reload":
            self.reload()
            return 204, None, None
        form = {k: v[0] for k, v in (body or {}).items()} if isinstance(body, dict) else {}
        if path == "/api/v2/auth/login":
            ok = form.get("username") == self.user and (
                pbkdf2_matches(self.hash, form.get("password", "")) if self.hash else form.get("password") == self.temp_password)
            if not ok:
                return self.wrong_login
            self.sids.add("sid1")
            return (*self.good_login, {"Set-Cookie": "QBT_SID_8090=sid1; HttpOnly; SameSite=Lax; path=/"})
        if "QBT_SID_8090=sid1" not in (headers.get("Cookie") or "") or "sid1" not in self.sids:
            return 403, "Forbidden", None
        if path == "/api/v2/app/version":
            return 200, "v5.1.4", None
        if path == "/api/v2/app/preferences":
            return 200, self.prefs, None
        if path == "/api/v2/app/setPreferences":
            self.prefs.update(json.loads(form["json"]))
            return 200, None, None
        if path == "/api/v2/torrents/categories":
            return 200, self.categories, None
        if path == "/api/v2/torrents/createCategory":
            if form["category"] in self.categories:
                return 409, "Category already exists", None
            self.categories[form["category"]] = {"name": form["category"], "savePath": form["savePath"]}
            return 200, None, None
        if path == "/api/v2/torrents/editCategory":
            self.categories[form["category"]]["savePath"] = form["savePath"]
            return 200, None, None
        return 404, None, None


def field(name, value="", privacy="normal"):
    return {"name": name, "value": value, "privacy": privacy}


def provider(implementation, fields, **top):
    return {"implementation": implementation, "configContract": f"{implementation}Settings", "fields": fields,
            "tags": [], **top}


QBT_FIELDS = [field("host", "localhost"), field("port", 8080), field("useSsl", False), field("urlBase"),
              field("apiKey", "", "apiKey"), field("username", "", "userName"), field("password", "", "password")]
EVENTS = {
    "sonarr": ["Grab", "Download", "ImportComplete", "Upgrade", "Rename", "SeriesDelete", "EpisodeFileDelete", "HealthIssue"],
    "radarr": ["Grab", "Download", "Upgrade", "Rename", "MovieDelete", "MovieFileDelete", "HealthIssue"],
    "lidarr": ["Grab", "ReleaseImport", "Upgrade", "Rename", "ArtistDelete", "AlbumDelete", "HealthIssue"],
}


def media_browser(app):
    flags = {}
    for event in EVENTS[app]:
        flags[f"on{event}"] = False
        flags[f"supportsOn{event}"] = event != "Grab"
    return provider("MediaBrowser", [field("host"), field("port", 8096), field("useSsl", False), field("urlBase"),
                                     field("apiKey", "", "apiKey"), field("notify", True), field("updateLibrary", True)],
                    **flags)


def lidarr_profiles():
    unknown = {"quality": {"id": 0, "name": "Unknown"}, "items": [], "allowed": True}
    high = {"id": 1004, "name": "High Quality Lossy", "allowed": True,
            "items": [{"quality": {"id": i, "name": n}, "items": [], "allowed": True}
                      for i, n in ((31, "MP3-VBR-V0"), (12, "AAC-VBR"), (4, "MP3-320"))]}
    lossless = {"id": 1005, "name": "Lossless", "items": [{"quality": {"id": 6, "name": "FLAC"}, "items": [], "allowed": True},
                                                          {"quality": {"id": 7, "name": "ALAC"}, "items": [], "allowed": True}],
                "allowed": True}
    return [{"id": 1, "name": "Any", "upgradeAllowed": False, "cutoff": 0, "items": [unknown, high, lossless]},
            {"id": 2, "name": "Lossless", "upgradeAllowed": False, "cutoff": 1005, "items": [lossless]},
            {"id": 3, "name": "Standard", "upgradeAllowed": False, "cutoff": 0, "items": [unknown]}]


class FakeArr(Fake):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.prefix = "/api/v1" if app in ("lidarr", "prowlarr") else "/api/v3"
        self.host = {"id": 1, "authenticationMethod": "external", "authenticationRequired": "enabled",
                     "username": "", "password": "", "passwordConfirmation": "", "port": 8989}
        self.naming = {"id": 1, "replaceIllegalCharacters": True,
                       "colonReplacementFormat": "delete" if app == "radarr" else 0,
                       {"sonarr": "renameEpisodes", "radarr": "renameMovies", "lidarr": "renameTracks"}.get(app, "x"): False}
        self.roots = []
        self.profiles = lidarr_profiles() if app == "lidarr" else [{"id": 1, "name": "Any"}, {"id": 4, "name": "HD-1080p"}]
        self.providers = {"downloadclient": [], "notification": [], "applications": [], "indexerProxy": [], "indexer": []}
        self.tags = []
        category = {"sonarr": "tvCategory", "radarr": "movieCategory", "lidarr": "musicCategory"}.get(app)
        self.schema = {"downloadclient": [], "notification": [], "applications": [], "indexerProxy": [], "indexer": []}
        if app == "prowlarr":
            for name in ("Sonarr", "Radarr", "Lidarr", "Readarr"):
                self.schema["applications"].append(provider(name, [field("prowlarrUrl"), field("baseUrl"),
                                                                   field("apiKey", "", "apiKey"), field("syncCategories", [])],
                                                            syncLevel="addOnly"))
            self.schema["indexerProxy"] = [provider("FlareSolverr", [field("host", "http://localhost:8191/"),
                                                                     field("requestTimeout", 60)]),
                                           provider("Http", [field("host"), field("port", 8080)])]
            self.schema["downloadclient"] = [
                provider("QBittorrent", [field("host", "localhost"), field("port", 8080), field("username"),
                                         field("password", "", "password"), field("category", "prowlarr")],
                         enable=True, protocol="torrent", priority=1, categories=[], supportsCategories=True)]
        else:
            self.schema["downloadclient"] = [
                provider("QBittorrent", QBT_FIELDS + [field(category, f"{app}-default")], enable=True,
                         protocol="torrent", priority=1, removeCompletedDownloads=True, removeFailedDownloads=True),
                provider("Transmission", [field("host")], enable=True, protocol="torrent")]
            self.schema["notification"] = [media_browser(app), provider("Discord", [field("webHookUrl")])]
        if app == "lidarr":
            # Read from Lidarr 3's own schema.
            self.schema["downloadclient"].append(
                provider("Sabnzbd", [field("host", "localhost"), field("port", 8080), field("useSsl", False), field("urlBase"),
                                     field("apiKey", "", "apiKey"), field("username", "", "userName"),
                                     field("password", "", "password"), field("musicCategory", "music")],
                         enable=True, protocol="usenet", priority=1, removeCompletedDownloads=True, removeFailedDownloads=True))
            self.schema["indexer"] = [
                provider("Newznab", [field("baseUrl"), field("apiPath", "/api"), field("apiKey", "", "apiKey"),
                                     field("categories", [3000]), field("additionalParameters")],
                         enableRss=True, enableAutomaticSearch=True, enableInteractiveSearch=True, protocol="usenet",
                         priority=25, downloadClientId=0, presets=[{"name": "A shop"}])]

    def masked(self, item):
        item = copy.deepcopy(item)
        for f in item.get("fields", []):
            if f["privacy"] in ("password", "apiKey") and f["value"]:
                f["value"] = MASK
        return item

    def store(self, kind, item, old=None):
        templates = {s["implementation"]: s for s in self.schema[kind]}
        if item["implementation"] not in templates:
            return 400, [{"errorMessage": "unknown implementation"}], None
        names = {f["name"] for f in templates[item["implementation"]]["fields"]}
        if any(f["name"] not in names for f in item["fields"]):
            return 400, [{"errorMessage": "unknown field"}], None
        if old is not None:
            previous = {f["name"]: f["value"] for f in old["fields"]}
            for f in item["fields"]:
                if f["value"] == MASK:
                    f["value"] = previous[f["name"]]
        return None

    def handle(self, method, path, query, headers, body):
        key = KEYS[self.app]
        if headers.get("X-Api-Key") != key:
            return 401, None, None
        if not path.startswith(self.prefix):
            return 404, None, None
        path = path[len(self.prefix):]
        if path == "/system/status":
            return 200, {"version": "4.0.0", "appName": self.app}, None
        if path == "/config/host":
            return 200, dict(self.host, password="", passwordConfirmation=""), None
        if path == "/config/host/1" and method == "PUT":
            self.host = body
            return 202, body, None
        if path == "/config/naming":
            return 200, self.naming, None
        if path == "/config/naming/1" and method == "PUT":
            self.naming = body
            return 202, body, None
        if path == "/rootfolder" and method == "GET":
            return 200, self.roots, None
        if path == "/rootfolder" and method == "POST":
            self.roots.append(dict(body, id=len(self.roots) + 1))
            return 201, self.roots[-1], None
        if path.startswith("/rootfolder/") and method == "PUT":
            index = next(i for i, r in enumerate(self.roots) if r["id"] == int(path.rsplit("/", 1)[1]))
            self.roots[index] = body
            return 202, body, None
        if path == "/qualityprofile" and method == "GET":
            return 200, self.profiles, None
        if path == "/qualityprofile" and method == "POST":
            self.profiles.append(dict(body, id=max(p["id"] for p in self.profiles) + 1))
            return 201, self.profiles[-1], None
        if path.startswith("/qualityprofile/") and method == "PUT":
            index = next(i for i, p in enumerate(self.profiles) if p["id"] == int(path.rsplit("/", 1)[1]))
            self.profiles[index] = body
            return 202, body, None
        if path == "/metadataprofile":
            return 200, [{"id": 1, "name": "Standard"}, {"id": 2, "name": "None"}], None
        if path == "/tag" and method == "GET":
            return 200, self.tags, None
        if path == "/tag" and method == "POST":
            self.tags.append({"id": len(self.tags) + 1, "label": body["label"]})
            return 201, self.tags[-1], None
        kind, _, rest = path.strip("/").partition("/")
        if kind in self.providers:
            items = self.providers[kind]
            if rest == "schema":
                return 200, self.schema[kind], None
            if method == "GET" and not rest:
                return 200, [self.masked(i) for i in items], None
            if method == "POST" and not rest:
                error = self.store(kind, body)
                if error:
                    return error
                items.append(dict(body, id=len(items) + 1))
                return 201, self.masked(items[-1]), None
            if method == "PUT" and rest.isdigit():
                index = next(i for i, p in enumerate(items) if p["id"] == int(rest))
                error = self.store(kind, body, items[index])
                if error:
                    return error
                items[index] = body
                return 202, self.masked(body), None
            if method == "DELETE" and rest.isdigit():
                items[:] = [p for p in items if p["id"] != int(rest)]
                return 200, {}, None
        return 404, None, None

    def provider(self, kind, name):
        return next((p for p in self.providers[kind] if p["name"] == name), None)


def values(item):
    return {f["name"]: f["value"] for f in item["fields"]}


class FakeBazarr(Fake):
    def __init__(self):
        super().__init__()
        self.settings = {
            "general": {"use_sonarr": False, "use_radarr": False, "serie_default_enabled": False,
                        "serie_default_profile": "", "movie_default_enabled": False, "movie_default_profile": "",
                        "enabled_providers": []},
            "sonarr": {"ip": "127.0.0.1", "port": 8989, "base_url": "/", "ssl": False, "apikey": ""},
            "radarr": {"ip": "127.0.0.1", "port": 7878, "base_url": "/", "ssl": False, "apikey": ""},
            "auth": {"type": None, "username": "", "password": ""},
            "opensubtitlescom": {"username": "", "password": ""},
        }
        self.profiles = []
        self.languages = set()

    def handle(self, method, path, query, headers, body):
        if headers.get("X-API-KEY") != BAZARR_KEY:
            return 401, None, None
        if path == "/api/system/settings" and method == "GET":
            return 200, self.settings, None
        if path == "/api/system/languages/profiles":
            return 200, self.profiles, None
        if path == "/api/system/settings" and method == "POST":
            for key, value in body.items():
                if key == "languages-enabled":
                    self.languages.update(value)
                    continue
                if key == "languages-profiles":
                    self.profiles = json.loads(value[0])
                    continue
                _, section, name = key.split("-", 2)
                if name != "enabled_providers":
                    value = value[0]
                    value = {"true": True, "false": False}.get(value, value)
                    if isinstance(value, str) and value.isdigit() and name not in ("password", "apikey"):
                        value = int(value)
                    if name == "password" and section == "auth":
                        value = "hashed:" + hashlib.sha256(value.encode()).hexdigest()
                self.settings.setdefault(section, {})[name] = value
            return 204, None, None
        return 404, None, None


class FakeSeerr(Fake):
    def __init__(self):
        super().__init__()
        self.initialized, self.users = False, []
        self.jellyfin = {"ip": "", "port": 8096, "libraries": []}
        self.dvr = {"sonarr": [], "radarr": []}

    def handle(self, method, path, query, headers, body):
        if path == "/api/v1/settings/public":
            return 200, {"initialized": self.initialized, "mediaServerType": 4}, None
        if path == "/api/v1/auth/jellyfin":
            if self.jellyfin["ip"] and body.get("hostname"):
                return 500, {"error": "Jellyfin hostname already configured"}, None
            if (body["username"], body["password"]) != ("admin", JF_PASSWORD) or body.get("serverType") != 2:
                return 401, {"error": "Unauthorized"}, None
            self.jellyfin.update(ip=body["hostname"], port=body["port"])
            self.users.append({"id": 1, "jellyfinUsername": "admin"})
            return 200, self.users[0], None
        if headers.get("X-Api-Key") != SEERR_KEY or not self.users:
            return 403, {"error": "You do not have permission"}, None
        if path == "/api/v1/settings/jellyfin":
            return 200, self.jellyfin, None
        if path == "/api/v1/settings/jellyfin/library" and method == "GET":
            return 200, self.jellyfin["libraries"], None
        if path == "/api/v1/settings/jellyfin/library/sync":
            known = {lib["id"]: lib for lib in self.jellyfin["libraries"]}
            self.jellyfin["libraries"] = [known.get(i, {"id": i, "name": n, "type": t, "enabled": False})
                                          for i, n, t in (("l1", "Shows", "show"), ("l2", "Films", "movie"))]
            return 200, self.jellyfin["libraries"], None
        if path.startswith("/api/v1/settings/jellyfin/library/") and method == "PUT":
            lib = next(lib for lib in self.jellyfin["libraries"] if lib["id"] == path.rsplit("/", 1)[1])
            lib["enabled"] = body["enabled"]
            return 200, lib, None
        if path == "/api/v1/settings/initialize":
            self.initialized = True
            return 200, {"initialized": True}, None
        match = re.fullmatch(r"/api/v1/settings/(sonarr|radarr)(?:/(\d+))?", path)
        if match:
            items = self.dvr[match.group(1)]
            if method == "GET":
                return 200, items, None
            if method == "POST":
                items.append(dict(body, id=len(items)))
                return 201, items[-1], None
            if method == "PUT":
                index = next(i for i, s in enumerate(items) if s["id"] == int(match.group(2)))
                items[index] = dict(body, id=int(match.group(2)))
                return 200, items[index], None
        return 404, None, None


class FakeYoutube(Fake):
    """The YouTube downloader's health check, and AcoustID, which looks at the key first."""

    def __init__(self):
        super().__init__()
        self.acoustid_up = True

    def handle(self, method, path, query, headers, body):
        if path == "/api/health":
            return 200, {"status": "ok"}, None
        if path == "/v2/lookup" and method == "POST":
            if not self.acoustid_up:
                return 503, "Service Unavailable", None
            error = {"code": 3, "message": "invalid fingerprint"} if body["client"] == [ACOUSTID_KEY] else \
                {"code": 4, "message": "invalid API key"}
            return 400, {"error": error, "status": "error"}, None
        return 404, None, None


DOCKER = r'''#!/usr/bin/python3 -I
import os, sys, urllib.request
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write("docker " + " ".join(args) + "\n")
if "start" in args and "qbittorrent" in args:
    urllib.request.urlopen(urllib.request.Request(os.environ["FAKE_QBT"] + "/__reload", method="POST"))
if "logs" in args:
    print("gluetun-1  | ERROR VPN settings: no server found")
'''
SYSTEMCTL = r'''#!/bin/sh
echo "systemctl $*" >> "$STUB_LOG"
case "$1" in
  is-active) [ -e "$ACTIVE" ]; exit $? ;;
  start|restart) touch "$ACTIVE" ;;
  disable) rm -f "$ACTIVE" ;;
esac
exit 0
'''
STUBS = {
    "docker": DOCKER,
    "systemctl": SYSTEMCTL,
    # The media folder is on one drive and everything else on another.
    "findmnt": """#!/bin/sh
for path; do :; done
case "$path" in "$MEDIA"*) echo "$MEDIA_SOURCE" ;; *) echo /dev/system1 ;; esac
""",
    "lsblk": """#!/bin/sh
for device; do :; done
case "$device" in /dev/system1) echo "$SYSTEM_SPINS" ;; *) echo "$MEDIA_SPINS" ;; esac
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

ENV = """# Managed by Khione
TZ=Europe/London
PUID={uid}
PGID={gid}
MEDIA_DIR=
WIREGUARD_PRIVATE_KEY=
SERVER_COUNTRIES=
SONARR_API_KEY={sonarr}
RADARR_API_KEY={radarr}
LIDARR_API_KEY={lidarr}
PROWLARR_API_KEY={prowlarr}
"""


class Stack:
    """Everything one test class's runs share: the fakes and the files on 'disk'."""

    def __init__(self, test, music=True):
        tmp = tempfile.TemporaryDirectory()
        test.addClassCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.media = self.tmp / "media"
        for name in ("Shows", "Films A", "Films B", "Home", "Music"):
            (self.media / name).mkdir(parents=True)
        self.etc = self.tmp / "etc-arr"
        self.etc.mkdir()
        (self.etc / ".env").write_text(ENV.format(uid=os.getuid(), gid=os.getgid(), **KEYS))
        (self.etc / ".env").chmod(0o600)
        (self.etc / "gluetun-auth.toml").write_text(f'[[roles]]\nname = "khione"\nauth = "apikey"\napikey = "{GLUETUN_KEY}"\n')
        (self.etc / "docker-compose.yml").write_text("services: {}\n")
        self.data = self.tmp / "var-lib-arr"
        conf = self.data / "qbittorrent/qBittorrent/qBittorrent.conf"
        conf.parent.mkdir(parents=True)
        # What qBittorrent 5.3 leaves after its first start on configure_arr's file: it moved the
        # [Preferences] WebUI\\ keys to [WebUI].
        conf.write_text("[BitTorrent]\nSession\\Port=6881\n\n[Meta]\nMigrationVersion=8\n\n"
                        "[Preferences]\nGeneral\\Locale=\n\n[WebUI]\nLocalHostAuth=false\nPort=8090\n")
        (self.data / "bazarr/config").mkdir(parents=True)
        (self.data / "bazarr/config/config.yaml").write_text(
            f"analytics:\n  enabled: false\nauth:\n  apikey: {BAZARR_KEY}\n  type: null\ngeneral:\n  ip: '*'\n")
        (self.data / "seerr").mkdir(parents=True)
        (self.data / "seerr/settings.json").write_text(json.dumps({"main": {"apiKey": SEERR_KEY}}))
        self.dropin = self.tmp / "systemd/arr.service.d/khione-media.conf"
        self.active = self.tmp / "arr-active"
        self.drives = {"MEDIA_SOURCE": "/dev/media1", "MEDIA_SPINS": "1", "SYSTEM_SPINS": "0"}
        self.free = 700 * 10**9

        self.jellyfin = FakeJellyfin(self.media, music)
        self.gluetun = FakeGluetun()
        self.qbt = FakeQbittorrent(conf)
        self.arrs = {app: FakeArr(app) for app in ("sonarr", "radarr", "lidarr", "prowlarr")}
        self.bazarr = FakeBazarr()
        self.seerr = FakeSeerr()
        self.youtube = FakeYoutube()
        self.urls = {"jellyfin": serve(self.jellyfin, test), "gluetun": serve(self.gluetun, test),
                     "qbittorrent": serve(self.qbt, test), "bazarr": serve(self.bazarr, test),
                     "seerr": serve(self.seerr, test), "youtube": serve(self.youtube, test)}
        for app, fake in self.arrs.items():
            self.urls[app] = serve(fake, test)

    def fakes(self):
        return [self.jellyfin, self.gluetun, self.qbt, *self.arrs.values(), self.bazarr, self.seerr]

    def report(self):
        """AIDE's report of what a run changed: only ours."""
        return ("Added entries:\n---\n\n"
                f"f++++++++++++++++: {self.dropin}\n"
                "f++++++++++++++++: /etc/systemd/system/multi-user.target.wants/arr.service\n\n"
                "Changed entries:\n---\n\n"
                f"f = ... mc..     : {self.etc}/.env\n\n"
                "Detailed information about changes:\n")


SIGN_IN = [("Jellyfin admin username", "admin")]
FIRST = {"inputs": SIGN_IN + [("Username", "dob"), ("What music quality", "2"), ("What should Lidarr look for", ""), ("OpenSubtitles.com username", "")],
         "secrets": [("Password again", [DL_PASSWORD]), ("Password", [JF_PASSWORD, DL_PASSWORD]),
                     ("WireGuard PrivateKey", [WG_KEY])]}


class Run:
    def __init__(self, test, stack, inputs=(), secrets=(), aide_rc=4, report=None):
        self.stack = stack
        tmp = Path(tempfile.mkdtemp(dir=stack.tmp))
        self.tmp = tmp
        (tmp / "bin").mkdir()
        for name, text in STUBS.items():
            (tmp / "bin" / name).write_text(text)
            (tmp / "bin" / name).chmod(0o755)
        (tmp / "report").write_text(stack.report() if report is None else report)
        (tmp / "stub.log").write_text("")
        self.env = {"PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", "STUB_LOG": str(tmp / "stub.log"),
                    "FAKE_QBT": stack.urls["qbittorrent"], "ACTIVE": str(stack.active),
                    "AIDE_REPORT": str(tmp / "report"), "AIDE_NEW_DB": str(tmp / "aide.db.new.gz"),
                    "AIDE_RC": str(aide_rc), "SUDO_USER": "dob", "MEDIA": str(stack.media),
                    **stack.drives}
        self.inputs = [(k, list(v) if isinstance(v, list) else v) for k, v in inputs]
        self.secrets = [(k, list(v) if isinstance(v, list) else v) for k, v in secrets]
        self.prompts = []

    @staticmethod
    def pick(entries, prompt, default):
        for key, value in entries:
            if key in prompt:
                if isinstance(value, list):
                    if value:
                        return value.pop(0)
                    continue
                return value
        return default

    def input(self, prompt):
        self.prompts.append(prompt)
        return self.pick(self.inputs, prompt, "")

    def getpass(self, prompt):
        self.prompts.append(prompt)
        answer = self.pick(self.secrets, prompt, None)
        if answer is None:
            raise AssertionError(f"unexpected secret prompt: {prompt}")
        return answer

    def __call__(self, function=None):
        s = self.stack
        media = str(s.media)
        urls = {k: v for k, v in s.urls.items() if k != "jellyfin"}
        patches = [
            mock.patch.dict(os.environ, self.env),
            mock.patch.object(arr, "JELLYFIN", s.urls["jellyfin"]),
            mock.patch.object(arr, "URLS", urls),
            mock.patch.object(arr, "HOME_IP_URL", s.urls["gluetun"] + "/__trace"),
            mock.patch.object(arr, "ACOUSTID_URL", s.urls["youtube"] + "/v2/lookup"),
            mock.patch.object(arr, "ARR_DIR", str(s.etc)),
            mock.patch.object(arr, "DATA_DIR", str(s.data)),
            mock.patch.object(arr, "DROPIN", str(s.dropin)),
            mock.patch.object(arr, "POLL_SECONDS", 0.01),
            mock.patch.object(arr, "PULL_PAUSE", 0),
            mock.patch.object(arr, "VPN_WAIT", 1),
            mock.patch.object(arr, "APP_WAIT", 5),
            mock.patch.object(arr, "mount_point", lambda p: media if p.startswith(media) else "/"),
            mock.patch.object(ks, "AIDE_DB", str(self.tmp / "aide.db.gz")),
            mock.patch.object(ks, "AIDE_NEW_DB", str(self.tmp / "aide.db.new.gz")),
            mock.patch.object(ks, "AIDE_REPORT_DIR", str(self.tmp)),
            mock.patch("os.geteuid", return_value=0),
            mock.patch.object(arr.shutil, "disk_usage", lambda p: mock.Mock(free=s.free)),
            mock.patch.object(builtins, "input", self.input),
            mock.patch.object(ks.getpass, "getpass", self.getpass),
            mock.patch.object(sys, "argv", ["khione-arr-setup"]),
        ]
        self.starts = [len(f.log) for f in s.fakes()]
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stdout(output))
            self.rc = (function or (lambda: ks.main(arr.ABOUT, arr.set_up)))()
        self.output = output.getvalue()
        self.stub_calls = (self.tmp / "stub.log").read_text().splitlines()
        return self

    def writes(self):
        """State-changing calls this run made, sign-ins aside."""
        ignore = ("/Users/AuthenticateByName", "/Sessions/Logout", "/api/v2/auth/login")
        return [w for f, start in zip(self.stack.fakes(), self.starts) for w in f.writes(start, ignore)]


def read_env(stack):
    return dict(line.split("=", 1) for line in (stack.etc / ".env").read_text().splitlines()
                if "=" in line and not line.startswith("#"))


class FirstRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Stack(cls)
        cls.done = Run(cls, cls.s, FIRST["inputs"], FIRST["secrets"])()

    def test_finishes(self):
        self.assertEqual(self.done.rc, 0, self.done.output)
        self.assertIn("Done.", self.done.output)

    def test_never_prints_a_secret(self):
        for secret in (JF_PASSWORD, DL_PASSWORD, WG_KEY, *KEYS.values(), GLUETUN_KEY):
            self.assertNotIn(secret, self.done.output)

    def test_env_has_the_answers_and_stays_private(self):
        env = read_env(self.s)
        self.assertEqual(env["WIREGUARD_PRIVATE_KEY"], WG_KEY)
        self.assertEqual(env["SERVER_COUNTRIES"], "Netherlands")
        self.assertEqual(env["MEDIA_DIR"], str(self.s.media))
        self.assertEqual(env["SONARR_API_KEY"], KEYS["sonarr"])
        self.assertEqual((self.s.etc / ".env").stat().st_mode & 0o777, 0o600)

    def test_waits_for_the_media_drive_and_makes_the_download_folders(self):
        self.assertIn(f'RequiresMountsFor="{self.s.media}"\n', self.s.dropin.read_text())  # its name may have a space
        for kind in ("shows", "films", "music"):
            self.assertTrue((self.s.media / "downloads" / kind).is_dir())

    def test_starts_the_stack(self):
        calls = self.done.stub_calls
        self.assertIn("systemctl enable arr.service", calls)
        self.assertIn("systemctl start arr.service", calls)
        self.assertLess(calls.index("docker compose -f %s/docker-compose.yml pull --quiet" % self.s.etc),
                        calls.index("systemctl start arr.service"))
        self.assertIn("Connected through Amsterdam, Netherlands; port 51413 forwarded", self.done.output)

    def test_qbittorrent_login_settings_and_categories(self):
        qbt = self.s.qbt
        self.assertEqual(qbt.user, "dob")
        self.assertTrue(pbkdf2_matches(qbt.hash, DL_PASSWORD))
        conf = qbt.conf.read_text()
        self.assertIn("[BitTorrent]\nSession\\Port=6881", conf)
        self.assertIn("[WebUI]\nLocalHostAuth=false\nPort=8090\nUsername=dob\nPassword_PBKDF2=", conf)
        self.assertNotIn("WebUI\\", conf)
        downloads = self.s.media / "downloads"
        self.assertEqual({k: v["savePath"] for k, v in qbt.categories.items()},
                         {k: str(downloads / k) for k in ("shows", "films", "music")})
        for key, value in {"save_path": str(downloads), "max_ratio_enabled": True, "max_ratio": 0, "max_ratio_act": 0,
                           "auto_tmm_enabled": True, "bypass_local_auth": True, "listen_port": 51413,
                           "current_network_interface": "tun0", "upnp": False}.items():
            self.assertEqual(qbt.prefs[key], value, key)

    def test_unfinished_downloads_stay_on_the_ssd(self):
        prefs = self.s.qbt.prefs
        self.assertEqual((prefs["temp_path_enabled"], prefs["temp_path"]), (True, "/config/incomplete"))
        folder = self.s.data / "qbittorrent/incomplete"
        self.assertTrue((folder / ".nobackup").is_file())
        self.assertIn("Unfinished downloads stay on this machine's SSD", self.done.output)
        self.assertIn(f"{arr.DATA_DIR}/qbittorrent:/config\n", (REPO / "payload/editions/server/arr/docker-compose.yml").read_text())

    def test_a_long_list_of_downloads_runs_quickly(self):
        prefs = self.s.qbt.prefs
        self.assertEqual({k: prefs[k] for k in ("queueing_enabled", "dont_count_slow_torrents", "max_active_downloads",
                                                "max_active_torrents", "max_connec", "max_uploads")},
                         {"queueing_enabled": True, "dont_count_slow_torrents": True, "max_active_downloads": 100,
                          "max_active_torrents": 500, "max_connec": 2000, "max_uploads": 200})

    def test_one_login_everywhere(self):
        for app, fake in self.s.arrs.items():
            host = fake.host
            self.assertEqual((host["authenticationMethod"], host["authenticationRequired"], host["username"],
                              host["password"]), ("forms", "enabled", "dob", DL_PASSWORD), app)
        auth = self.s.bazarr.settings["auth"]
        self.assertEqual((auth["type"], auth["username"]), ("form", "dob"))
        self.assertEqual(auth["password"], "hashed:" + hashlib.sha256(DL_PASSWORD.encode()).hexdigest())

    def test_sonarr_radarr_lidarr_wired(self):
        jf_key = self.s.jellyfin.keys[0]["AccessToken"]
        self.assertEqual(self.s.jellyfin.keys[0]["AppName"], "Khione Downloads")
        expected = {"sonarr": ("tvCategory", "shows", "Shows"), "radarr": ("movieCategory", "films", "Films A"),
                    "lidarr": ("musicCategory", "music", "Music")}
        for app, (category, kind, folder) in expected.items():
            fake = self.s.arrs[app]
            client = fake.provider("downloadclient", "qBittorrent")
            self.assertEqual(client["implementation"], "QBittorrent")
            self.assertTrue(client["enable"] and client["removeCompletedDownloads"])
            self.assertEqual({k: values(client)[k] for k in ("host", "port", "username", "password", category)},
                             {"host": "172.31.73.2", "port": 8090, "username": "dob", "password": DL_PASSWORD,
                              category: kind}, app)
            self.assertEqual(fake.roots[0]["path"], str(self.s.media / folder))
            jellyfin = fake.provider("notification", "Jellyfin")
            self.assertEqual({k: values(jellyfin)[k] for k in ("host", "port", "apiKey", "notify", "updateLibrary")},
                             {"host": "172.31.73.1", "port": 8096, "apiKey": jf_key, "notify": False,
                              "updateLibrary": True}, app)
            self.assertFalse(jellyfin["onGrab"])
            self.assertFalse(jellyfin["onHealthIssue"])
            self.assertTrue(jellyfin["onUpgrade"] and jellyfin["onRename"])
        self.assertTrue(self.s.arrs["sonarr"].provider("notification", "Jellyfin")["onDownload"])
        self.assertTrue(self.s.arrs["lidarr"].provider("notification", "Jellyfin")["onReleaseImport"])
        self.assertEqual(self.s.arrs["sonarr"].naming["colonReplacementFormat"], 4)
        self.assertTrue(self.s.arrs["sonarr"].naming["renameEpisodes"])
        self.assertEqual(self.s.arrs["radarr"].naming["colonReplacementFormat"], "smart")

    def test_lidarr_takes_any_quality_and_upgrades_to_lossless(self):
        lidarr = self.s.arrs["lidarr"]
        profile = next(p for p in lidarr.profiles if p["name"] == "Any, upgraded to lossless")
        self.assertTrue(profile["upgradeAllowed"])
        self.assertEqual(profile["cutoff"], 1005)
        root = lidarr.roots[0]
        self.assertEqual(root["defaultQualityProfileId"], profile["id"])
        self.assertEqual(root["defaultMetadataProfileId"], 1)

    def test_lidarr_watches_everything_an_artist_has_done(self):
        root = self.s.arrs["lidarr"].roots[0]
        self.assertEqual((root["defaultMonitorOption"], root["defaultNewItemMonitorOption"]), ("all", "all"))

    def test_prowlarr_has_flaresolverr_and_the_three_apps(self):
        prowlarr = self.s.arrs["prowlarr"]
        self.assertEqual(prowlarr.tags, [{"id": 1, "label": "flaresolverr"}])
        proxy = prowlarr.provider("indexerProxy", "FlareSolverr")
        self.assertEqual((values(proxy)["host"], proxy["tags"]), ("http://localhost:8191/", [1]))
        for app, address in (("Sonarr", "172.31.73.3:8989"), ("Radarr", "172.31.73.4:7878"), ("Lidarr", "172.31.73.5:8686")):
            item = prowlarr.provider("applications", app)
            self.assertEqual(item["syncLevel"], "fullSync")
            # Lidarr's searches go through khione-lidarr-search, on this machine.
            prowlarr_url = "http://172.31.73.1:9697" if app == "Lidarr" else "http://172.31.73.2:9696"
            self.assertEqual(values(item)["prowlarrUrl"], prowlarr_url)
            self.assertEqual(values(item)["baseUrl"], f"http://{address}")
            self.assertEqual(values(item)["apiKey"], KEYS[app.lower()])

    def test_lidarrs_search_helper_is_running(self):
        self.assertIn("systemctl enable --now khione-lidarr-search.service", self.done.stub_calls)

    def test_prowlarrs_own_searches_go_to_qbittorrent(self):
        client = self.s.arrs["prowlarr"].provider("downloadclient", "qBittorrent")
        self.assertEqual((values(client)["host"], values(client)["port"], client["enable"]), ("127.0.0.1", 8090, True))
        # qBittorrent skips its login for localhost, so there's no password here to go stale.
        self.assertFalse(values(client)["username"] or values(client)["password"])
        # In the category each app watches, so it picks up what's downloaded.
        self.assertEqual(client["categories"], [{"clientCategory": "shows", "categories": [5000]},
                                                {"clientCategory": "films", "categories": [2000]},
                                                {"clientCategory": "music", "categories": [3000]}])

    def test_bazarr_english_subtitles_from_sonarr_and_radarr(self):
        b = self.s.bazarr.settings
        self.assertTrue(b["general"]["use_sonarr"] and b["general"]["use_radarr"])
        self.assertEqual((b["sonarr"]["ip"], b["sonarr"]["port"], b["sonarr"]["apikey"]), ("172.31.73.3", 8989, KEYS["sonarr"]))
        self.assertEqual((b["radarr"]["ip"], b["radarr"]["port"]), ("172.31.73.4", 7878))
        self.assertEqual([p["name"] for p in self.s.bazarr.profiles], ["English"])
        self.assertEqual(self.s.bazarr.languages, {"en"})
        self.assertEqual((b["general"]["serie_default_profile"], b["general"]["movie_default_profile"]), (1, 1))
        self.assertEqual(b["general"]["enabled_providers"], arr.SUBTITLE_PROVIDERS)

    def test_seerr_signed_in_with_libraries_sonarr_and_radarr(self):
        seerr = self.s.seerr
        self.assertTrue(seerr.initialized)
        self.assertEqual(seerr.jellyfin["ip"], "172.31.73.1")
        self.assertTrue(all(lib["enabled"] for lib in seerr.jellyfin["libraries"]))
        [sonarr], [radarr] = seerr.dvr["sonarr"], seerr.dvr["radarr"]
        self.assertEqual((sonarr["hostname"], sonarr["port"], sonarr["apiKey"], sonarr["activeProfileId"],
                          sonarr["activeDirectory"], sonarr["isDefault"]),
                         ("172.31.73.3", 8989, KEYS["sonarr"], 4, str(self.s.media / "Shows"), True))
        self.assertEqual(sonarr["externalUrl"], "http://10.73.0.1:8989")
        self.assertEqual((radarr["activeProfileName"], radarr["minimumAvailability"]), ("HD-1080p", "released"))

    def test_signs_out_of_jellyfin_and_accepts_aide(self):
        self.assertEqual(self.s.jellyfin.tokens, set())
        self.assertIn("Accepted 3 changes, all from Set Up Downloads' settings.", self.done.output)

    def test_prints_the_pages_and_whats_left(self):
        self.assertIn("http://10.73.0.1:5055", self.done.output)
        self.assertIn("Add torrent sites in Prowlarr", self.done.output)


class SecondRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Stack(cls)
        Run(cls, cls.s, FIRST["inputs"], FIRST["secrets"])()
        cls.done = Run(cls, cls.s, SIGN_IN + [("Username", ""), ("What music quality", ""), ("What should Lidarr look for", ""), ("OpenSubtitles.com username", "")],
                      [("Password", [JF_PASSWORD, DL_PASSWORD])], aide_rc=0, report="")()

    def test_changes_nothing(self):
        self.assertEqual(self.done.rc, 0, self.done.output)
        self.assertEqual(self.done.writes(), [])
        self.assertFalse(any(c.startswith(("systemctl start", "systemctl restart", "docker compose -f"))
                             for c in self.done.stub_calls if "logs" not in c), self.done.stub_calls)
        self.assertIn("That's the login they already use.", self.done.output)
        self.assertFalse(any("Password again" in p for p in self.done.prompts))
        self.assertFalse(any("WireGuard PrivateKey" in p for p in self.done.prompts))

    def test_defaults_are_the_current_answers(self):
        self.assertTrue(any("Username [dob]" in p for p in self.done.prompts))
        self.assertTrue(any("Countries (comma-separated) [Netherlands]" in p for p in self.done.prompts))
        self.assertTrue(any("What music quality should Lidarr get? [2]" in p for p in self.done.prompts))
        self.assertTrue(any("from each artist you have? [1]" in p for p in self.done.prompts))


class ChangedAnswers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Stack(cls)
        Run(cls, cls.s, FIRST["inputs"], FIRST["secrets"])()
        cls.done = Run(cls, cls.s, SIGN_IN + [("Countries", "Switzerland"), ("What music quality", "1"), ("What should Lidarr look for", "2"), ("OpenSubtitles.com username", "subs-me")],
                      [("OpenSubtitles.com password", "os-secret"), ("Password", [JF_PASSWORD, DL_PASSWORD])])()

    def test_new_country_restarts_the_stack(self):
        self.assertEqual(self.done.rc, 0, self.done.output)
        self.assertEqual(read_env(self.s)["SERVER_COUNTRIES"], "Switzerland")
        self.assertIn("systemctl restart arr.service", self.done.stub_calls)

    def test_lidarr_switches_to_lossless(self):
        lidarr = self.s.arrs["lidarr"]
        self.assertEqual(lidarr.roots[0]["defaultQualityProfileId"], 2)

    def test_lidarr_goes_back_to_only_what_you_have(self):
        root = self.s.arrs["lidarr"].roots[0]
        self.assertEqual((root["defaultMonitorOption"], root["defaultNewItemMonitorOption"]), ("existing", "new"))

    def test_opensubtitles_account_added(self):
        b = self.s.bazarr.settings
        self.assertEqual((b["opensubtitlescom"]["username"], b["opensubtitlescom"]["password"]), ("subs-me", "os-secret"))
        self.assertEqual(b["general"]["enabled_providers"], arr.SUBTITLE_PROVIDERS + ["opensubtitlescom"])
        self.assertNotIn("os-secret", self.done.output)


class YouTube(unittest.TestCase):
    """Off unless you ask for it, and the last thing Lidarr turns to if you do."""

    @classmethod
    def setUpClass(cls):
        cls.s = Stack(cls)
        cls.first = Run(cls, cls.s, FIRST["inputs"], FIRST["secrets"])()
        cls.before = read_env(cls.s)
        cls.profiles = copy.deepcopy(cls.s.arrs["lidarr"].profiles)
        # What a second run asks, with its earlier answers kept.
        cls.again = SIGN_IN + [("Username", ""), ("What music quality", ""), ("What should Lidarr look for", ""), ("OpenSubtitles.com username", "")]
        yes = [("last resort?", "y"), ("Keep the AcoustID key", "")]
        cls.on = Run(cls, cls.s, cls.again + yes, [("Password", JF_PASSWORD), ("AcoustID API key", ["wrong-key", ACOUSTID_KEY])])()
        cls.env = read_env(cls.s)

    def provider(self, kind):
        return self.s.arrs["lidarr"].provider(kind, "YouTube (last resort)")

    def compose_calls(self, run):
        return [c.split("docker-compose.yml ", 1)[1] for c in run.stub_calls if c.startswith("docker compose") and "youtube" in c]

    def test_off_unless_you_say_yes(self):
        self.assertEqual(self.first.rc, 0, self.first.output)
        self.assertTrue(any("last resort? (y/N)" in p for p in self.first.prompts))
        self.assertNotIn("COMPOSE_PROFILES", self.before)
        self.assertEqual(self.compose_calls(self.first), [])
        [unchanged] = [p for p in self.profiles if p["name"] == "Any, upgraded to lossless"]
        self.assertIn("AAC-VBR", [q["quality"]["name"] for q in unchanged["items"][1]["items"]])

    def test_switched_on(self):
        self.assertEqual(self.on.rc, 0, self.on.output)
        self.assertEqual((self.env["COMPOSE_PROFILES"], self.env["ACOUSTID_API_KEY"]), ("youtube", ACOUSTID_KEY))
        self.assertRegex(self.env["YOUTUBE_API_KEY"], r"^[0-9a-f]{32}$")
        self.assertTrue((self.s.media / "downloads/youtube").is_dir())
        # Without a restart, which would drop the VPN.
        self.assertEqual(self.compose_calls(self.on), ["pull --quiet youtube youtube-tokens",
                                                       "up --detach --no-deps youtube-tokens youtube"])
        self.assertNotIn("systemctl restart arr.service", self.on.stub_calls)

    def test_a_wrong_key_is_asked_for_again(self):
        self.assertIn("AcoustID doesn't know that key.", self.on.output)
        self.assertEqual(sum("AcoustID API key" in p for p in self.on.prompts), 2)

    def test_keys_stay_out_of_sight(self):
        for secret in (ACOUSTID_KEY, self.env["YOUTUBE_API_KEY"]):
            self.assertNotIn(secret, self.on.output)
            self.assertFalse([c for c in self.on.stub_calls if secret in c])

    def test_lidarr_has_it_as_a_client_and_an_indexer(self):
        client, indexer = self.provider("downloadclient"), self.provider("indexer")
        self.assertEqual((values(client)["host"], values(client)["port"], values(client)["urlBase"], values(client)["apiKey"]),
                         ("172.31.73.8", 5000, "/api/sabnzbd", self.env["YOUTUBE_API_KEY"]))
        self.assertEqual((values(indexer)["baseUrl"], values(indexer)["apiPath"], values(indexer)["apiKey"]),
                         ("http://172.31.73.8:5000", "/api/newznab/api", self.env["YOUTUBE_API_KEY"]))
        # Its list of new things is every album you're missing, so Lidarr never reads that.
        self.assertEqual((indexer["enableRss"], indexer["enableAutomaticSearch"], indexer["enableInteractiveSearch"]),
                         (False, True, True))
        self.assertEqual((client["priority"], indexer["priority"], indexer["downloadClientId"]), (50, 50, client["id"]))
        self.assertNotIn("presets", indexer)

    def test_anything_from_a_site_beats_it(self):
        [profile] = [p for p in self.s.arrs["lidarr"].profiles if p["name"] == "Any, upgraded to lossless"]
        order = [[q["quality"]["name"] for q in i["items"]] or i["quality"]["name"] for i in profile["items"]]
        self.assertEqual(order, ["AAC-VBR", "Unknown", ["MP3-VBR-V0", "MP3-320"], ["FLAC", "ALAC"]])
        self.assertTrue(profile["items"][0]["allowed"])
        self.assertEqual((profile["cutoff"], profile["upgradeAllowed"]), (1005, True))
        # Lidarr's own profiles are left as they were.
        self.assertEqual(self.s.arrs["lidarr"].profiles[:3], self.profiles[:3])

    def test_then_kept_changed_and_switched_off(self):
        same = Run(self, self.s, self.again, [("Password", JF_PASSWORD)])()
        self.assertEqual((same.rc, same.writes()), (0, []), same.output)
        self.assertTrue(any("last resort? (Y/n)" in p for p in same.prompts))
        self.assertEqual(read_env(self.s), self.env)

        off = Run(self, self.s, self.again + [("last resort?", "n")], [("Password", JF_PASSWORD)])()
        self.assertEqual(off.rc, 0, off.output)
        self.assertEqual((self.provider("downloadclient"), self.provider("indexer")), (None, None))
        self.assertEqual(self.compose_calls(off), ["rm --stop --force youtube youtube-tokens"])
        self.assertEqual(read_env(self.s)["COMPOSE_PROFILES"], "")
        self.assertIsNotNone(self.s.arrs["lidarr"].provider("downloadclient", "qBittorrent"))

        self.s.youtube.acoustid_up = False
        back = Run(self, self.s, self.again + [("last resort?", "y"), ("Keep the AcoustID key", "n")],
                   [("Password", JF_PASSWORD), ("AcoustID API key", "unchecked")])()
        self.s.youtube.acoustid_up = True
        self.assertIn("can't be reached to check it", back.output)
        self.assertEqual(read_env(self.s)["ACOUSTID_API_KEY"], "unchecked")
        self.assertEqual(read_env(self.s)["YOUTUBE_API_KEY"], self.env["YOUTUBE_API_KEY"])
        self.assertIsNotNone(self.provider("indexer"))

        lossless = Run(self, self.s, self.again[:2] + [("What music quality", "1")] + self.again[3:], [("Password", JF_PASSWORD)])()
        self.assertIn("Skipped: YouTube has nothing lossless", lossless.output)
        self.assertIsNone(self.provider("indexer"))
        self.assertEqual(read_env(self.s)["COMPOSE_PROFILES"], "")
        # As setUpClass left it, for the other tests.
        Run(self, self.s, self.again[:2] + [("What music quality", "2")] + self.again[3:] + [("last resort?", "y"), ("Keep the AcoustID key", "n")],
            [("Password", JF_PASSWORD), ("AcoustID API key", ACOUSTID_KEY)])()


class VpnChecks(unittest.TestCase):
    def check_stops(self, setup, expected):
        s = Stack(self)
        setup(s)
        run = Run(self, s, FIRST["inputs"], FIRST["secrets"])()
        self.assertEqual(run.rc, 1, run.output)
        self.assertIn(expected, run.output)
        self.assertIn("nothing else was set up", run.output)
        self.assertIn("systemctl disable --now arr.service", run.stub_calls)
        self.assertIn("no server found", run.output)
        for fake in (s.qbt, *s.arrs.values(), s.bazarr, s.seerr):
            self.assertEqual(fake.writes(), [], type(fake).__name__)
        self.assertFalse(s.active.exists())
        self.assertEqual(s.jellyfin.tokens, set())

    def test_vpn_not_connecting_stops_the_stack(self):
        self.check_stops(lambda s: setattr(s.gluetun, "status", "stopped"), "The VPN didn't connect")

    def test_public_address_matching_home_stops_the_stack(self):
        self.check_stops(lambda s: setattr(s.gluetun, "ip", HOME_IP), "your home's")


class Answers(unittest.TestCase):
    def test_a_bad_key_is_asked_again(self):
        s = Stack(self)
        secrets = [("WireGuard PrivateKey", ["not a key", f"PrivateKey = {WG_KEY}"])] + FIRST["secrets"][:2]
        run = Run(self, s, FIRST["inputs"], secrets)()
        self.assertEqual(run.rc, 0, run.output)
        self.assertEqual(run.output.count("isn't a WireGuard private key"), 1)
        self.assertEqual(read_env(s)["WIREGUARD_PRIVATE_KEY"], WG_KEY)

    def test_no_music_library_leaves_lidarr_unwired_but_logged_in(self):
        s = Stack(self, music=False)
        run = Run(self, s, FIRST["inputs"] + [("put new music", "none")], FIRST["secrets"])()
        self.assertEqual(run.rc, 0, run.output)
        self.assertIn("Lidarr: not set up (no folder for music)", run.output)
        self.assertEqual(s.arrs["lidarr"].providers["downloadclient"], [])
        self.assertEqual(s.arrs["lidarr"].host["authenticationMethod"], "forms")
        self.assertIsNone(s.arrs["prowlarr"].provider("applications", "Lidarr"))
        self.assertIsNotNone(s.arrs["prowlarr"].provider("applications", "Sonarr"))
        self.assertEqual([c["clientCategory"] for c in s.arrs["prowlarr"].provider("downloadclient", "qBittorrent")["categories"]],
                         ["shows", "films"])

    def test_short_or_mismatched_passwords_are_asked_again(self):
        s = Stack(self)
        secrets = [("Password again", ["typo-typo-1", DL_PASSWORD]),
                   ("Password", [JF_PASSWORD, "short", DL_PASSWORD, DL_PASSWORD]),
                   ("WireGuard PrivateKey", [WG_KEY])]
        run = Run(self, s, FIRST["inputs"], secrets)()
        self.assertEqual(run.rc, 0, run.output)
        self.assertIn("At least 8 characters", run.output)
        self.assertIn("Those didn't match.", run.output)
        self.assertTrue(pbkdf2_matches(s.qbt.hash, DL_PASSWORD))


class Drives(unittest.TestCase):
    """Where unfinished downloads go, and how many run at once."""

    def prefs_after(self, drives=(), free=700 * 10**9, before=()):
        s = Stack(self)
        s.drives.update(drives)
        s.free = free
        s.qbt.prefs.update(before)
        run = Run(self, s, FIRST["inputs"], FIRST["secrets"])()
        self.assertEqual(run.rc, 0, run.output)
        return s.qbt.prefs

    def test_straight_to_the_media_drive_when_the_ssd_wouldnt_help(self):
        for why, drives, free in (("system drive is a hard disk", {"SYSTEM_SPINS": "1"}, 700 * 10**9),
                                  ("can't tell what the system drive is", {"SYSTEM_SPINS": ""}, 700 * 10**9),
                                  ("media drive is an SSD", {"MEDIA_SPINS": "0"}, 700 * 10**9),
                                  ("one drive for everything", {"MEDIA_SOURCE": "/dev/system1"}, 700 * 10**9),
                                  ("not enough room", {}, 100 * 10**9)):
            with self.subTest(why):
                prefs = self.prefs_after(drives, free)
                self.assertFalse(prefs["temp_path_enabled"])
                self.assertEqual((prefs["max_active_downloads"], prefs["max_active_torrents"]), (20, 60))

    def test_a_network_drive_counts_as_slow(self):
        self.assertTrue(self.prefs_after({"MEDIA_SOURCE": "nas:/media"})["temp_path_enabled"])

    def test_your_own_choices_are_kept(self):
        prefs = self.prefs_after(before={"max_active_downloads": 30, "max_connec": 20000})
        self.assertEqual((prefs["max_active_downloads"], prefs["max_connec"], prefs["max_uploads"]), (30, 20000, 200))

    def test_stays_on_the_ssd_when_the_downloads_there_leave_less_room(self):
        prefs = self.prefs_after(free=100 * 10**9, before={"temp_path_enabled": True, "temp_path": "/config/incomplete"})
        self.assertTrue(prefs["temp_path_enabled"])


class AppsFolders(unittest.TestCase):
    """What the download apps can write to. One that was broken into could leave a link there, and
    this program is root: it mustn't be led anywhere else."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.folder = self.tmp / "data/qbittorrent/qBittorrent"
        self.folder.mkdir(parents=True)
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        (self.outside / "qBittorrent.conf").write_text("not qBittorrent's\n")
        (self.tmp / ".env").write_text(f"PUID={os.getuid()}\nPGID={os.getgid()}\n")
        for name, value in (("DATA_DIR", str(self.tmp / "data")), ("ARR_DIR", str(self.tmp))):
            patch = mock.patch.object(arr, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def nothing_outside_changed(self):
        self.assertEqual({path.name: path.read_text() for path in self.outside.iterdir()}, {"qBittorrent.conf": "not qBittorrent's\n"})

    def test_a_file_is_never_written_through_a_link(self):
        path = self.folder / "x.conf"
        for name in ("x.conf", "x.conf.khione-tmp"):
            (self.folder / name).symlink_to(self.outside / "qBittorrent.conf")
        arr.write_file(str(path), "mine\n", 0o640)
        self.nothing_outside_changed()
        self.assertEqual((path.is_symlink(), path.read_text(), path.stat().st_mode & 0o777), (False, "mine\n", 0o640))

    def test_nothing_is_left_when_a_file_cant_be_written(self):
        with mock.patch.object(arr.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            arr.write_file(str(self.folder / "x.conf"), "secret\n")
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_the_login_stays_with_qbittorrent(self):
        conf = self.folder / "qBittorrent.conf"
        conf.write_text("[WebUI]\nLocalHostAuth=false\n")
        arr.save_qbittorrent_login("dob", "HASH")
        self.assertEqual(conf.read_text(), "[WebUI]\nLocalHostAuth=false\nUsername=dob\nPassword_PBKDF2=HASH\n")
        conf.unlink()
        arr.save_qbittorrent_login("dob", "HASH")
        self.assertIn("Username=dob\n", conf.read_text())
        conf.unlink()
        for what, make in (("a link", lambda: conf.symlink_to(self.outside / "qBittorrent.conf")), ("a pipe", lambda: os.mkfifo(conf))):
            with self.subTest(what):
                make()
                with self.assertRaisesRegex(ks.Stop, "qBittorrent.conf isn't an ordinary file"):
                    arr.save_qbittorrent_login("dob", "HASH")
                conf.unlink()
        self.folder.rmdir()
        self.folder.symlink_to(self.outside)
        with self.assertRaisesRegex(ks.Stop, "qBittorrent isn't an ordinary folder"):
            arr.save_qbittorrent_login("dob", "HASH")
        self.nothing_outside_changed()

    def test_a_folder_that_leads_elsewhere_isnt_given_away(self):
        incomplete, downloads = self.tmp / "data/qbittorrent/incomplete", self.tmp / "media/downloads"
        downloads.mkdir(parents=True)
        for link, make in ((incomplete, arr.make_unfinished_folder),
                           (downloads / "music", lambda: arr.make_download_folder(str(downloads), "music", (os.getuid(), os.getgid())))):
            with self.subTest(link.name), mock.patch.object(arr.os, "chown") as chown:
                link.symlink_to(self.outside)
                with self.assertRaisesRegex(ks.Stop, f"{link.name} isn't an ordinary folder"):
                    make()
                chown.assert_not_called()
                link.unlink()
                make()
                self.assertTrue(link.is_dir())
        self.nothing_outside_changed()


class Helpers(unittest.TestCase):
    def test_qbittorrent_login_replies_in_4_and_5(self):
        fake = FakeQbittorrent(None)
        fake.user, fake.temp_password = "dob", "right-one"
        url = serve(fake, self)
        with mock.patch.object(arr, "URLS", {"qbittorrent": url}):
            for reply in ((401, "Unauthorized", None), (200, "Fails.", None)):
                fake.wrong_login = reply
                self.assertFalse(arr.Qbittorrent().login("dob", "wrong"), reply)
            for reply in ((204, None), (200, "Ok.")):
                fake.good_login = reply
                self.assertTrue(arr.Qbittorrent().login("dob", "right-one"), reply)
            fake.wrong_login = (403, "Your IP address has been banned", None)
            with self.assertRaises(arr.ApiError):
                arr.Qbittorrent().login("dob", "wrong")

    def test_wireguard_key(self):
        self.assertEqual(arr.parse_wireguard_key(WG_KEY), WG_KEY)
        self.assertEqual(arr.parse_wireguard_key(f"PrivateKey = {WG_KEY}"), WG_KEY)
        for bad in ("", "abc", base64.b64encode(bytes(16)).decode(), WG_KEY[:-2] + "!="):
            self.assertIsNone(arr.parse_wireguard_key(bad), bad)

    def test_qt_ini_keeps_other_lines(self):
        text = "[A]\nx=1\n\n[Preferences]\nWebUI\\Port=8090\nWebUI\\Username=old\n\n[Z]\ny=2\n"
        out = arr.set_qt_ini(text, "Preferences", {"WebUI\\Username": "new", "WebUI\\LocalHostAuth": "false"})
        self.assertEqual(out, "[A]\nx=1\n\n[Preferences]\nWebUI\\Port=8090\nWebUI\\Username=new\n\n"
                              "WebUI\\LocalHostAuth=false\n[Z]\ny=2\n")
        self.assertEqual(arr.set_qt_ini("", "Preferences", {"k": "v"}), "[Preferences]\nk=v\n")
        self.assertEqual(arr.set_qt_ini(text, "Preferences", {"WebUI\\Username": None, "gone": None}),
                         "[A]\nx=1\n\n[Preferences]\nWebUI\\Port=8090\n\n[Z]\ny=2\n")

    def test_qbittorrent_login_goes_where_its_version_reads_it(self):
        new = "[Preferences]\nGeneral\\Locale=\nWebUI\\Username=stale\n\n[WebUI]\nLocalHostAuth=false\n"
        self.assertEqual(arr.qbt_login_settings(new, "dob", "HASH"),
                         "[Preferences]\nGeneral\\Locale=\n\n[WebUI]\nLocalHostAuth=false\n"
                         "Username=dob\nPassword_PBKDF2=HASH\n")
        old = "[Preferences]\nWebUI\\Port=8090\n"
        self.assertEqual(arr.qbt_login_settings(old, "dob", "HASH"),
                         "[Preferences]\nWebUI\\Port=8090\nWebUI\\Username=dob\nWebUI\\Password_PBKDF2=HASH\n"
                         "WebUI\\LocalHostAuth=false\n")

    def test_password_hash_is_qbittorrents_format(self):
        stored = arr.qbt_password_hash("hello world", salt=bytes(16))
        self.assertTrue(stored.startswith('"@ByteArray(AAAAAAAAAAAAAAAAAAAAAA==:'))
        self.assertTrue(pbkdf2_matches(stored, "hello world"))
        self.assertFalse(pbkdf2_matches(stored, "hello"))

    def test_made_by_us(self):
        self.assertTrue(arr.made_by_us("/etc/arr/.env"))
        self.assertTrue(arr.made_by_us("/etc/systemd/system/arr.service.d/khione-media.conf"))
        self.assertTrue(arr.made_by_us("/etc/systemd/system/multi-user.target.wants/arr.service"))
        for path in ("/etc/arrgh", "/etc/systemd/system/multi-user.target.wants/sshd.service", "/etc/passwd"):
            self.assertFalse(arr.made_by_us(path), path)


if __name__ == "__main__":
    unittest.main()
