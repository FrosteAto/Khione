"""Add VPN Device, Set Up Off-Site Backup and Set Up Home Assistant, from their first question to
the end, over the same conversation khione-setup-window has with them. Stand-ins play the programs
and servers they talk to.

    python3 -I tools/tests/test_khione_setup_tools.py -v
"""
import http.server
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SERVER = REPO / "payload/editions/server"
RUN = f"""
import os, runpy, sys
os.geteuid = lambda: 0  # these tools need root, but every path here is a temporary folder
sys.path.insert(0, {str(SERVER / 'lib')!r})
import khione_setup
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
STUBS = {
    "wg": 'case $1 in genkey) echo PRIVATE;; genpsk) echo SHARED;; pubkey) echo "PUBLIC-of-$(cat)";; esac',
    "qrencode": "cat >/dev/null; echo picture",
    "curl": '[ -e "$STUBS/duckdns-down" ] && exit 6; while [ $# -gt 1 ]; do shift; done; '
            'grep -q "token=right" "$1" && echo OK || echo KO',
    "ssh-keyscan": 'echo "|1|x|y ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJi0VsjgmbRVhtB8mBFbmgWjWVtTQnJPZ4XmgTCBGBvB"',
    "restic": 'echo "$*" >>"$STUBS/restic.log"; [ -e "$STUBS/refuse" ] && { echo "Permission denied" >&2; exit 1; }; '
              '[ -e "$STUBS/password" ] && ! cmp -s "$STUBS/password" "$RESTIC_PASSWORD_FILE" && exit 12; '
              'case "$*" in *init) touch "$STUBS/made";; *) [ -e "$STUBS/made" ];; esac',
    "systemctl": 'echo "$*" >>"$STUBS/systemctl.log"',
}


class Tool(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name, body in STUBS.items():
            (self.tmp / name).write_text(f"#!/bin/sh\n{body}\n")
            (self.tmp / name).chmod(0o755)

    def talk(self, tool, *answers, **env):
        """Everything the tool says, as [(kind, message)], giving it these answers in order."""
        done = subprocess.run([sys.executable, "-I", "-c", RUN, str(SERVER / tool), "--window"], text=True, timeout=30,
                              input="".join(json.dumps({"answer": a}) + "\n" for a in answers), capture_output=True,
                              env={"PATH": f"{self.tmp}:/usr/bin:/bin", "STUBS": str(self.tmp), "HOME": str(self.tmp),
                                   "KHIONE_WIREGUARD_DIR": str(self.tmp / "wg0"),
                                   "KHIONE_BACKUP_DIR": str(self.tmp / "backup"), **env})
        self.code, self.log = done.returncode, done.stderr
        return [(message.pop("khione"), message) for message in map(json.loads, done.stdout.splitlines())]

    def said(self, messages):
        return " ".join(message.get("text", "") for kind, message in messages if kind in ("say", "fail"))


class Vpn(Tool):
    TOOL = "vpn/khione-vpn-add-device"
    CONF = "[Interface]\nAddress = 10.73.0.1/24\nPrivateKey = SERVER\n"

    def setUp(self):
        super().setUp()
        self.wg = self.tmp / "wg0"
        self.wg.mkdir()
        (self.wg / "wg0.conf").write_text(self.CONF)

    def test_first_device(self):
        messages = self.talk(self.TOOL, ["my home!"], ["home.duckdns.org"], ["wrong"], ["right"], ["my phone"], ["phone"])
        self.assertEqual(self.code, 0, self.log)
        said = self.said(messages)
        for complaint in ("An address has only", "DuckDNS didn't accept", "A name has only"):
            self.assertIn(complaint, said)
        self.assertIn("[Peer]\n# phone\nPublicKey = PUBLIC-of-PRIVATE\nPresharedKey = SHARED\nAllowedIPs = 10.73.0.2/32",
                      (self.wg / "wg0.conf").read_text())
        config = next(message for kind, message in messages if kind == "device")["config"]
        self.assertIn("PrivateKey = PRIVATE", config)
        self.assertIn("Endpoint = home.duckdns.org:51820", config)
        self.assertNotIn("PRIVATE\n", (self.wg / "wg0.conf").read_text().replace("PUBLIC-of-PRIVATE\n", ""))
        self.assertEqual((self.wg / "ddns.curl").stat().st_mode & 0o777, 0o600)
        self.assertIn("reload-or-restart wg-quick@wg0.service", (self.tmp / "systemctl.log").read_text())

    def test_next_device_gets_its_own_address_and_name(self):
        (self.wg / "endpoint").write_text("home.example\n")
        self.talk(self.TOOL, ["phone"])
        messages = self.talk(self.TOOL, ["phone"], ["laptop"])
        self.assertIn("already a device called phone", self.said(messages))
        self.assertIn("# laptop\n", (self.wg / "wg0.conf").read_text())
        self.assertIn("AllowedIPs = 10.73.0.3/32", (self.wg / "wg0.conf").read_text())

    def test_nothing_is_saved_when_duckdns_cant_be_reached(self):
        (self.tmp / "duckdns-down").touch()
        messages = self.talk(self.TOOL, ["home.duckdns.org"], ["right"])
        self.assertIn("DuckDNS can't be reached", self.said(messages))
        self.assertEqual((self.code, sorted(p.name for p in self.wg.iterdir())), (1, ["wg0.conf"]))


class Backup(Tool):
    TOOL = "backup/khione-setup-backup"
    ANSWERS = (True, ["zh1234", "zh1234.rsync.net"], True, [""])

    def test_a_whole_run(self):
        messages = self.talk(self.TOOL, *self.ANSWERS)
        self.assertEqual(self.code, 0, self.log)
        folder = self.tmp / "backup"
        self.assertEqual({p.name: oct(p.stat().st_mode & 0o777) for p in folder.iterdir() if p.suffix != ".pub"},
                         dict.fromkeys(("id_ed25519", "known_hosts", "restic-password", "repo.env"), "0o600"))
        copied = {message["label"]: message["value"] for kind, message in messages if kind == "copy"}
        self.assertEqual(copied["Backup password"], (folder / "restic-password").read_text().strip())
        self.assertTrue(copied["This server's public key"].startswith("ssh-ed25519 "))
        self.assertTrue(copied["ED25519 fingerprint"].startswith("SHA256:"))
        self.assertIn(f"sftp.args=-i {folder}/id_ed25519", (self.tmp / "restic.log").read_text())

    def test_again_keeps_the_key_and_password(self):
        self.talk(self.TOOL, *self.ANSWERS)
        before = [(self.tmp / "backup" / name).read_text() for name in ("id_ed25519", "restic-password")]
        messages = self.talk(self.TOOL, *self.ANSWERS)
        self.assertIn("a backup there already", self.said(messages))
        self.assertEqual(before, [(self.tmp / "backup" / name).read_text() for name in ("id_ed25519", "restic-password")])

    def test_a_new_install_finds_the_old_backup_again(self):
        (self.tmp / "made").touch()
        (self.tmp / "password").write_text("the one from before\n")
        messages = self.talk(self.TOOL, *self.ANSWERS[:3], ["a wrong one"], [" the one from before "], [""])
        self.assertEqual(self.code, 0, self.log)
        self.assertEqual(self.said(messages).count("made with another password"), 2)
        self.assertIn("carries on from that", self.said(messages))
        self.assertNotIn(" init", (self.tmp / "restic.log").read_text())
        self.assertIn("the one from before", [message["value"] for kind, message in messages if kind == "copy"])
        self.assertEqual((self.tmp / "backup/restic-password").read_text(), "the one from before\n")
        self.assertFalse((self.tmp / "backup/restic-password.new").exists())

    def test_giving_up_on_the_password_changes_nothing(self):
        self.talk(self.TOOL, *self.ANSWERS)
        before = (self.tmp / "backup/restic-password").read_text()
        (self.tmp / "password").write_text("somebody else's\n")
        self.talk(self.TOOL, *self.ANSWERS[:3], ["a wrong one"])  # and then the window is closed
        self.assertEqual(self.code, 130)
        self.assertEqual((self.tmp / "backup/restic-password").read_text(), before)

    def test_a_fingerprint_that_doesnt_match_stops_it(self):
        messages = self.talk(self.TOOL, *self.ANSWERS[:2], False)
        self.assertIn("nothing was sent", self.said(messages))
        self.assertFalse((self.tmp / "restic.log").exists() or (self.tmp / "backup/known_hosts").exists())

    def test_being_refused_is_explained(self):
        (self.tmp / "refuse").touch()
        messages = self.talk(self.TOOL, *self.ANSWERS)
        self.assertIn("didn't let this server in", self.said(messages))
        self.assertIn("Permission denied", self.log)

    def test_nightly_run_uses_the_same_connection(self):
        """restic adds the server's name itself with sftp.args, but not with sftp.command."""
        for name in ("khione-setup-backup", "khione-backup-run"):
            text = (SERVER / "backup" / name).read_text()
            self.assertIn("sftp.args=", text)
            self.assertNotIn("sftp.command", text)


