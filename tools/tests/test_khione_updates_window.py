"""The window Khione Updates: what it shows for each way an update can go, and what its buttons do. Both
kinds of it are opened without a screen.

    python3 -I tools/tests/test_khione_updates_window.py -v
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
COMMON = REPO / "payload/common"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
try:
    import PySide6
except ImportError:
    PySide6 = None
try:
    import gi
    gi.require_version("Adw", "1")
    BROADWAY = shutil.which("gtk4-broadwayd")
except (ImportError, ValueError):
    BROADWAY = None


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(COMMON / path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    return module


ku = load("updates/khione_update.py", "khione_update")
load("ui/khione_launch.py", "khione_launch")
if PySide6:
    load("ui/khione_ui.py", "khione_ui")
window = load("updates/khione-updates", "updates_window")

NODE = {"VERSION": "4.0.0", "EDITION": "node", "KHIONE_USER": "tester"}
NEW = {"version": "4.0.2", "changes": [["4.0.2", "- Two."], ["4.0.1", "- **One**."]]}
STEPS = ["Checking that it can go ahead", "Updating Arch's own packages", "Installing Khione 4.0.2"]
RUNNING = {"state": "running", "began": 5, "version": "4.0.2", "from": "4.0.0", "steps": STEPS, "step": 2, "now": "Installing Immich",
           "part": 0.5, "log": "/var/log/khione/x.log", "undo": "half"}
DONE = RUNNING | {"state": "done", "undo": "whole", "notes": [], "restart": [],
                  "kept": [{"path": "/etc/greetd/config.toml", "new": "/var/lib/khione/new-settings/etc/greetd/config.toml"}],
                  "replaced": [{"path": "/usr/local/bin/khione-hub", "yours": "/var/lib/khione/your-changes/usr/local/bin/khione-hub"}]}


class Computer(unittest.TestCase):
    """What the computer and GitHub say is up to each test."""

    def setUp(self):
        self.release, self.status, self.found, self.ran, self.commands = dict(NODE), {}, None, [], []
        self.answer = subprocess.CompletedProcess([], 0, "", "")

        def look():
            if isinstance(self.found, Exception):
                raise self.found
            return self.found

        def command(argv, **_):
            self.commands.append(argv)
            return self.answer
        for where, name, value in ((ku, "read_release", lambda: self.release), (ku, "read_status", lambda: dict(self.status)),
                                   (ku, "look", look), (window, "run", lambda button: self.ran.append(button))):
            patch = mock.patch.object(where, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.command = mock.patch.object(window.subprocess, "run", command)

    def opened(self):
        """The window's own side of things, once it has looked."""
        updates = window.Updates()
        if updates.busy == "look":
            updates.look()
        return updates

    def press(self, updates, label):
        action = dict(updates.page().buttons)[label]
        job = updates.press(action)
        if job:
            with self.command:
                job()

    @staticmethod
    def words(page):
        return "\n".join([page.title, *(str(each[1]) for each in page.parts)])


class Pages(Computer):
    def test_while_it_looks(self):
        updates = window.Updates()
        self.assertEqual(updates.progress(), (None, "Looking for a new version..."))
        self.assertEqual(updates.page().title, "Khione Updates")

    def test_on_the_newest(self):
        page = self.opened().page()
        self.assertEqual((page.title, page.parts), ("You have the newest Khione", (("text", "This is Khione Node 4.0.0."),)))
        self.assertEqual([label for label, _ in page.buttons], ["Close", "Look Again"])

    def test_something_new_with_everything_in_between(self):
        self.found = NEW
        page = self.opened().page()
        self.assertEqual(page.title, "Khione 4.0.2 is out")
        for words in ("Khione Node 4.0.0", "4.0.1", "- **One**.", "- Two."):
            self.assertIn(words, self.words(page))
        self.assertEqual(page.buttons, (("Update Now", "update"), ("Close", "close")))

    def test_without_internet(self):
        self.found = ku.Unreachable("Khione couldn't reach GitHub.")
        updates = self.opened()
        page = updates.page()
        self.assertEqual(page.title, "Couldn't look for updates")
        self.assertIn("couldn't reach GitHub", self.words(page))
        self.found = NEW
        self.press(updates, "Try Again")
        self.assertEqual(updates.page().title, "Khione 4.0.2 is out")

    def test_an_error_nobody_thought_of_is_shown_and_not_waited_on(self):
        self.found = KeyError("version")
        updates = self.opened()
        self.assertIsNone(updates.progress())
        self.assertEqual(updates.page().title, "Couldn't look for updates")

    def test_on_a_khione_from_before(self):
        self.release = None
        updates = self.opened()
        self.assertEqual(updates.page().title, "This Khione doesn't know its version")
        self.press(updates, "Open the Release Page")
        self.assertIn("releases/latest", self.ran[0]["open"])


