"""Report a Problem (khione-report): what it leaves out, what it leaves in, and both kinds of its window,
without a screen.

    python3 -I tools/tests/test_khione_report.py -v
"""
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_khione_updates_window import BROADWAY, COMMON, PySide6, load, on_xfce

tool = load("report/khione-report", "khione_report")
REPO = Path(__file__).resolve().parents[2]

# (what a log says, what's left of it). The people here are Miku Hatsune (miku) and Rin (rin); the computer is leek-box.
OUT = [
    ("miku ran sudo; MIKU, Miku Hatsune and rin too", "<name> ran sudo; <name>, <name> and <name> too"),
    ("leek-box sshd: hello leek-box!", "<name> sshd: hello <name>!"),
    ("can't open /home/miku/Music/our wedding.flac: no such file", "can't open ~/<file>: no such file"),
    ("can't read '/home/rin/.config/kitty/kitty.conf'", "can't read '~/.config/kitty/kitty.conf'"),
    ("/run/media/miku/Miku's Drive/x is full", "/run/media/<file>'s Drive/x is full"),
    ("/mnt/films/Something Private (2001).mkv: broken", "/mnt/<file>: broken"),
    ("from 192.168.1.20 port 22, 10.0.0.1:443 and 2a02:c7c:1:2::5", "from <address> port 22, <address>:443 and <address>"),
    ("rhost=::ffff:192.168.1.20 addr:192.168.1.20, fe80::a1%wlan0", "rhost=<address> addr:<address>, <address>%wlan0"),
    ("MAC=aa:bb:cc:00:11:22:dd:ee:ff:00:11:22:08:00 SRC", "MAC=<device>:<device>:08:00 SRC"),
    ("wlan0: aa:BB:cc:00:11:22, /org/bluez/hci0/dev_AA_BB_CC_00_11_22", "wlan0: <device>, /org/bluez/hci0/dev_<device>"),
    ("mail to someone.else+x@example.co.uk failed", "mail to <email> failed"),
    ("https://me:pw@example.org/feed?user=1&api_key=abc123&x=2", "https://<hidden>@example.org/feed?user=1&api_key=<hidden>&x=2"),
    ("password=leek! next", "password=<hidden> next"),
    ('{"accessToken": "abc def", "a": 1}', '{"accessToken": <hidden>, "a": 1}'),
    ("Authorization: Bearer abc.def", "Authorization: Bearer <hidden>"),
    ("SSID='Our Home' and ssid=\"Our Home\", Config: added 'ssid' value 'Our Home'",
     "SSID=<network> and ssid=<network>, Config: added 'ssid' value <network>"),
    ("PrivateKey = QGh5c2ljYWxseS1hLWtleS1vZi10aGlydHktdHdvLWI=", "PrivateKey = <hidden>"),
    ("peer QGh5c2ljYWxseS1hLWtleS1vZi10aGlydHktdHdvLWI= went", "peer <key> went"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJpc3MiOiJhIn0.abc-def_g ok", "<key> ok"),
    ("got Ab3dEf6hIj9kLm2nOp5qRs8t", "got <key>"),
    ("disk ata-x at /dev/disk/by-id/ata-WDC_WD40-68N_WD-WCC7K012 and dev-disk-by\\x2duuid-1234.device",
     "disk ata-x at /dev/disk/by-id/<drive> and dev-disk-by\\x2duuid-<drive>"),
    ("id 0f3e4d5c-1111-2222-3333-444455556666 boot 0123456789abcdef0123456789abcdef", "id <id> boot <id>"),
    ("miku.duckdns.org and khione-svr.local answered", "<address> and <address> answered"),
    ("\x1b[31mred\x1b[0m", "red"),
]
STAYS = """
Dec 29 14:32:28 plasmashell: qrc:/qt/qml/ScrollView.qml:58:29: a loop
upgraded linux (7.3.11.arch1-2 -> 7.3.12.arch1-1), haskell-vector (0.13.2.0-679), chromium (143.0.7499.40-1)
user@1000.service: Failed with result 'timeout'. getty@tty1.service, wg-quick@wg0.service
kernel: pci 0000:00:10.0: error -32, spi-nor id bytes: f7 c0 30 09 03 00
listening on 127.0.0.1:8096 and 0.0.0.0, [::1]
/usr/lib/systemd/system-generators/systemd-gpt-auto-generator failed, ~/.local/share/khione/x.log
khione-update: Khione 4.2.0, Arch Linux, root, archlinux.org
"""


def hide(text):
    return tool.hide(text, "Miku Hatsune", "Hatsune", "leek-box", "miku", "rin")


class WhatItSays(unittest.TestCase):
    def test_nobody_can_be_found_in_it(self):
        for line, left in OUT:
            with self.subTest(line):
                self.assertEqual(hide(line), left)

    def test_what_went_wrong_is_still_there(self):
        for line in STAYS.strip().splitlines():
            self.assertEqual(hide(line), line)

    def test_who_is_who(self):
        def person(name, uid, full=""):
            return mock.Mock(pw_name=name, pw_uid=uid, pw_gecos=full)
        with mock.patch.object(tool.pwd, "getpwall", lambda: [person("root", 0), person("miku", 1000, "Miku Hatsune,Room 1"), person("nobody", 65534),
                                                              person("user", 1001)]), \
                mock.patch.object(tool.socket, "gethostname", lambda: "archlinux"):
            names = tool.people()
        self.assertEqual(names[:2], ["Miku Hatsune", "Hatsune"], "the longest first, or half of it stays")
        self.assertEqual({*names[2:]}, {"miku", "Miku"})

    def test_the_same_error_again_only_counts_up(self):
        log = ("Dec 29 10:00:00 a[1]: broke\nDec 29 10:00:01 kernel: [UFW BLOCK] SRC=1.2.3.4\nDec 29 10:00:02 b: once\n"
               "Dec 29 10:00:03 a[2]: broke")
        self.assertEqual(tool.errors(log), ["Dec 29 10:00:02 b: once", "Dec 29 10:00:03 a: broke (x2)"])
        crash = {"exe": "/usr/bin/x", "sig": 6, "time": 0}
        self.assertRegex(tool.crashed(json.dumps([crash, crash])), r"^\w+ \d+ [\d:]+ /usr/bin/x, signal 6 \(x2\)$")
        self.assertEqual(tool.crashed(""), "")

    def test_an_update_that_went_well_only_says_what_it_complained_about(self):
        log = Path(__file__).with_name("x.log")
        with mock.patch.object(tool, "read", lambda path: "one\nwarning: two\nthree" if path == str(log) else ""):
            self.assertEqual(tool.updated({"state": "done", "log": str(log)}), "warning: two")
            self.assertEqual(tool.updated({"state": "failed", "log": str(log)}), "one\nwarning: two\nthree")
        self.assertEqual(tool.updated({}), "")

    def test_only_what_changed_is_taken_from_pacmans_log(self):
        log = ("[1] [PACMAN] Running 'pacman -Syu'\n[2] [ALPM] running 'x.hook'...\n[3] [ALPM] upgraded a (1 -> 2)\n"
               "[4] [ALPM-SCRIPTLET] ==> Building\n[5] [ALPM-SCRIPTLET] ==> ERROR: no\n[6] [ALPM] transaction completed\n")
        self.assertEqual([line[1] for line in tool.PACMAN.findall(log)], ["1", "3", "5"])

    def test_it_always_fits_on_github(self):
        flood = "\n".join(f"Dec 29 10:00:00 thing: number {n} went wrong" for n in range(20000))
        with mock.patch.object(tool, "said", lambda *command: "[]" if command[0] == "coredumpctl" else flood), \
                mock.patch.object(tool, "read", lambda path: flood):
            text = tool.report()
        self.assertLessEqual(len(text), tool.MOST)
        self.assertIn("== Packages from the AUR ==", text, "no part takes another's room")
        self.assertIn("number 19999 ", text, "the newest are the ones that count")

    def test_one_part_that_cant_be_read_doesnt_stop_the_others(self):
        with mock.patch.object(tool, "said", lambda *command: "no json" if command[0] == "coredumpctl" else "fine"), \
                mock.patch.object(tool.ku, "read_release", side_effect=OSError("it's broken")):
            text = tool.report()
        self.assertIn("== Khione ==\nThis couldn't be read: OSError(\"it's broken\")\n", text)
        self.assertRegex(text, r"crashed this week ==\nThis couldn't be read: JSONDecodeError")
        self.assertIn("== Packages from the AUR ==\nfine", text)

    def test_a_computer_that_has_none_of_the_programs(self):
        with mock.patch.dict(os.environ, {"PATH": "/nowhere"}):
            self.assertIn("== Errors since it started ==\nNone\n", tool.report())

    def test_the_form_it_opens_is_there(self):
        form = REPO / ".github/ISSUE_TEMPLATE" / re.search(r"template=(\S+)$", tool.FORM)[1]
        self.assertIn("Khione Hub, then Report a Problem", form.read_text())


class Windows(unittest.TestCase):
    """What the buttons do. Its words come from here, and nothing opens for real."""

    def setUp(self):
        self.ran = []
        for name, value in (("report", lambda: "it broke"), ("run", self.ran.append)):
            patch = mock.patch.object(tool, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    @unittest.skipUnless(PySide6, "PySide6 isn't installed")
    def test_plasmas(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QPlainTextEdit, QPushButton
        app = QApplication.instance() or QApplication([])
        seen = {}

        def use():
            window = next(each for each in app.topLevelWidgets() if each.windowTitle() == "Report a Problem")
            buttons = {each.text(): each for each in window.findChildren(QPushButton)}
            text = window.findChild(QPlainTextEdit)
            self.assertFalse(buttons["Copy and Open GitHub"].isEnabled(), "there's nothing to copy yet")
            end = time.monotonic() + 10
            while not buttons["Copy and Open GitHub"].isEnabled() and time.monotonic() < end:
                app.processEvents()
            text.setPlainText(f"{text.toPlainText()}, not my name")
            buttons["Copy and Open GitHub"].click()
            seen["copied"] = app.clipboard().text()
            saved = Path(self.enterContext(tempfile.TemporaryDirectory())) / "report.txt"
            with mock.patch.object(QFileDialog, "getSaveFileName", lambda *_: (str(saved), "")):
                buttons["Save..."].click()
            seen["saved"] = saved.read_text()
            with mock.patch.object(QFileDialog, "getSaveFileName", lambda *_: ("/proc/no", "")):
                buttons["Save..."].click()
            seen["said"] = " ".join(each.text() for each in window.findChildren(QLabel))
            buttons["Close"].click()
            seen["open"] = window.isVisible()
            return 0
        with mock.patch.object(QApplication, "exec", lambda *_: use()), mock.patch("khione_ui.application", lambda *_: app):
            tool.qt_window()
        self.assertEqual(seen["copied"], "it broke, not my name", "what somebody took out stays out")
        self.assertEqual(seen["saved"], "it broke, not my name\n")
        self.assertEqual(self.ran, [{"open": tool.FORM}])
        self.assertIn("It couldn't be saved", seen["said"])
        self.assertFalse(seen["open"])

    @unittest.skipUnless(BROADWAY, "GTK 4 and libadwaita aren't installed")
    def test_ulws(self):
        done = on_xfce(GTK, COMMON / "report/khione-report", COMMON / "ui", COMMON / "updates", about=None)
        self.assertEqual(done.returncode, 0, done.stderr)
        found = json.loads(done.stdout)
        self.assertEqual(found, {"before": False, "ran": [{"open": tool.FORM}], "status": tool.COPIED, "text": "it broke"})


GTK = """
import importlib.machinery, importlib.util, json, sys, time
sys.dont_write_bytecode = True
program, *libraries = sys.argv[1:]
sys.path[:0] = libraries
import gi
gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk
loader = importlib.machinery.SourceFileLoader("window", program)
window = importlib.util.module_from_spec(importlib.util.spec_from_loader("window", loader))
loader.exec_module(window)
ran, found = [], {}
window.run, window.report = ran.append, lambda: time.sleep(1) or "it broke"

def inside(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from inside(child)
        child = child.get_next_sibling()

def shown():
    top, = Gtk.Window.list_toplevels()
    return [widget for widget in inside(top) if widget.get_mapped()]

def buttons():
    return {widget.get_label(): widget for widget in shown() if isinstance(widget, Gtk.Button)}

def early():
    found["before"] = buttons()["Copy and Open GitHub"].get_sensitive()

def later():
    buttons()["Copy and Open GitHub"].emit("clicked")
    text, = [widget.get_buffer() for widget in shown() if isinstance(widget, Gtk.TextView)]
    labels = [widget.get_text() for widget in shown() if isinstance(widget, Gtk.Label)]
    found.update(ran=ran, status=window.COPIED if window.COPIED in labels else labels, text=text.get_text(*text.get_bounds(), False))
    buttons()["Close"].emit("clicked")

GLib.timeout_add(600, early)
GLib.timeout_add(2500, later)
code = window.gtk_window()
print(json.dumps(found))
sys.exit(code)
"""


if __name__ == "__main__":
    unittest.main()
