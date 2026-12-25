"""Tests for payload/editions/server/arr/khione-qbittorrent-tidy, its units and how they're installed.

    python3 -I tools/tests/test_khione_qbittorrent_tidy.py -v

Runs the command against a fake qBittorrent on 127.0.0.1.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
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
GB = 10**9


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(ARR / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", [str(REPO / "payload/editions/server/lib"), *sys.path]):
        loader.exec_module(module)
    return module


tidy = load("khione-qbittorrent-tidy")


class FakeQbittorrent:
    def __init__(self):
        self.prefs = {"save_path": "/mnt/my media/downloads", "temp_path": "/config/incomplete", "temp_path_enabled": True}
        self.torrents, self.files, self.calls = [], {}, []
        self.refuse = set()

    def add(self, name, files, state="downloading", progress=0.5, size=GB, on_ssd=True):
        t = {"hash": f"h{len(self.torrents)}", "name": name, "state": state, "progress": progress, "size": size,
             "auto_tmm": True, "content_path": ("/config/incomplete/music/" if on_ssd else "/mnt/my media/downloads/music/") + name}
        self.torrents.append(t)
        self.files[t["hash"]] = list(files)
        return t

    def get(self, path, query):
        if path == "/app/preferences":
            return self.prefs
        if path == "/torrents/info":
            return self.torrents
        if path == "/torrents/files":
            return [{"name": n} for n in self.files[query["hash"]]]

    def post(self, path, form):
        self.calls.append((path, form))
        if path == "/app/setPreferences":
            self.prefs.update(json.loads(form["json"]))
        elif path == "/torrents/renameFile":
            names = self.files[form["hash"]]
            if form["oldPath"] in self.refuse or form["newPath"] in names:
                return 409
            names[names.index(form["oldPath"])] = form["newPath"]
        return 200


class Case(unittest.TestCase):
    def setUp(self):
        self.qbt = qbt = FakeQbittorrent()

        class Handler(BaseHTTPRequestHandler):
            def answer(self, code, body=b""):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                self.answer(200, json.dumps(qbt.get(url.path, dict(urllib.parse.parse_qsl(url.query)))).encode())

            def do_POST(self):
                form = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                self.answer(qbt.post(self.path, dict(urllib.parse.parse_qsl(form))))

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mounts = Path(tmp.name) / "mounts"
        self.state = Path(tmp.name) / "state.json"
        self.media_is("exfat")
        self.free = 700 * GB

    def media_is(self, fstype):
        self.mounts.write_text(f"/dev/nvme0n1p2 / ext4 rw 0 0\n/dev/nvme0n1p2 /config ext4 rw 0 0\n/dev/sdb1 /mnt/my\\040media {fstype} rw 0 0\n")

    def run_it(self, expect=0):
        output = io.StringIO()
        with mock.patch.object(tidy, "API", f"http://127.0.0.1:{self.server.server_port}"), \
                mock.patch.object(tidy, "STATE", str(self.state)), mock.patch.object(tidy, "MOUNTS", str(self.mounts)), \
                mock.patch.object(tidy.shutil, "disk_usage", lambda p: mock.Mock(free=self.free)), \
                contextlib.redirect_stdout(output):
            self.assertEqual(tidy.main(), expect, output.getvalue())
        return output.getvalue()

    def paths(self):
        return [p for p, _ in self.qbt.calls]


class Room(Case):
    def test_leaves_things_alone_with_room(self):
        self.qbt.add("Album", ["Album/01.flac"])
        self.assertEqual(self.run_it(), "")
        self.assertEqual(self.qbt.calls, [])

    def test_back_to_the_media_drive_when_nearly_full_and_returns_once_all_fits(self):
        self.qbt.add("Album", ["Album/01.flac"], size=300 * GB)
        self.free = 49 * GB
        self.assertIn("Only 49 GB free", self.run_it())
        self.assertFalse(self.qbt.prefs["temp_path_enabled"])
        self.free = 390 * GB  # 300 GB of downloads would leave less than twice what's kept free
        self.assertEqual(self.run_it(), "")
        self.assertFalse(self.qbt.prefs["temp_path_enabled"])
        self.free = 410 * GB
        self.assertIn("go there again", self.run_it())
        self.assertTrue(self.qbt.prefs["temp_path_enabled"])
        self.assertEqual(self.run_it(), "")

    def test_stays_off_if_you_switched_it_off(self):
        self.qbt.prefs["temp_path_enabled"] = False
        self.assertEqual(self.run_it(), "")
        self.assertFalse(self.qbt.prefs["temp_path_enabled"])

    def test_leaves_your_own_folder_alone(self):
        self.qbt.prefs["temp_path"] = "/mnt/my media/temp"
        self.free = 1 * GB
        self.run_it()
        self.assertTrue(self.qbt.prefs["temp_path_enabled"])


class Names(Case):
    def test_renames_only_what_the_drive_refuses(self):
        t = self.qbt.add('Live: 12"', ['Live: 12"/01. Why?.flac', 'Live: 12"/cover.jpg'], state="error")
        fine = self.qbt.add("星街すいせい", ["星街すいせい/01. ビビデバ.flac"])
        self.assertIn("Renamed 2 files", self.run_it())
        self.assertEqual(self.qbt.files[t["hash"]], ["Live- 12'/01. Why.flac", "Live- 12'/cover.jpg"])
        self.assertEqual(self.qbt.files[fine["hash"]], ["星街すいせい/01. ビビデバ.flac"])
        self.assertIn(("/torrents/start", {"hashes": t["hash"]}), self.qbt.calls)

    def test_two_names_that_become_the_same(self):
        t = self.qbt.add("A", ["A/x.flac", "A/x?.flac", "A/x*?.flac", "A/???", "A/??"])
        self.run_it()
        self.assertEqual(self.qbt.files[t["hash"]], ["A/x.flac", "A/x (2).flac", "A/x_.flac", "A/_", "A/_ (2)"])

    def test_each_download_is_looked_at_once(self):
        self.qbt.add("A", ["A/x?.flac"])
        self.run_it()
        self.qbt.files["h0"] = ["A/y?.flac"]
        self.qbt.calls.clear()
        self.run_it()
        self.assertEqual(self.qbt.calls, [])

    def test_waits_for_the_list_of_files_and_for_moves(self):
        waiting = self.qbt.add("A", [], state="metaDL")
        moving = self.qbt.add("B", ["B/x?.flac"], state="moving")
        self.run_it()
        self.assertEqual(self.qbt.calls, [])
        self.qbt.files[waiting["hash"]] = ["A/x?.flac"]
        waiting["state"] = moving["state"] = "downloading"
        self.run_it()
        self.assertEqual(self.paths(), ["/torrents/renameFile"] * 2)

    def test_tries_again_after_a_refusal(self):
        self.qbt.add("A", ["A/x?.flac"])
        self.qbt.refuse.add("A/x?.flac")
        self.assertIn("wouldn't rename 1 file:", self.run_it())
        self.qbt.refuse.clear()
        self.run_it()
        self.assertEqual(self.qbt.files["h0"], ["A/x.flac"])

    def test_a_linux_drive_takes_any_name(self):
        self.media_is("ext4")
        self.qbt.add("A", ["A/x?.flac"])
        self.run_it()
        self.assertEqual(self.qbt.calls, [])


class SentOn(Case):
    def test_a_complete_download_left_behind_is_sent_on_a_few_times(self):
        t = self.qbt.add("A", ["A/x.flac"], state="stalledUP", progress=1)
        self.qbt.add("B", ["B/x.flac"], state="stalledUP", progress=1, on_ssd=False)
        self.qbt.add("C", ["C/x.flac"])
        for _ in range(5):
            self.run_it()
        calls = [form for path, form in self.qbt.calls if path == "/torrents/setAutoManagement"]
        self.assertEqual(calls, [{"hashes": t["hash"], "enable": e} for e in ("false", "true")] * tidy.SEND_TRIES)


class Trouble(Case):
    def test_quiet_when_qbittorrent_is_away(self):
        with mock.patch.object(self.server, "server_port", 1):
            self.assertIn("didn't answer", self.run_it())

    def test_a_spoilt_state_file_starts_afresh(self):
        self.state.write_text("{")
        self.qbt.add("A", ["A/x.flac"])
        self.run_it()
        self.assertEqual(json.loads(self.state.read_text())["checked"], ["h0"])


class Install(unittest.TestCase):
    def test_installed_and_switched_on(self):
        text = COMMON.read_text()
        body = text[text.index("\nconfigure_arr() {"):]
        body = body[:body.index("\n}\n")]
        self.assertIn('"$assets_dir/khione-qbittorrent-tidy" /usr/local/lib/khione/khione-qbittorrent-tidy', body)
        self.assertIn("{khione-qbittorrent-tidy.service,khione-qbittorrent-tidy.timer} /etc/systemd/system/", body)
        self.assertLess(body.index("khione-qbittorrent-tidy.timer"), body.index("systemctl_live daemon-reload"))
        self.assertRegex(MODE.read_text(), r"(?m)^  khione-qbittorrent-tidy\.timer\b")
        self.assertIn("in_chroot || sudo sysctl -q -p /etc/sysctl.d/90-khione-downloads.conf", body)

    def test_matches_set_up_downloads_and_the_stack(self):
        setup = load("khione-arr-setup")
        self.assertEqual(tidy.UNFINISHED, setup.UNFINISHED)
        self.assertGreater(setup.UNFINISHED_ROOM * GB, 2 * tidy.KEEP_FREE)
        self.assertEqual(tidy.API, f"http://127.0.0.1:{setup.QBT_PORT}/api/v2")
        unit = (ARR / "khione-qbittorrent-tidy.service").read_text()
        self.assertIn("StandardInput=file:/usr/local/lib/khione/khione-qbittorrent-tidy\n", unit)
        self.assertIn("exec -T --user abc qbittorrent python3 -I -\n", unit)


if __name__ == "__main__":
    unittest.main()