class AnUpdate(Computer):
    def setUp(self):
        super().setUp()
        self.found = NEW
        self.updates = self.opened()

    def go(self, status):
        """The update gets this far."""
        self.status = status
        if self.updates.poll():
            self.updates.look()
        return self.updates.page()

    def test_from_the_button_to_the_end(self):
        self.press(self.updates, "Update Now")
        self.assertEqual(self.commands, [["pkexec", "/usr/local/bin/khione-update", "start"]])
        self.assertEqual(self.updates.progress()[0], None)
        page = self.go({"state": "running", "began": 4, "version": None, "steps": ["Looking for the update"], "step": 0, "part": 0})
        self.assertEqual((page.title, self.updates.busy), ("Updating Khione", ""))
        self.assertEqual([label for label, _ in page.buttons], ["Close"])
        page = self.go(RUNNING)
        self.assertEqual(page.title, "Updating to Khione 4.0.2")
        self.assertIn("carries on if you close", self.words(page))
        self.assertEqual(self.updates.progress(), (0.5, "Step 3 of 3: installing Khione 4.0.2 (installing Immich)"))
        self.release["VERSION"], self.found = "4.0.2", None
        page = self.go(DONE)
        self.assertEqual(page.title, "Khione 4.0.2 is installed")
        self.assertIn("/etc/greetd/config.toml", self.words(page))
        self.assertIn("/usr/local/bin/khione-hub", self.words(page))
        self.assertEqual([label for label, _ in page.buttons], ["Close", "Undo the Update"])
        self.assertIsNone(self.updates.progress())

    def test_one_thats_over_before_it_was_seen(self):
        self.press(self.updates, "Update Now")
        page = self.go({"state": "failed", "began": 4, "version": None, "why": "GitHub has a bad day.", "undo": None})
        self.assertEqual((page.title, self.updates.busy), ("Khione 4.0.2 is out", ""))
        self.assertIn("GitHub has a bad day.", self.words(page))
        self.assertEqual(page.buttons[0], ("Try Again", "update"))

    def test_no_password(self):
        self.answer.returncode = 126
        self.press(self.updates, "Update Now")
        page = self.updates.page()
        self.assertIn("it needs your password", self.words(page))
        self.assertEqual(page.buttons[0], ("Update Now", "update"))

    def test_it_couldnt_start(self):
        self.answer.returncode, self.answer.stderr = 1, "Khione is already being updated.\n"
        self.press(self.updates, "Update Now")
        self.assertIn("already being updated", self.words(self.updates.page()))

    def test_one_that_fails_can_be_tried_again_or_undone(self):
        self.go(RUNNING)
        page = self.go(RUNNING | {"state": "failed", "why": "It stopped at “Installing Immich”."})
        self.assertIn("It stopped at", self.words(page))
        self.assertEqual([label for label, _ in page.buttons], ["Try Again", "Show Details", "Undo What It Did", "Close"])
        self.press(self.updates, "Show Details")
        self.assertIn("/var/log/khione/x.log", self.ran[0]["run"])
        # Also when the window is opened later, and without internet.
        self.found = ku.Unreachable("No internet.")
        page = self.opened().page()
        self.assertEqual(page.buttons[0], ("Try Again", "update"))

    def test_one_that_was_cut_off(self):
        self.status = RUNNING | {"state": "stopped"}
        page = self.opened().page()
        self.assertIn("The computer went off", self.words(page))

    def test_archs_news(self):
        self.go(RUNNING)
        page = self.go(RUNNING | {"state": "news", "news": ["Grub needs a hand"]})
        self.assertEqual(page.title, "Arch has news to read first")
        self.assertIn("- Grub needs a hand", self.words(page))
        self.press(self.updates, "Read the News")
        self.assertEqual(self.ran, [{"open": "https://archlinux.org/news/"}])
        self.press(self.updates, "I've Read It, Go On")
        self.assertEqual(self.commands[-1][-2:], ["start", "--news-read"])

    def test_restarting(self):
        self.release["VERSION"], self.found = "4.0.2", None
        page = self.go(DONE | {"ended": time.time(), "restart": ["there's a new kernel"]})
        self.assertIn("there's a new kernel", self.words(page))
        self.assertEqual(page.buttons[0], ("Restart Now", "restart"))
        # Once the computer has restarted that's no longer so.
        self.status["ended"] = 5
        self.assertNotIn("Restart Now", dict(self.opened().page().buttons))

    def test_what_it_did_is_there_when_its_opened_later(self):
        self.release["VERSION"], self.found, self.status = "4.0.2", None, DONE
        page = self.opened().page()
        self.assertEqual(page.title, "You have the newest Khione")
        self.assertIn("/etc/greetd/config.toml", self.words(page))

    def test_an_old_failure_isnt_mentioned_once_its_installed_after_all(self):
        self.release["VERSION"], self.found = "4.0.2", None
        self.status = RUNNING | {"state": "failed", "why": "It broke."}
        page = self.opened().page()
        self.assertEqual(page.title, "You have the newest Khione")
        self.assertNotIn("It broke.", self.words(page))

    def test_comparing_what_was_kept(self):
        self.release["VERSION"], self.found, self.status = "4.0.2", None, DONE
        rows = [each for each in self.opened().page().parts if each[0] == "file"]
        self.assertEqual([each[3][-2:] for each in rows], [
            ["/etc/greetd/config.toml", "/var/lib/khione/new-settings/etc/greetd/config.toml"],
            ["/var/lib/khione/your-changes/usr/local/bin/khione-hub", "/usr/local/bin/khione-hub"]])

    def test_undoing_asks_first(self):
        self.release["VERSION"], self.found = "4.0.2", None
        self.go(DONE)
        self.press(self.updates, "Undo the Update")
        self.assertEqual((self.updates.page().title, self.commands), ("Undo the last update?", []))
        self.press(self.updates, "Back")
        self.assertEqual(self.updates.page().title, "Khione 4.0.2 is installed")
        self.press(self.updates, "Undo the Update")
        self.press(self.updates, "Undo It")
        self.assertEqual(self.commands[-1][-2:], ["start", "undo"])
        undoing = {"state": "running", "undoing": True, "began": 6, "version": "4.0.0", "from": "4.0.2",
                   "steps": ["Putting everything back as it was", "Restarting what changed"], "step": 0, "part": 0, "log": "/x"}
        self.assertEqual(self.go(undoing).title, "Going back to Khione 4.0.0")
        page = self.go(undoing | {"state": "failed", "why": "No."})
        self.assertEqual((page.title, page.buttons[0]), ("Undoing the update didn't work", ("Try Again", "undo")))
        self.release["VERSION"] = "4.0.0"
        page = self.go(undoing | {"state": "undone", "began": 7})
        self.assertEqual(self.words(page), "This is Khione 4.0.0 again\nThere's nothing else you need to do.")

    def test_one_started_somewhere_else_shows_too(self):
        self.assertEqual(self.go(RUNNING).title, "Updating to Khione 4.0.2")


