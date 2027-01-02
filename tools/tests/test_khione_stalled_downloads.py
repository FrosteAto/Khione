"""Tests for payload/editions/server/arr/khione-stalled-downloads, its units and how they're installed.

    python3 -I tools/tests/test_khione_stalled_downloads.py -v

Runs the command against a fake Sonarr, Radarr, Lidarr and qBittorrent on 127.0.0.1, with a stand-in
for Docker that runs what it's given for qBittorrent's container here.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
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
KEYS = {"Sonarr": "s" * 32, "Radarr": "r" * 32, "Lidarr": "l" * 32}
HALF_HOUR = 1800


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(ARR / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", [str(REPO / "payload/editions/server/lib"), *sys.path]):
        loader.exec_module(module)
    return module


stalled = load("khione-stalled-downloads")


class Fakes:
    """The three apps under /<app> and qBittorrent under /api/v2, sharing a list of downloads."""

    def __init__(self):
        self.torrents, self.queue, self.by_hand, self.gone, self.asked = [], [], set(), [], []
        self.settings = {"autoRedownloadFailed": True, "autoRedownloadFailedFromInteractiveSearch": True}
        self.dht, self.nodes, self.refuse, self.broken = True, 350, set(), set()

    def add(self, name, state="stalledDL", completed=500, size=1000, entries=1, app="Lidarr"):
        n = len(self.torrents) + len(self.gone)
        t = {"hash": f"abc{n:037d}", "name": name, "state": state, "size": size, "completed": completed,
             "progress": completed / size if size > 0 else 0}
        self.torrents.append(t)
        for i in range(entries if app else 0):
            self.queue.append({"id": 1000 + n * 50 + i, "title": name, "downloadId": t["hash"].upper(), "app": app})
        return t

    def handle(self, method, app, path, query):
        if app is None:
            return 200, {"/app/preferences": {"dht": self.dht}, "/torrents/info": self.torrents,
                         "/transfer/info": {"dht_nodes": self.nodes, "connection_status": "connected"}}[path]
        self.asked.append(app)
        if app in self.broken:
            return 503, {}
        queue = [e for e in self.queue if e["app"] == app]
        if path == "/config/downloadclient":
            return 200, self.settings
        if path == "/queue" and method == "GET":
            kind = {"Lidarr": "Artist", "Sonarr": "Series", "Radarr": "Movie"}[app]
            asked = query.get(f"includeUnknown{kind}Items") == "true"
            return 200, {"records": [e for e in queue if asked or not e.get("unknown")]}
        if path == "/history":
            known = query["downloadId"] in {e["downloadId"] for e in queue} - self.by_hand
            return 200, {"records": [{"downloadId": query["downloadId"], "eventType": "grabbed"}] if known else []}
        if path.startswith("/queue/") and method == "DELETE":
            entry = next(e for e in queue if e["id"] == int(path.rsplit("/", 1)[1]))
            if entry["title"] in self.refuse:
                return 500, {}
            self.gone.append((entry["title"], query))
            self.queue = [e for e in self.queue if e["downloadId"] != entry["downloadId"]]
            self.torrents = [t for t in self.torrents if t["hash"].upper() != entry["downloadId"]]
            return 200, {}
        raise AssertionError(f"{method} {path}")

    def removed(self):
        return [title for title, _ in self.gone]


class Case(unittest.TestCase):
    def setUp(self):
        self.fakes = fakes = Fakes()

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                url = urllib.parse.urlsplit(self.path)
                app, _, path = url.path[1:].partition("/")
                app = None if app == "api" else app
                path = "/" + path.removeprefix("v2/" if app is None else "api/v1/" if app == "Lidarr" else "api/v3/")
                if app and self.headers.get("X-Api-Key") != KEYS[app]:
                    code, body = 401, {}
                else:
                    code, body = fakes.handle(self.command, app, path, dict(urllib.parse.parse_qsl(url.query)))
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_DELETE = answer

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.tmp / ".env").write_text("# keys\nOTHER=a=b\n" + "".join(f"{app.upper()}_API_KEY={key}\n" for app, key in KEYS.items()))
        self.services = {name: ("running", "") for name in ("qbittorrent", "sonarr", "radarr", "lidarr")} | {"gluetun": ("running", "healthy")}
        self.now = 1_000_000.0

    def docker(self, args, **kwargs):
        self.assertEqual(args[:4], ["docker", "compose", "-f", str(self.tmp / "docker-compose.yml")])
        if args[4] == "ps":
            rows = [json.dumps({"Service": s, "State": state, "Health": health}) for s, (state, health) in self.services.items()]
            return subprocess.CompletedProcess(args, 0, "\n".join(rows), "")
        self.assertEqual(args[4:12], ["exec", "-T", "--user", "abc", "qbittorrent", "python3", "-I", "-c"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(args[12].replace("http://127.0.0.1:8090", self.base), {})
        return subprocess.CompletedProcess(args, 0, out.getvalue(), "")

    def run_it(self, expect=0):
        out = io.StringIO()
        apps = {app: f"{self.base}/{app}/api/{url.rsplit('/', 1)[1]}" for app, url in stalled.APPS.items()}
        with mock.patch.object(stalled, "ARR_DIR", str(self.tmp)), mock.patch.object(stalled, "APPS", apps), \
                mock.patch.object(stalled.subprocess, "run", self.docker), \
                mock.patch.object(stalled.time, "time", lambda: self.now), \
                mock.patch.dict(os.environ, {"STATE_DIRECTORY": str(self.tmp)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(stalled.main(), expect, out.getvalue())
        return out.getvalue()

    def hours(self, hours):
        """That much time goes by, with a check every half hour."""
        out = ""
        for _ in range(int(hours * 2)):
            self.now += HALF_HOUR
            out += self.run_it()
        return out


class Replacing(Case):
    def test_after_six_hours_without_anything(self):
        self.fakes.add("Dead")
        self.assertEqual(self.run_it(), "")
        self.assertEqual(self.hours(5.5), "")
        self.assertEqual(self.fakes.gone, [])
        self.assertIn("Nothing received in 6 hours, so Lidarr is looking for another: Dead", self.hours(0.5))
        self.assertEqual(self.fakes.gone, [("Dead", {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "false"})])
        self.assertEqual(self.hours(1), "")

    def test_every_byte_starts_the_wait_again(self):
        slow = self.fakes.add("Slow")
        self.run_it()
        for _ in range(4):
            self.hours(5)
            slow["completed"] += 1
        self.assertEqual(self.fakes.gone, [])

    def test_after_two_hours_when_nothing_has_arrived_at_all(self):
        self.fakes.add("Dead from the start", completed=0)
        started = self.fakes.add("Slow to start", completed=0)
        self.run_it()
        self.assertEqual(self.hours(1.5), "")
        started["completed"] = 1
        self.assertIn("Nothing received in 2 hours, so Lidarr is looking for another: Dead from the start", self.hours(0.5))
        self.hours(5.5)
        self.assertEqual(self.fakes.removed(), ["Dead from the start"])

    def test_a_magnet_link_nobody_answers(self):
        self.fakes.add("Nobody", state="metaDL", completed=0, size=-1)
        answered = self.fakes.add("Answered", state="metaDL", completed=0, size=-1)
        self.run_it()
        self.hours(1.5)
        answered.update(size=1000, state="stalledDL")
        self.hours(1)
        self.assertEqual(self.fakes.removed(), ["Nobody"])

    def test_films_and_shows_too(self):
        for app in KEYS:
            self.fakes.add(f"Dead in {app}", app=app)
        self.run_it()
        out = self.hours(6)
        for app in KEYS:
            self.assertIn(f"so {app} is looking for another: Dead in {app}", out)
        self.assertEqual(len(self.fakes.gone), 3)

    def test_what_an_app_no_longer_ties_to_anything(self):
        for app in KEYS:
            self.fakes.add(f"Odd for {app}", app=app)
        for entry in self.fakes.queue:
            entry["unknown"] = True
        self.run_it()
        self.hours(6)
        self.assertEqual(sorted(self.fakes.removed()), sorted(f"Odd for {app}" for app in KEYS))

    def test_one_app_in_trouble_doesnt_stop_the_others(self):
        self.fakes.add("Film", app="Radarr")
        self.fakes.add("Album")
        self.run_it()
        self.hours(5.5)
        self.fakes.broken.add("Radarr")
        self.now += HALF_HOUR
        self.assertIn("Radarr answered 503 to GET /config/downloadclient", self.run_it(expect=1))
        self.assertEqual(self.fakes.removed(), ["Album"])
        self.fakes.broken.clear()
        self.hours(0.5)
        self.assertEqual(self.fakes.removed(), ["Album", "Film"])

    def test_one_download_with_many_albums_goes_once(self):
        self.fakes.add("Discography", entries=12)
        self.run_it()
        self.hours(7)
        self.assertEqual(self.fakes.removed(), ["Discography"])

    def test_a_few_at_a_time_the_longest_wait_first(self):
        old = [self.fakes.add(f"Old {i}")["name"] for i in range(stalled.AT_ONCE)]
        self.run_it()
        self.hours(1)
        self.fakes.add("New")
        self.hours(6)
        self.assertEqual(sorted(self.fakes.removed()), sorted(old))
        self.hours(0.5)
        self.assertEqual(self.fakes.removed()[-1], "New")

    def test_goes_on_when_lidarr_refuses_one(self):
        self.fakes.add("Refused")
        self.fakes.add("Dead")
        self.fakes.refuse.add("Refused")
        self.run_it()
        self.hours(5.5)
        self.now += HALF_HOUR
        self.assertIn("Refused: Lidarr answered 500 to DELETE", self.run_it(expect=1))
        self.assertEqual(self.fakes.removed(), ["Dead"])
        self.fakes.refuse.clear()
        self.hours(0.5)
        self.assertEqual(self.fakes.removed(), ["Dead", "Refused"])


class LeftAlone(Case):
    def test_complete_queued_paused_moving_and_in_trouble(self):
        self.fakes.add("Complete", state="stalledUP", completed=1000)
        for state in ("queuedDL", "stoppedDL", "pausedDL", "moving", "checkingDL", "error", "missingFiles"):
            self.fakes.add(state, state=state)
        self.run_it()
        self.hours(20)
        self.assertEqual(self.fakes.gone, [])

    def test_time_in_the_queue_doesnt_count(self):
        t = self.fakes.add("Waiting its turn")
        self.run_it()
        self.hours(4)
        t["state"] = "queuedDL"
        self.hours(10)
        t["state"] = "stalledDL"
        self.hours(2)
        self.assertEqual(self.fakes.gone, [])
        self.hours(1)
        self.assertEqual(self.fakes.removed(), ["Waiting its turn"])

    def test_what_the_apps_didnt_pick(self):
        self.fakes.add("In none of the apps", app=None)
        mine = self.fakes.add("Added by hand")
        self.fakes.by_hand.add(mine["hash"].upper())
        self.run_it()
        self.assertEqual(self.hours(20), "")
        self.assertEqual(self.fakes.gone, [])

    def test_time_without_a_connection_doesnt_count(self):
        self.fakes.add("Dead")
        self.run_it()
        self.hours(5)
        self.services["gluetun"] = ("running", "unhealthy")
        self.hours(10)
        self.services["gluetun"] = ("running", "healthy")
        self.fakes.nodes = 0
        self.hours(10)
        self.fakes.nodes = 350
        self.hours(1)  # the first half hour of it began without one
        self.assertEqual(self.fakes.gone, [])
        self.hours(0.5)
        self.assertEqual(self.fakes.removed(), ["Dead"])

    def test_without_dht_the_vpn_alone_says_its_online(self):
        self.fakes.add("Dead")
        self.fakes.dht, self.fakes.nodes = False, 0
        self.run_it()
        self.hours(6)
        self.assertEqual(self.fakes.removed(), ["Dead"])

    def test_time_the_server_was_off_doesnt_count(self):
        self.fakes.add("Dead")
        self.run_it()
        self.now += 48 * 3600
        self.run_it()
        self.hours(5.5)
        self.assertEqual(self.fakes.gone, [])

    def test_when_the_app_is_told_not_to_search_again(self):
        self.fakes.add("Dead")
        for setting in self.fakes.settings:
            self.fakes.settings = dict.fromkeys(self.fakes.settings, True) | {setting: False}
            self.hours(7)
        self.assertEqual(self.fakes.gone, [])

    def test_quiet_while_the_apps_are_off(self):
        self.fakes.add("Dead")
        for services in ({}, {**self.services, "qbittorrent": ("exited", "")}, {**self.services, "gluetun": ("restarting", "")}):
            self.services = services
            self.assertEqual(self.hours(7), "")
        self.assertEqual(self.fakes.gone, [])

    def test_an_app_that_is_off_isnt_asked(self):
        self.fakes.add("Dead", app="Sonarr")
        self.services["sonarr"] = ("exited", "")
        self.hours(7)
        self.assertEqual(self.fakes.gone, [])
        self.assertNotIn("Sonarr", self.fakes.asked)

    def test_a_spoilt_memory_starts_the_wait_again(self):
        self.fakes.add("Dead")
        self.run_it()
        self.hours(5.5)
        for spoilt in ("{", "[]", '{"at": null}'):
            (self.tmp / "downloads.json").write_text(spoilt)
            self.hours(5.5)
        self.assertEqual(self.fakes.gone, [])


class Trouble(Case):
    def test_says_what_didnt_answer_and_never_the_key(self):
        (self.tmp / ".env").write_text("".join(f"{app.upper()}_API_KEY=wrong-one\n" for app in KEYS))
        out = self.run_it(expect=1)
        self.assertIn("Sonarr answered 401 to GET /config/downloadclient", out)
        self.assertNotIn("wrong-one", out)

    def test_docker_refusing(self):
        with mock.patch.object(self, "docker", lambda args, **_: subprocess.CompletedProcess(args, 1, "", "first\nno such service\n")):
            self.assertEqual(self.run_it(expect=1), "Docker: no such service\n")


class Install(unittest.TestCase):
    def test_installed_and_switched_on(self):
        text = COMMON.read_text()
        body = text[text.index("\nconfigure_arr() {"):]
        body = body[:body.index("\n}\n")]
        self.assertIn('install -Dm755 "$assets_dir/khione-stalled-downloads" /usr/local/bin/khione-stalled-downloads', body)
        self.assertIn("{khione-stalled-downloads.service,khione-stalled-downloads.timer} /etc/systemd/system/", body)
        self.assertLess(body.index("khione-stalled-downloads.timer"), body.index("systemctl_live daemon-reload"))
        self.assertRegex(MODE.read_text(), r"(?m)^  khione-stalled-downloads\.timer\b")
        self.assertTrue(os.access(ARR / "khione-stalled-downloads", os.X_OK))

    def test_matches_the_units_and_set_up_downloads(self):
        unit = (ARR / "khione-stalled-downloads.service").read_text()
        self.assertIn("ExecStart=/usr/local/bin/khione-stalled-downloads\n", unit)
        self.assertIn("StateDirectory=khione-stalled-downloads\n", unit)
        self.assertIn("OnUnitActiveSec=30min\n", (ARR / "khione-stalled-downloads.timer").read_text())
        self.assertGreater(stalled.LONGEST_GAP, HALF_HOUR)
        setup = load("khione-arr-setup")
        self.assertIn(f"http://127.0.0.1:{setup.QBT_PORT}/api/v2", stalled.LOOK)
        for app, url in stalled.APPS.items():
            self.assertEqual(url, f"http://127.0.0.1:{setup.ARRS[app.lower()]['port']}{setup.ARRS[app.lower()]['api']}")


if __name__ == "__main__":
    unittest.main()
