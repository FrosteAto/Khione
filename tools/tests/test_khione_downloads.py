"""Tests for payload/editions/server/ha-dashboard/collectors/khione-downloads.

    python3 -I tools/tests/test_khione_downloads.py -v

docker and systemctl are stubs; Gluetun's control server and the home-address lookup are fake
HTTP servers.
"""
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "payload/editions/server/ha-dashboard/collectors/khione-downloads"
sys.dont_write_bytecode = True


def load_script():
    loader = importlib.machinery.SourceFileLoader("khione_downloads", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


dl = load_script()

KEY = "c0ffee" * 5
VPN_IP, HOME_IP = "185.107.80.9", "81.2.3.4"
APPS = ["gluetun", "qbittorrent", "prowlarr", "flaresolverr", "sonarr", "radarr", "lidarr", "bazarr", "seerr"]

DOCKER = r'''#!/usr/bin/python3 -I
import json, os, sys
with open(os.environ["LOG"], "a") as log:
    log.write("docker " + " ".join(sys.argv[1:]) + "\n")
rows = json.loads(os.environ["CONTAINERS"])
if os.environ.get("OLD_COMPOSE"):
    print(json.dumps(rows))
else:
    print("\n".join(json.dumps(r) for r in rows))
'''

SYSTEMCTL = r'''#!/bin/sh
echo "systemctl $*" >> "$LOG"
[ "$1 $3" = "is-enabled arr.service" ] && [ -n "$ENABLED" ]
'''


class Fake(BaseHTTPRequestHandler):
    """Gluetun's control server (with the API key) and the home-address lookup."""
    status = "running"
    public_ip = VPN_IP
    home = HOME_IP
    calls = []

    def do_GET(self):
        Fake.calls.append(self.path)
        if self.path == "/trace":
            if Fake.home is None:
                return self.reply(500, "")
            return self.reply(200, f"fl=1\nh=1.1.1.1\nip={Fake.home}\nts=1\n", "text/plain")
        if self.headers.get("X-API-Key") != KEY:
            return self.reply(401, json.dumps({"error": "unauthorized"}))
        body = {"/v1/vpn/status": {"status": Fake.status},
                "/v1/portforward": {"port": 51413},
                "/v1/publicip/ip": {"public_ip": Fake.public_ip, "country": "Netherlands",
                                    "city": "Amsterdam"}}.get(self.path)
        self.reply(200 if body else 404, json.dumps(body or {}))

    def reply(self, code, text, kind="application/json"):
        data = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def row(service, state="running", health=""):
    return {"Service": service, "State": state, "Health": health, "Name": f"arr-{service}-1"}


class Collector(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Fake.status, Fake.public_ip, Fake.home, Fake.calls = "running", VPN_IP, HOME_IP, []
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp))
        (self.tmp / "bin").mkdir()
        for name, text in (("docker", DOCKER), ("systemctl", SYSTEMCTL)):
            (self.tmp / "bin" / name).write_text(text)
            (self.tmp / "bin" / name).chmod(0o755)
        publish = self.tmp / "bin/khione-publish"
        publish.write_text((SCRIPT.parent / "khione-publish").read_text().replace("/var/lib/hass", str(self.tmp)))
        publish.chmod(0o755)
        self.etc = self.tmp / "arr"
        self.etc.mkdir()
        (self.etc / "docker-compose.yml").write_text("name: arr\n")
        (self.etc / "gluetun-auth.toml").write_text(
            f'[[roles]]\nname = "khione"\nroutes = ["GET /v1/vpn/status"]\nauth = "apikey"\napikey = "{KEY}"\n')
        self.log = self.tmp / "log"
        self.log.write_text("")
        self.env = {"PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "LOG": str(self.log),
                    "ENABLED": "1", "CONTAINERS": json.dumps([row(app) for app in APPS])}

    def collect(self, **env):
        snapshot = self.tmp / "snapshots" / "downloads.json"
        with mock.patch.dict(os.environ, {**self.env, **env}), \
                mock.patch.object(dl, "ARR_DIR", str(self.etc)), \
                mock.patch.object(dl, "GLUETUN", self.url), \
                mock.patch.object(dl, "HOME_IP_URL", self.url + "/trace"), \
                redirect_stdout(StringIO()):
            self.assertEqual(dl.main(), 0)
        self.text = snapshot.read_text()
        self.assertEqual(snapshot.stat().st_mode & 0o777, 0o644)
        return json.loads(self.text)

    def test_youtube_counts_only_if_its_there(self):
        s = self.collect()
        self.assertEqual(set(s["services"]), set(APPS))
        rows = [row(app) for app in APPS] + [row("youtube", "restarting"), row("youtube-tokens")]
        s = self.collect(CONTAINERS=json.dumps(rows))
        self.assertEqual((s["state"], s["down"]), ("down", ["youtube"]))

    def test_all_up_and_protected(self):
        s = self.collect()
        self.assertEqual(s["state"], "ok")
        self.assertEqual(s["down"], [])
        self.assertEqual(s["services"], {app: "running" for app in APPS})
        self.assertEqual(s["vpn"], {"up": True, "country": "Netherlands", "port": 51413, "protected": True})
        self.assertIsInstance(s["checked_at"], int)

    def test_never_writes_an_address(self):
        self.collect()
        self.assertNotIn(VPN_IP, self.text)
        self.assertNotIn(HOME_IP, self.text)
        self.assertNotIn("Amsterdam", self.text)

    def test_an_app_down_or_missing(self):
        rows = [row(app) for app in APPS if app != "seerr"]
        rows[4] = row("sonarr", "exited")
        rows[0] = row("gluetun", "running", "healthy")
        s = self.collect(CONTAINERS=json.dumps(rows))
        self.assertEqual(s["state"], "down")
        self.assertEqual(s["down"], ["sonarr", "seerr"])
        self.assertEqual((s["services"]["sonarr"], s["services"]["seerr"]), ("exited", "missing"))
        self.assertTrue(s["vpn"]["protected"])

    def test_unhealthy_counts_as_down(self):
        rows = [row(app) for app in APPS]
        rows[0] = row("gluetun", "running", "unhealthy")
        s = self.collect(CONTAINERS=json.dumps(rows))
        self.assertEqual((s["state"], s["down"], s["services"]["gluetun"]), ("down", ["gluetun"], "unhealthy"))
        self.assertFalse(s["vpn"]["up"])
        self.assertEqual(Fake.calls, [])

    def test_vpn_address_is_the_home_address(self):
        Fake.public_ip = HOME_IP
        s = self.collect()
        self.assertEqual(s["state"], "vpn")
        self.assertEqual((s["vpn"]["up"], s["vpn"]["protected"]), (True, False))

    def test_tunnel_down(self):
        Fake.status = "stopped"
        s = self.collect()
        self.assertEqual(s["state"], "vpn")
        self.assertEqual(s["vpn"], {"up": False, "country": "", "port": 0, "protected": False})
        self.assertNotIn("/trace", Fake.calls)

    def test_home_address_unknown_is_not_green(self):
        Fake.home = None
        s = self.collect()
        self.assertEqual(s["state"], "vpn")
        self.assertIsNone(s["vpn"]["protected"])

    def test_wrong_key_is_vpn_down(self):
        (self.etc / "gluetun-auth.toml").write_text('apikey = "nope"\n')
        s = self.collect()
        self.assertEqual((s["state"], s["vpn"]["up"]), ("vpn", False))

    def test_not_set_up(self):
        s = self.collect(ENABLED="")
        self.assertEqual((s["state"], s["services"], s["down"]), ("off", {}, []))
        self.assertNotIn("docker", self.log.read_text())
        self.assertEqual(Fake.calls, [])

    def test_not_installed(self):
        (self.etc / "docker-compose.yml").unlink()
        s = self.collect()
        self.assertEqual(s["state"], "off")
        self.assertEqual(self.log.read_text(), "")

    def test_older_compose_lists_containers_as_one_array(self):
        s = self.collect(OLD_COMPOSE="1")
        self.assertEqual(s["state"], "ok")


class Units(unittest.TestCase):
    def test_timer_every_five_minutes_and_enabled(self):
        timer = (SCRIPT.parent / "khione-downloads.timer").read_text()
        self.assertIn("OnUnitActiveSec=5min", timer)
        mode = (REPO / "payload/editions/server/mode.sh").read_text()
        self.assertIn("khione-downloads.timer khione-downloads.service", mode)

    def test_dashboard_reads_both_snapshots(self):
        snippet = (REPO / "payload/editions/server/ha-dashboard/configuration-snippet.yaml").read_text()
        self.assertIn('cat /config/snapshots/downloads.json', snippet)
        self.assertIn('cat /config/snapshots/container_updates.json', snippet)
        home = (REPO / "payload/editions/server/ha-dashboard/panels/home.js").read_text()
        for entity in ("sensor.khione_downloads", "sensor.khione_container_updates"):
            self.assertIn(entity, home)


if __name__ == "__main__":
    unittest.main()
