"""Tests for the Server's start page: payload/editions/server/home and configure_landing_page
in payload/common/lib/common.sh.

    python3 -I tools/tests/test_khione_home_status.py -v

The checker runs against fake services on 127.0.0.1, with a stub systemctl.
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
HOME = REPO / "payload/editions/server/home"
MODE = REPO / "payload/editions/server/mode.sh"
COMMON = REPO / "payload/common/lib/common.sh"
FONTS = REPO / "payload/editions/server/jellyfin-theme/fonts"
sys.dont_write_bytecode = True


def load_script():
    loader = importlib.machinery.SourceFileLoader("khione_home_status", str(HOME / "khione-home-status"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


status = load_script()


def http_service(test, code, context=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(code)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    if context:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return server.server_port


def listening_socket(test):
    """Accepts connections (the kernel does) and never says anything."""
    sock = socket.create_server(("127.0.0.1", 0))
    test.addCleanup(sock.close)
    return sock.getsockname()[1]


def closed_port():
    with socket.create_server(("127.0.0.1", 0)) as sock:
        return sock.getsockname()[1]


class Checker(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.out = self.dir / "run"
        self.out.mkdir()
        self.page = self.dir / "index.html"
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.systemctl(1)
        for name, value in {"PAGE": str(self.page), "OUT_DIR": str(self.out), "TIMEOUT": 0.5}.items():
            patch = mock.patch.object(status, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.dict(os.environ, PATH=str(self.bin))
        patch.start()
        self.addCleanup(patch.stop)

    def systemctl(self, code):
        stub = self.bin / "systemctl"
        stub.write_text(f'#!/bin/sh\n[ "$*" = "is-enabled --quiet arr.service" ] && exit {code}\nexit 9\n')
        stub.chmod(0o755)

    def run_with(self, **rows):
        self.page.write_text("".join(
            f'<div class="row" data-id="{name}" data-port="{port}" data-scheme="{scheme}"><span></span></div>'
            for name, (scheme, port) in rows.items()) + '<div class="row">no port</div>')
        self.assertEqual(status.main(), 0)
        return json.loads((self.out / "status.json").read_text())

    def test_any_http_reply_is_up(self):
        got = self.run_with(ok=("http", http_service(self, 200)), moved=("http", http_service(self, 302)),
                            login=("http", http_service(self, 401)), broken=("http", http_service(self, 500)))
        self.assertEqual(got["services"], {"ok": "up", "moved": "up", "login": "up", "broken": "up"})

    def test_closed_and_silent_ports_are_down(self):
        start = time.monotonic()
        got = self.run_with(closed=("http", closed_port()), silent=("http", listening_socket(self)))
        self.assertEqual(got["services"], {"closed": "down", "silent": "down"})
        self.assertLess(time.monotonic() - start, 3)

    def test_tcp(self):
        got = self.run_with(share=("tcp", listening_socket(self)), gone=("tcp", closed_port()))
        self.assertEqual(got["services"], {"share": "up", "gone": "down"})

    @unittest.skipUnless(shutil.which("openssl"), "openssl isn't installed")
    def test_https_with_a_self_signed_certificate(self):
        cert, key = self.dir / "cert.pem", self.dir / "key.pem"
        subprocess.run([shutil.which("openssl", path=os.defpath) or "/usr/bin/openssl", "req", "-x509", "-newkey", "ec",
                        "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-subj", "/CN=test", "-days", "1",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        self.assertEqual(self.run_with(cockpit=("https", http_service(self, 200, context)))["services"], {"cockpit": "up"})

    def test_downloads_follows_arr_service(self):
        port = listening_socket(self)
        self.assertIs(self.run_with(a=("tcp", port))["downloads"], False)
        self.systemctl(0)
        self.assertIs(self.run_with(a=("tcp", port))["downloads"], True)
        (self.bin / "systemctl").unlink()
        self.assertIs(self.run_with(a=("tcp", port))["downloads"], False)

    def test_the_file(self):
        before = int(time.time())
        got = self.run_with(a=("tcp", closed_port()))
        self.assertEqual(set(got), {"checked_at", "downloads", "services"})
        self.assertGreaterEqual(got["checked_at"], before)
        self.assertEqual(stat.S_IMODE((self.out / "status.json").stat().st_mode), 0o644)
        self.assertEqual([p.name for p in self.out.iterdir()], ["status.json"])

    def test_nothing_written_for_a_page_it_cannot_use(self):
        for page in (None, "<p>No services</p>", '<div data-id="a" data-port="1" data-scheme="ftp"></div>',
                     '<div data-id="a" data-port="x" data-scheme="http"></div>'):
            with self.subTest(page=page), redirect_stderr(StringIO()) as said:
                if page is not None:
                    self.page.write_text(page)
                self.assertEqual(status.main(), 1)
                self.assertIn("khione-home-status:", said.getvalue())
                self.assertEqual(list(self.out.iterdir()), [])


class Elements(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.all = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.all.append((tag, dict(attrs)))


def mode_array(name):
    return subprocess.run(["bash", "-c", f'source "$1"; printf "%s\\n" "${{{name}[@]}}"', "bash", str(MODE)],
                          capture_output=True, text=True, check=True).stdout.split()


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (HOME / "index.html").read_text()
        cls.elements = Elements(cls.text).all
        cls.rows = []  # (row's attributes, its link)
        for tag, attrs in cls.elements:
            if attrs.get("class") == "row":
                cls.rows.append([attrs, None])
            elif tag == "a":
                cls.rows[-1][1] = attrs["href"]

    def test_rows(self):
        ids = [row["data-id"] for row, _ in self.rows if "data-id" in row]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 12)
        for row, link in self.rows:
            if "data-port" not in row:
                continue
            self.assertIn(row["data-scheme"], ("http", "https", "tcp"))
            if row["data-scheme"] != "tcp":
                self.assertEqual(link, f"{row['data-scheme']}://@HOSTNAME@.local:{row['data-port']}/")

    def test_every_service_is_open_to_the_home_network(self):
        reachable = {r.removesuffix("/tcp") for r in mode_array("FIREWALL_RULES_LAN") if r.endswith("/tcp")}
        reachable |= set(mode_array("DOCKER_LAN_PORTS"))
        self.assertEqual({row["data-port"] for row, _ in self.rows if "data-port" in row} - reachable, set())

    def test_nothing_inline_and_nothing_from_elsewhere(self):
        policy = [a["content"] for t, a in self.elements if a.get("http-equiv") == "Content-Security-Policy"]
        self.assertEqual(len(policy), 1)
        self.assertNotIn("unsafe", policy[0])
        for tag, attrs in self.elements:
            self.assertNotEqual(tag, "style")
            self.assertNotIn("style", attrs)
            self.assertEqual([a for a in attrs if a.startswith("on")], [])
            if tag == "script":
                self.assertEqual(attrs["src"], "home.js")
            for key in ("src", "href"):
                if "//" in attrs.get(key, ""):
                    self.assertRegex(attrs[key], r"^(https?|smb)://@HOSTNAME@\.local[:/]")
        self.assertNotRegex((HOME / "home.css").read_text(), r"url\([\"']?(https?:|//)")

    def test_downloads_group(self):
        self.assertEqual(self.text.count('data-group="downloads"'), 1)
        note = [a for _, a in self.elements if a.get("class") == "unset"]
        self.assertEqual(len(note), 1)
        self.assertIn("hidden", note[0])


class Install(unittest.TestCase):
    def test_mode(self):
        self.assertIn("darkhttpd", mode_array("OFFICIAL_PACKAGES"))
        self.assertIn("80/tcp", mode_array("FIREWALL_RULES_LAN"))
        services = mode_array("SERVICES_ENABLE")
        for unit in ("khione-home.service", "khione-home-status.timer", "khione-home-status.service"):
            self.assertIn(unit, services)
        self.assertIn('LANDING_PAGE_DIR_REL="editions/server/home"', MODE.read_text())

    def configure(self, *args, **env):
        """Runs configure_landing_page with a sudo that puts everything under a temp folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root, bin_dir = Path(tmp.name) / "root", Path(tmp.name) / "bin"
        (root / "etc/systemd/system").mkdir(parents=True)
        bin_dir.mkdir()
        stub = bin_dir / "sudo"
        stub.write_text('''#!/bin/bash
echo "$*" >> "$LOG"
case "$1" in install) ;; *) exit 0 ;; esac
args=()
for a in "$@"; do
  case "$a" in /usr/*|/etc/*) args+=("$ROOT$a") ;; *) args+=("$a") ;; esac
done
exec "${args[@]}"
''')
        stub.chmod(0o755)
        (bin_dir / "systemd-detect-virt").symlink_to("/usr/bin/false")  # "not in a chroot"; the real one wants root
        self.log = Path(tmp.name) / "log"
        self.log.touch()
        out = subprocess.run(["bash", "-euo", "pipefail", "-c", 'source "$1"; shift; configure_landing_page "$@"',
                              "bash", str(COMMON), *map(str, args)], capture_output=True, text=True,
                             env={"PATH": f"{bin_dir}:/usr/bin", "ROOT": str(root), "LOG": str(self.log), **env})
        return out, root

    def test_installs_everything(self):
        out, root = self.configure(HOME, FONTS, "sam")
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        page = root / "usr/share/khione-home"
        for name in ("home.css", "home.js", "server-badge.png"):
            self.assertEqual((page / name).read_bytes(), (HOME / name).read_bytes())
        self.assertEqual({p.name for p in (page / "fonts").iterdir()},
                         {"JetBrainsMono-Regular.subset.woff2", "JetBrainsMono-Bold.subset.woff2", "OFL.txt"})
        self.assertEqual(list((page / "status").iterdir()), [])
        self.assertTrue(os.access(root / "usr/local/bin/khione-home-status", os.X_OK))
        for path in ("systemd/system/khione-home.service", "systemd/system/khione-home-status.service",
                     "systemd/system/khione-home-status.timer", "sysusers.d/khione-home.conf", "tmpfiles.d/khione-home.conf"):
            self.assertTrue((root / "etc" / path).is_file(), path)
        self.assertIn("systemd-sysusers /etc/sysusers.d/khione-home.conf", self.log.read_text())
        html = (page / "index.html").read_text()
        body = html[html.index("<body"):]
        self.assertNotIn("@HOSTNAME@", body)
        self.assertNotIn("@USER@", body)
        self.assertRegex(body, r'<span class="where">sam@[a-z0-9.-]+: ~</span>')
        self.assertEqual(stat.S_IMODE((page / "index.html").stat().st_mode), 0o644)

    def test_every_file_in_the_folder_is_installed(self):
        text = COMMON.read_text()
        body = text[text.index("\nconfigure_landing_page() {"):]
        body = body[:body.index("\n}\n")]
        for path in HOME.iterdir():
            self.assertIn(path.name, body)

    def test_other_editions_skip_it(self):
        out, root = self.configure("", "", "sam")
        self.assertEqual(out.returncode, 0)
        self.assertIn("skipping", out.stdout)
        self.assertFalse((root / "usr").exists())
        self.assertNotEqual(self.configure("/nowhere", FONTS, "sam")[0].returncode, 0)

    def test_the_checkers_account_and_folder_match_its_unit(self):
        unit = (HOME / "khione-home-status.service").read_text()
        user = re.search(r"^User=(.+)$", unit, re.M).group(1)
        self.assertIn(f"u {user} ", (HOME / "khione-home.sysusers").read_text())
        self.assertIn(f"d {status.OUT_DIR} 0755 {user} {user} ", (HOME / "khione-home.tmpfiles").read_text())
        self.assertIn(f"ReadWritePaths={status.OUT_DIR}\n", unit)
        self.assertIn(f"BindReadOnlyPaths={status.OUT_DIR}:/usr/share/khione-home/status\n", (HOME / "khione-home.service").read_text())


if __name__ == "__main__":
    unittest.main()