class Markup(unittest.TestCase):
    def test_what_gtk_gets(self):
        self.assertEqual(window.as_markup("- **New** & `x`\n- [a](https://b.c/d)"),
                         '•  <b>New</b> &amp; <tt>x</tt>\n•  <a href="https://b.c/d">a</a>')
        self.assertEqual(window.as_markup("<b>[x](javascript:y)"), "&lt;b&gt;[x](javascript:y)")


@unittest.skipUnless(PySide6, "PySide6 isn't installed")
class OnPlasma(Computer):
    def test_it_goes_from_page_to_page(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QPushButton
        import khione_ui
        app = QApplication.instance() or QApplication([])
        self.found, seen, failed = NEW, [], []

        def shown():
            top = next(each for each in app.topLevelWidgets() if each.isVisible())
            return (top, [label.text() for label in top.findChildren(QLabel) if label.isVisible()],
                    {button.text().replace("&", ""): button for button in top.findChildren(QPushButton) if button.isVisible()},
                    top.findChild(QProgressBar))

        def update():
            top, texts, buttons, bar = shown()
            seen.append(("Khione 4.0.2 is out" in texts, "- **One**." in texts, bar.isVisible(), sorted(buttons)))
            with self.command:
                buttons["Update Now"].click()
                deadline = time.monotonic() + 5
                while not self.commands and time.monotonic() < deadline:
                    time.sleep(0.01)
            self.status = RUNNING

        def going():
            top, texts, buttons, bar = shown()
            seen.append(("Updating to Khione 4.0.2" in texts, bar.isVisible(), bar.value(), sorted(buttons)))
            self.status, self.found = DONE, None
            self.release["VERSION"] = "4.0.2"

        def done():
            top, texts, buttons, bar = shown()
            seen.append(("Khione 4.0.2 is installed" in texts, "/etc/greetd/config.toml" in texts, bar.isVisible(), "Compare" in buttons))
            buttons["Close"].click()
            seen.append(top.isVisible())

        def carefully(step):
            def run():
                try:
                    step()
                except BaseException as wrong:
                    failed.append(wrong)
                    app.closeAllWindows()
            return run

        with mock.patch.object(khione_ui, "application", lambda *_: app), mock.patch.object(window, "EVERY", 20):
            for after, step in ((400, update), (900, going), (1400, done)):
                QTimer.singleShot(after, carefully(step))
            window.qt_window(window.Updates())
        if failed:
            raise failed[0]
        self.assertEqual(seen, [(True, True, False, ["Close", "Update Now"]), (True, True, 500, ["Close", "Show Details"]),
                                (True, True, False, True), False])


# The same on GTK, which draws itself for a web browser that isn't there.
GTK = """
import importlib.machinery, importlib.util, json, sys
sys.dont_write_bytecode = True
program, library, more = sys.argv[1:]
sys.path[:0] = [library, more]
import khione_launch, khione_update as ku
import gi
gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk
loader = importlib.machinery.SourceFileLoader("window", program)
window = importlib.util.module_from_spec(importlib.util.spec_from_loader("window", loader))
loader.exec_module(window)
window.EVERY = 20
data = json.load(sys.stdin)
now = {"release": data["release"], "status": {}, "new": data["new"]}
ku.read_release, ku.read_status, ku.look = lambda: now["release"], lambda: dict(now["status"]), lambda: now["new"]
commands, seen = [], []

class Done:
    returncode, stderr = 0, ""

window.subprocess = type("subprocess", (), {"run": lambda argv, **_: commands.append(argv) or Done, "DEVNULL": None})

def inside(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from inside(child)
        child = child.get_next_sibling()

def look():
    top, = Gtk.Window.list_toplevels()
    shown = [widget for widget in inside(top) if widget.get_mapped()]
    seen.append({"text": [widget.get_text() for widget in shown if isinstance(widget, Gtk.Label)],
                 "buttons": [widget.get_label() for widget in shown if isinstance(widget, Gtk.Button) and widget.get_label()],
                 "bar": [widget.get_fraction() for widget in shown if isinstance(widget, Gtk.ProgressBar)]})
    return top, {widget.get_label(): widget for widget in shown if isinstance(widget, Gtk.Button)}

def update():
    look()[1]["Update Now"].emit("clicked")
    GLib.timeout_add(400, going)
    now["status"] = data["running"]

def going():
    look()
    GLib.timeout_add(400, done)
    now.update(status=data["done"], new=None, release=data["release"] | {"VERSION": "4.0.2"})

def done():
    look()[1]["Close"].emit("clicked")

GLib.timeout_add(1200, update)
code = window.gtk_window(window.Updates())
print(json.dumps({"seen": seen, "commands": commands}))
sys.exit(code)
"""


def on_xfce(script, *files, about):
    """What script printed, with a screen of its own. It's told about on standard input."""
    with tempfile.TemporaryDirectory() as run, socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
        free.close()
        screen = subprocess.Popen([BROADWAY, "--address=127.0.0.1", f"--port={port}", ":8"], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin", "XDG_RUNTIME_DIR": run})
        try:
            until = time.monotonic() + 10
            while not (Path(run) / "broadway9.socket").exists() and time.monotonic() < until:
                time.sleep(0.05)
            return subprocess.run([sys.executable, "-I", "-c", script, *files], input=json.dumps(about), capture_output=True, text=True,
                                  timeout=60, env={"PATH": "/usr/bin", "XDG_RUNTIME_DIR": run, "HOME": run, "GDK_BACKEND": "broadway",
                                                   "BROADWAY_DISPLAY": ":8", "GSETTINGS_BACKEND": "memory",
                                                   "DBUS_SESSION_BUS_ADDRESS": "disabled:", "LANG": "C.UTF-8"})
        finally:
            screen.terminate()
            screen.wait()


@unittest.skipUnless(BROADWAY, "GTK 4 and libadwaita aren't installed")
class OnXfce(unittest.TestCase):
    def test_it_goes_from_page_to_page(self):
        done = on_xfce(GTK, COMMON / "updates/khione-updates", COMMON / "ui", COMMON / "updates",
                       about={"release": NODE, "new": NEW, "running": RUNNING, "done": DONE})
        self.assertEqual(done.returncode, 0, done.stderr)
        found = json.loads(done.stdout)
        self.assertEqual(found["commands"], [["pkexec", "/usr/local/bin/khione-update", "start"]])
        first, going, last = found["seen"]
        self.assertIn("Khione 4.0.2 is out", first["text"])
        self.assertIn("•  One.", first["text"])
        self.assertEqual((first["buttons"], first["bar"]), (["Close", "Update Now"], []))
        self.assertIn("Updating to Khione 4.0.2", going["text"])
        self.assertEqual(going["bar"], [0.5])
        self.assertIn("Khione 4.0.2 is installed", last["text"])
        self.assertIn("/etc/greetd/config.toml", last["text"])
        self.assertIn("Compare", last["buttons"])


if __name__ == "__main__":
    unittest.main()