class HomeAssistant(Tool):
    TOOL = "ha-dashboard/khione-setup-ha-integrations"

    def setUp(self):
        super().setUp()
        test, self.asked, self.there = self, [], ["met"]

        class Handler(http.server.BaseHTTPRequestHandler):
            def reply(self, code, body):
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_GET(self):
                if self.headers["Authorization"] != "Bearer good":
                    self.reply(401, {})
                elif self.path == "/api/config":
                    self.reply(200, {"latitude": 1.5, "longitude": 2.5, "elevation": 3})
                else:
                    self.reply(200, [{"domain": domain} for domain in test.there])

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.asked.append((self.path.rsplit("/", 1)[-1], body))
                if "handler" in body:
                    self.reply(200, {"type": "form", "flow_id": body["handler"]})
                elif self.path.endswith("speedtestdotnet"):
                    self.reply(400, {"message": "no"})
                else:
                    self.reply(200, {"type": "create_entry"})

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def test_adds_whats_missing(self):
        messages = self.talk(self.TOOL, ["bad"], ["good"], KHIONE_HASS_URL=self.url)
        self.assertEqual(self.code, 0, self.log)
        said = self.said(messages)
        for line in ("didn't accept that token", "Weather: already there", "Processor and memory: added",
                     "Internet speed: Home Assistant refused it", "Not added: Internet speed."):
            self.assertIn(line, said)
        self.assertNotIn("met", [flow.get("handler") for _, flow in self.asked])

    def test_the_weather_gets_a_place(self):
        self.there = []
        self.talk(self.TOOL, ["good"], KHIONE_HASS_URL=self.url)
        self.assertIn(("met", {"location": {"latitude": 1.5, "longitude": 2.5}, "elevation": 3}), self.asked)

    def test_not_running(self):
        messages = self.talk(self.TOOL, ["good"], KHIONE_HASS_URL="http://127.0.0.1:9")
        self.assertIn("isn't answering", self.said(messages))
        self.assertEqual(self.code, 1)


if __name__ == "__main__":
    unittest.main()
