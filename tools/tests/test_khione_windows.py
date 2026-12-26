"""Khione's windows, used without a screen: the setup window with a tool that asks every kind of
question, the theme picker with a stand-in switcher, and Khione Node's dashboard page.

    python3 -I tools/tests/test_khione_windows.py -v
"""
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
PAYLOAD = REPO / "payload"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
try:
    from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton
except ImportError:
    raise SystemExit("OK: skipped, PySide6 isn't installed")


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(PAYLOAD / path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    return module


load("common/ui/khione_ui.py", "khione_ui")
setup = load("editions/server/lib/khione-setup-window", "setup_window")
themes = load("common/theme-switcher/khione-theme-window", "theme_window")
dashboard = load("editions/node/dashboard/khione-set-dashboard-url", "dashboard_window")
app = QApplication([])

TOOL = f"""#!/usr/bin/python3 -I
import json, os, sys
os.geteuid = lambda: 0
sys.path.insert(0, {str(PAYLOAD / 'editions/server/lib')!r})
import khione_setup as ks
ABOUT = {{"title": "Try", "icon": "x", "root": ROOT, "intro": "Tries it.", "needs": ["Nothing"], "steps": ["Ask", "End"]}}
def set_up():
    ks.step(1, ABOUT["steps"])
    got = []
    while True:
        name, password = ks.ask_form(ks.text("Name"), ks.secret("Password"))
        if password == "right":
            break
        ks.say("That password is wrong.")
    got += [name, ks.ask_yes("Sure?"), ks.ask_one("Which one?", ["a", "b"]), ks.ask_many("Which ones?", ["c", "d", "e"], [1]),
            ks.ask_folder("Which folder?", ["/usr"], "/usr", "None of them")]
    if got[2] == 0:
        raise ks.Stop("It broke.")
    ks.wait_for_you("you're ready")
    ks.step(2, ABOUT["steps"])
    ks.finish("All done")
    ks.copyable("Answers", json.dumps(got))
    return 0
sys.exit(ks.main(ABOUT, set_up))
"""


class Windows(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def until(self, ready, what="it"):
        end = time.monotonic() + 15
        while not ready():
            shown = [self.texts(w) for w in app.topLevelWidgets() if w.isVisible()]
            self.assertLess(time.monotonic(), end, f"waited too long for {what}: {shown}")
            app.processEvents()
            time.sleep(0.005)

    def buttons(self, window):
        app.processEvents()  # new widgets show once the window has caught up
        return {b.text().replace("&", ""): b for b in window.findChildren(QPushButton) if b.isVisibleTo(window)}

    def press(self, window, name):
        self.until(lambda: name in self.buttons(window), f"the {name} button")
        button = self.buttons(window)[name]
        self.assertTrue(button.isEnabled(), name)
        button.click()

    def texts(self, window):
        app.processEvents()
        return " ".join(label.text() for label in window.findChildren(QLabel) if label.isVisibleTo(window))

    def script(self, name, text):
        path = self.tmp / name
        path.write_text(text)
        path.chmod(0o755)
        return str(path)


class SetupWindow(Windows):
    def open(self, root=False, as_root='#!/bin/sh\nexec "$@"\n'):
        self.script("try", TOOL.replace("ROOT", str(root)))
        for name, value in (("TOOLS", str(self.tmp)), ("AS_ROOT", self.script("as-root", as_root))):
            patch = mock.patch.object(setup, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        window = setup.Window("try")
        window.show()
        self.addCleanup(window.deleteLater)
        return window

    def fill(self, window, *texts):
        self.until(lambda: self.boxes(window), "the form")
        for box, text in zip(self.boxes(window), texts):
            box.setText(text)

    def boxes(self, window):
        return [box for box in window.findChildren(QLineEdit) if box.isVisibleTo(window)]

    def choose(self, window, kind, name):
        self.until(lambda: any(c.text() == name and c.isVisibleTo(window) for c in window.findChildren(kind)), name)
        next(c for c in window.findChildren(kind) if c.text() == name and c.isVisibleTo(window)).click()

    def to_the_choices(self, window):
        self.press(window, "Start")
        self.fill(window, "me", "wrong")
        self.press(window, "Continue")
        self.until(lambda: "That password is wrong." in self.texts(window), "the complaint")
        self.assertEqual([box.text() for box in self.boxes(window)], ["me", ""])  # typed text stays, passwords don't
        self.fill(window, "me", "right")
        self.press(window, "Continue")
        self.press(window, "No")

    def test_a_whole_run(self):
        window = self.open(root=True)
        self.to_the_choices(window)
        self.choose(window, QRadioButton, "b")
        self.press(window, "Continue")
        self.choose(window, QCheckBox, "e")
        self.press(window, "Continue")
        self.choose(window, QRadioButton, "Another folder")
        self.assertFalse(self.buttons(window)["Continue"].isEnabled(), "no folder typed yet")
        self.fill(window, str(self.tmp))
        self.press(window, "Continue")
        self.until(lambda: "Continue" in self.buttons(window) and "you're ready" in self.texts(window), "the wait")
        self.press(window, "Continue")
        self.until(lambda: window.process is None, "the end")
        self.assertIn("All done", self.texts(window))
        self.assertEqual(json.loads(self.boxes(window)[0].text()), ["me", False, 1, [1, 2], str(self.tmp)])
        self.press(window, "Close")
        self.assertFalse(window.isVisible())

    def test_a_problem_is_shown_and_can_be_tried_again(self):
        window = self.open()
        self.to_the_choices(window)
        for _ in range(3):  # a, then the ticked one, then the first folder
            self.press(window, "Continue")
            self.until(lambda: self.buttons(window).keys() & {"Continue", "Try Again"}, "the next question")
        self.until(lambda: window.process is None, "the end")
        self.assertIn("It broke.", self.texts(window))
        self.press(window, "Try Again")
        self.until(lambda: self.boxes(window), "the first question")
        self.close_halfway(window)

    def test_no_password_goes_back_to_the_start(self):
        window = self.open(root=True, as_root="#!/bin/sh\nexit 126\n")
        self.press(window, "Start")
        self.until(lambda: window.process is None, "the refusal")
        self.assertIn("Nothing was changed", self.texts(window))
        self.assertIn("Start", self.buttons(window))
        window.close()

    def close_halfway(self, window):
        process = window.process
        for answer, open_after in ((QMessageBox.StandardButton.No, True), (QMessageBox.StandardButton.Yes, False)):
            with mock.patch.object(QMessageBox, "question", return_value=answer):
                window.close()
            self.assertEqual(window.isVisible(), open_after)
        self.until(lambda: process.state() == process.ProcessState.NotRunning, "the tool to stop")
        self.assertEqual(process.exitCode(), 130)


class ThemeWindow(Windows):
    def setUp(self):
        super().setUp()
        self.colours = "Miku"
        for name, value in (("THEMES", str(PAYLOAD / "common/theme-switcher/theme-profiles.json")),
                            ("WALLPAPERS", str(self.tmp)), ("colours_in_use", lambda: self.colours),
                            ("SWITCHER", self.script("switcher", '#!/bin/sh\necho ":: Working on $2"\n'
                                                     f'while [ ! -e "{self.tmp}/go" ]; do sleep .02; done\n'
                                                     '[ "$2" = desktop ] || { echo "konsave is missing"; exit 1; }\n'))):
            patch = mock.patch.object(themes, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.window = themes.Window()
        self.window.show()
        self.addCleanup(self.window.deleteLater)

    def choices(self):
        app.processEvents()
        return [b for b in self.window.findChildren(QPushButton) if b.isVisibleTo(self.window)]

    def names(self):
        return [b.text().replace("&", "") for b in self.choices()]

    def use(self, number):
        self.assertTrue(self.choices()[number].isEnabled())
        self.choices()[number].click()

    def test_marks_the_theme_thats_on(self):
        self.assertEqual(self.names(), ["Use This Theme", "Apply Again", "Use This Theme"])

    def test_switching(self):
        self.use(0)
        self.until(lambda: "Working on desktop" in self.window.status.text(), "progress")
        self.assertEqual([b.isEnabled() for b in self.choices()], [False] * 3)
        self.window.close()
        self.assertTrue(self.window.isVisible(), "closing halfway would leave half of each theme")
        self.colours = "CatppuccinMocha"
        (self.tmp / "go").touch()
        self.until(lambda: self.window.process is None, "the end")
        self.assertIn("Khione Desktop is on", self.window.status.text())
        self.assertEqual(self.names(), ["Apply Again", "Use This Theme", "Use This Theme"])
        self.window.close()
        self.assertFalse(self.window.isVisible())

    def test_failing_says_why(self):
        (self.tmp / "go").touch()
        self.use(2)
        self.until(lambda: self.window.process is None, "the end")
        self.assertIn("konsave is missing", self.window.status.text())


class DashboardWindow(Windows):
    def test_save_then_turn_off(self):
        saved = self.tmp / "khione/dashboard-url"
        with mock.patch.object(dashboard, "SAVED", str(saved)):
            window = dashboard.Window()
            window.show()
            self.assertFalse(any(b.isEnabled() for b in self.buttons(window).values()))
            window.address.setText(" khione-svr.local:8123 ")
            self.press(window, "Save")
            self.assertEqual(saved.read_text(), "http://khione-svr.local:8123\n")
            again = dashboard.Window()
            self.assertEqual(again.address.text(), "http://khione-svr.local:8123")
            self.press(window, "Turn Off")
            self.assertFalse(saved.exists())
            self.assertIn("Turned off", self.texts(window))
            window.close()


if __name__ == "__main__":
    unittest.main()
