"""Khione Hub and Khione Welcome: every button they show leads to something the edition really has.

Each edition's windows, setup tools and menu entries are installed into a temporary folder with the
installer's own functions, then the two windows are opened there without a screen.

    python3 -I tools/tests/test_khione_hub.py -v
"""
import configparser
import importlib.machinery
import importlib.util
import json
import os
import re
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
PAYLOAD = REPO / "payload"
COMMON = PAYLOAD / "common/lib/common.sh"
EDITIONS = ("desktop", "server", "node", "ulw")
# Apps the buttons open that aren't Khione's, and the package each comes from.
OTHERS = {"feishin": "feishin", "org.jellyfin.JellyfinDesktop": "jellyfin-desktop",
          "com.bitwig.BitwigStudio": "bitwig-studio", "thunar": "thunar", "kitty": "kitty", "xfce-settings-manager": "xfce4", "octopi": "octopi"}

os.environ["QT_QPA_PLATFORM"] = "offscreen"
try:
    import PySide6
except ImportError:
    PySide6 = None


# Opens one of the windows Xfce gets, presses everything in it and tells what it saw. GTK draws
# itself for a web browser, which needs no screen, and nobody has to be looking.
GTK = """
import importlib.machinery, importlib.util, json, sys
program, folder, library = sys.argv[1:]
sys.dont_write_bytecode = True
sys.path.insert(0, library)
import khione_launch  # before the program finds one that's installed here
import gi
gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, GLib, Gtk
loader = importlib.machinery.SourceFileLoader("window", program)
window = importlib.util.module_from_spec(importlib.util.spec_from_loader("window", loader))
loader.exec_module(window)
seen = {"ran": []}
window.run = lambda tool: seen["ran"].append(tool["label"])
window.waiting = lambda: "99.0.0"
window.read_release = lambda: {"VERSION": "4.0.7", "EDITION": "ulw", "KHIONE_USER": "tester"}

def inside(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from inside(child)
        child = child.get_next_sibling()

def look(tries=iter(range(20))):
    shown = [widget for top in Gtk.Window.list_toplevels() for widget in inside(top) if widget.get_mapped()]
    seen["text"] = [widget.get_text() for widget in shown if isinstance(widget, Gtk.Label)]
    seen["pictures"] = [widget.get_height() for widget in shown if isinstance(widget, Gtk.Picture) and widget.get_paintable()]
    if (not shown or 0 in seen["pictures"]) and next(tries, None) is not None:
        return True  # it isn't drawn yet, so look again in a second
    top, = Gtk.Window.list_toplevels()
    for widget in shown:
        if isinstance(widget, Adw.ActionRow) and widget.get_activatable():
            widget.activate()
        elif isinstance(widget, Gtk.Button) and widget.get_label() and widget.get_sensitive():
            widget.emit("clicked")
    top.close()

GLib.timeout_add(1000, look)
with open(f"{folder}/welcome.json") as file:
    welcome = json.load(file)
code = window.gtk_window(folder, window.groups(folder) if "groups" in dir(window) else welcome)
print(json.dumps(seen))
sys.exit(code)
"""
try:
    import gi
    gi.require_version("Adw", "1")
    BROADWAY = shutil.which("gtk4-broadwayd")
except (ImportError, ValueError):
    BROADWAY = None


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(PAYLOAD / path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    return module


launch = load("common/ui/khione_launch.py", "khione_launch")
load("common/updates/khione_update.py", "khione_update")
if PySide6:
    load("common/ui/khione_ui.py", "khione_ui")
hub = load("common/hub/khione-hub", "hub")
welcome = load("common/welcome/khione-welcome", "welcome")

INSTALL = r"""
set -euo pipefail
# Everything the installer would put on the system goes under $ROOT instead.
source <(sed 's|/home/$arch_user|$ROOT/home/$arch_user|g' "$COMMON")
sudo() {
  if [[ "$1" == -u ]]; then shift 2; fi
  local a args=()
  for a in "$@"; do
    case "$a" in /usr/*|/etc/*) a="$ROOT$a" ;; esac
    args+=("$a")
  done
  case "${args[0]}" in pacman|env|systemctl) return 0 ;; esac
  command "${args[@]}"
}
export -f sudo
"""


def install(edition, root):
    """This edition's windows, tools and menu entries, installed under root."""
    folder = PAYLOAD / "editions" / edition
    script = [INSTALL, 'mkdir -p "$ROOT"/usr/local/bin "$ROOT"/usr/share/applications',
              f'install_window_library "{PAYLOAD}/common/ui"',
              f'configure_updates "{PAYLOAD}/common/updates"',
              f'install_welcome_and_hub tester "{PAYLOAD}/common" "{folder}/welcome"']
    if edition != "ulw":
        script.append(f'USER_ICONS="$ROOT/home/tester/.icons"; install_theme_switcher_required tester "{PAYLOAD}/editions" '
                      + " ".join(f'"{PAYLOAD}/{path}"' for path in (
                          "common/theme-switcher/theme-profiles.json", "common/theme-switcher/khione-theme-switcher.sh",
                          "editions", "common/theme-switcher/theme-metadata-tool.py")))
    if edition == "node":
        script.append(f'configure_dashboard_launcher tester "{folder}/dashboard"')
    if edition == "server":
        script.append(f'configure_setup_tools "{folder}/lib"')
        for call in re.findall(r'^ *(install_setup_tool "\$(?:.|\\\n)*?[^\\])$', COMMON.read_text(), re.M):
            name = re.match(r'install_setup_tool "\$(\w+)/?([\w-]*)"', call)
            for tool in folder.glob(f"*/{name[2] or 'khione-jellyfin-plugins'}"):
                script.append(call.replace(name[0], f'install_setup_tool "{tool}"'))
    if edition == "desktop":
        script.append(f'configure_setup_tools "{PAYLOAD}/editions/server/lib"; configure_pc_backup "{folder}/backup"')
        script.append(f'cd "{folder}/audio"; sudo install -m755 khione-plugins /usr/local/bin/; '
                      "sudo install -m644 khione-plugins*.desktop /usr/share/applications/")
    done = subprocess.run(["bash", "-c", "\n".join(script)], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "ROOT": str(root), "COMMON": str(COMMON)})
    assert done.returncode == 0, done.stdout + done.stderr
    packages = (folder / "mode.sh").read_text()
    for app, package in OTHERS.items():
        if re.search(rf"(?<![\w-]){package}(?![\w-])", packages):
            (root / f"usr/share/applications/{app}.desktop").write_text(f"[Desktop Entry]\nName={app}\nComment={app}\nIcon={app}\n")


def entries(root):
    for file in [*root.glob("usr/share/applications/*.desktop"),
                 *root.glob("home/tester/.local/share/applications/*.desktop")]:
        parsed = configparser.RawConfigParser()
        parsed.optionxform = str
        parsed.read(file)
        yield file.stem, parsed["Desktop Entry"]


class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.roots = {edition: Path(cls.tmp.name) / edition for edition in EDITIONS}
        for edition, root in cls.roots.items():
            root.mkdir()
            install(edition, root)

    def each(self):
        for edition, root in self.roots.items():
            with self.subTest(edition=edition), mock.patch.dict(os.environ, {
                    "XDG_DATA_DIRS": f"{root}/usr/share", "XDG_DATA_HOME": f"{root}/home/tester/.local/share"}):
                yield edition, root, root / "usr/local/share/khione/welcome"


class Buttons(Installed):
    def test_every_app_a_button_opens_is_there(self):
        for _, _, content in self.each():
            ids = [item for group in json.loads((content / "hub.json").read_text())
                   for item in group["tools"] if isinstance(item, str)]
            ids += [button["app"] for step in json.loads((content / "welcome.json").read_text())["steps"]
                    for button in step["buttons"] if "app" in button]
            for app in ids:
                self.assertIsNotNone(launch.entry(app), app)

    def test_the_hub_has_every_tool_khione_installs(self):
        for _, root, content in self.each():
            shown = {tool.get("app") for _, tools in hub.groups(content) for tool in tools}
            ours = {app for app, _ in entries(root) if app.startswith("khione")} - {"khione-hub"}
            self.assertEqual(ours - shown, set())

    def test_every_menu_entry_starts_something_installed(self):
        for _, root, _ in self.each():
            for _, entry in entries(root):
                if "Exec" in entry:
                    self.assertTrue(os.access(f"{root}{entry['Exec'].split()[0]}", os.X_OK), entry["Exec"])

    def test_setup_tools_open_in_their_window(self):
        tools = [entry["Exec"].split() for _, entry in entries(self.roots["server"]) if "setup-window" in entry.get("Exec", "")]
        self.assertEqual(len(tools), 6)
        for _, tool in tools:
            self.assertTrue(os.access(self.roots["server"] / "usr/local/bin" / tool, os.X_OK), tool)

    def test_jobs_are_ones_the_edition_has(self):
        units = {path.name for folder in ("editions/server", "editions/desktop", "common/theming-guards")
                 for path in (PAYLOAD / folder).rglob("*.service")}
        for edition, root, content in self.each():
            for _, tools in hub.groups(content):
                for tool in tools:
                    for key in ("label", "text", "icon"):
                        self.assertTrue(tool[key], tool)
                    job = tool.get("job", [])
                    if job[:1] == ["systemctl"]:
                        self.assertIn(job[-1], units)
                        self.assertIn("skipped", tool)
                    elif job[:1] == ["khione-pc-backup"]:
                        self.assertTrue(os.access(root / "usr/local/bin" / job[0], os.X_OK))
                    elif job:
                        shipped = job[2].replace("~/.local/", "")
                        self.assertTrue((PAYLOAD / "editions" / edition / "dotfiles/local" / shipped).exists())
                    self.assertFalse(job and edition == "ulw", "the GTK window doesn't show how a job went")

    def test_guides_have_a_page_for_each_heading(self):
        for edition, _, content in self.each():
            pages = welcome.guide(content)
            self.assertEqual(bool(pages), edition != "ulw")
            for title, text in pages:
                self.assertTrue(title and text)

    def test_every_edition_has_the_hubs_logo_in_its_own_colour(self):
        logos = {edition: (content / "hub.png").read_bytes() for edition, _, content in self.each()}
        self.assertEqual(len(set(logos.values())), len(EDITIONS))
        for logo in logos.values():
            self.assertEqual((logo[1:4], logo[16:24]), (b"PNG", (713).to_bytes(4, "big") + (172).to_bytes(4, "big")))

    @unittest.skipUnless(PySide6, "PySide6 isn't installed")
    def test_both_windows_open_with_all_their_buttons(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QLabel, QPushButton
        app = QApplication.instance() or QApplication([])
        seen = {}

        def look():
            window = next(w for w in app.topLevelWidgets() if w.isVisible())
            seen["buttons"] = [b.accessibleName() or b.text().replace("&", "")
                               for b in window.findChildren(QPushButton) if b.isEnabled()]
            seen["logo"] = [label.pixmap().height() for label in window.findChildren(QLabel) if label.accessibleName() == "Khione Hub"]
            window.close()

        import khione_ui
        for edition, _, content in self.each():
            if edition == "ulw":
                continue
            with mock.patch.object(khione_ui, "application", lambda *_: app):
                QTimer.singleShot(0, look)
                hub.qt_window(content, hub.groups(content))
                self.assertEqual(seen["logo"], [64])
                for _, tools in hub.groups(content):
                    for tool in tools:
                        self.assertIn(tool["label"], seen["buttons"])
                steps = json.loads((content / "welcome.json").read_text())
                QTimer.singleShot(0, look)
                welcome.qt_window(content, steps)
                for step in steps["steps"]:
                    for button in step["buttons"]:
                        self.assertIn(button["label"], seen["buttons"])


    @unittest.skipUnless(PySide6, "PySide6 isn't installed")
    def test_which_version_this_is_stands_beside_the_logo(self):
        import khione_ui
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QLabel
        app = QApplication.instance() or QApplication([])
        content = self.roots["node"] / "usr/local/share/khione/welcome"

        def look():
            window = next(w for w in app.topLevelWidgets() if w.isVisible())
            labels = {label.accessibleName() or label.text(): label for label in window.findChildren(QLabel)}
            logo = labels["Khione Hub"]
            picture = logo.pixmap().deviceIndependentSize().width()
            off = logo.mapTo(window, logo.rect().center()).x() - window.width() / 2
            version = labels.get("v4.0.7")
            gap = version and version.mapTo(window, version.rect().topLeft()).x() - (window.width() + picture) / 2
            seen.append((round(off), gap))
            window.close()

        seen = []
        for release in ({"VERSION": "4.0.7", "EDITION": "node", "KHIONE_USER": "tester"}, None):
            with mock.patch.object(khione_ui, "application", lambda *_: app), mock.patch.object(hub, "read_release", lambda release=release: release):
                QTimer.singleShot(200, look)
                hub.qt_window(content, hub.groups(content))
        (off, gap), (off_without, nothing) = seen
        self.assertLessEqual(max(abs(off), abs(off_without)), 2)
        self.assertTrue(0 <= gap < 30, gap)
        self.assertIsNone(nothing)

    @unittest.skipUnless(PySide6, "PySide6 isn't installed")
    def test_a_new_version_is_at_the_top(self):
        import khione_ui
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QLabel, QPushButton
        app = QApplication.instance() or QApplication([])
        seen, ran = [], []

        def look():
            window = next(w for w in app.topLevelWidgets() if w.isVisible())
            seen.append("Khione 99.0.0 is out" in [label.text() for label in window.findChildren(QLabel)])
            for button in window.findChildren(QPushButton):
                if button.text().replace("&", "") == "See What's New":
                    button.click()
            window.close()

        for version in ("99.0.0", None):
            with mock.patch.object(khione_ui, "application", lambda *_: app), mock.patch.object(hub, "waiting", lambda version=version: version), \
                    mock.patch.object(hub, "run", ran.append):
                QTimer.singleShot(0, look)
                hub.qt_window("", [("Do it now", [{"label": "Try", "text": "Tries.", "icon": "x", "run": ["true"]}])])
        self.assertEqual((seen, [tool["app"] for tool in ran]), ([True, False], ["khione-updates"]))

    @unittest.skipUnless(PySide6, "PySide6 isn't installed")
    def test_a_job_shows_how_it_went_and_can_run_again(self):
        import khione_ui
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QLabel, QPushButton
        app = QApplication.instance() or QApplication([])
        tool = {"label": "Back Up Now", "text": "Sends a backup.", "icon": "document-send", "job": ["true"]}
        seen = []

        def look(window, button, tries=200):
            texts = [label.text() for label in window.findChildren(QLabel) if label.text().startswith("Back Up Now: ")]
            if texts and "working on it" not in texts[0]:
                why = next(b for b in window.findChildren(QPushButton) if b.text().replace("&", "") == "Show Why")
                seen.append((texts[0], button.isEnabled(), why.isVisible()))
                window.close()
            elif tries:
                QTimer.singleShot(20, lambda: look(window, button, tries - 1))
            else:
                window.close()

        def press():
            window = next(w for w in app.topLevelWidgets() if w.isVisible())
            button = next(b for b in window.findChildren(QPushButton) if b.accessibleName() == "Back Up Now")
            button.click()
            seen.append(button.isEnabled())
            look(window, button)

        for result in (("Done.", None), ("That didn't work.", ["kitty"])):
            with mock.patch.object(khione_ui, "application", lambda *_: app), \
                    mock.patch.object(hub, "do", return_value=result):
                QTimer.singleShot(0, press)
                hub.qt_window("", [("Do it now", [tool])])
        self.assertEqual(seen, [False, ("Back Up Now: done.", True, False),
                                False, ("Back Up Now: that didn't work.", True, True)])


class WhatTheButtonsRun(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_backing_up_is_skipped_until_its_set_up(self):
        script = (PAYLOAD / "editions/server/backup/khione-backup-run").read_text()
        for path in ("/etc/khione-backup", "/var/lib/khione-backup"):
            self.assertIn(path, script)
            script = script.replace(path, f"{self.tmp}{path}")
        self.assertIn("ExecCondition=/usr/local/bin/khione-backup-run --is-set-up\n",
                      (PAYLOAD / "editions/server/backup/khione-backup.service").read_text())

        def is_set_up():
            around = f"systemd-cat() {{ :; }}\nkhione-publish() {{ cat >{self.tmp}/$1.json; }}\n"
            return subprocess.run(["bash", "-c", around + script, "run", "--is-set-up"]).returncode
        self.assertEqual(is_set_up(), 1)
        self.assertIn('"configured": false', (self.tmp / "backup.json").read_text())
        (self.tmp / "etc/khione-backup").mkdir(parents=True)
        for name in ("repo.env", "restic-password"):
            (self.tmp / "etc/khione-backup" / name).touch()
        self.assertEqual(is_set_up(), 0)

    def test_the_wallpaper_only_replaces_yours_when_asked(self):
        log, image = self.tmp / "log", self.tmp / "rei.jpg"
        image.touch()
        for name, body in (("xrandr", "echo 'eDP-1 connected primary'"),
                           ("xfconf-query", 'case "$*" in *count) echo 1;; *-s*) echo "$*" >>"$LOG";; *) echo /mine.jpg;; esac')):
            (self.tmp / name).write_text(f"#!/bin/sh\n{body}\n")
            (self.tmp / name).chmod(0o755)
        script = (PAYLOAD / "editions/ulw/rootfs/usr/local/bin/rei-wallpaper").read_text()
        script = re.sub(r"^IMG=.*", f"IMG={image}", script, flags=re.M)
        for args, changed in (((), False), (("--everywhere",), True)):
            subprocess.run(["sh", "-c", script, "rei-wallpaper", *args], check=True,
                           env={"PATH": f"{self.tmp}:/usr/bin:/bin", "LOG": str(log)})
            self.assertEqual(log.exists(), changed)

    def test_steams_theme_is_kept_when_steam_hasnt_been_opened(self):
        theme = self.tmp / "theme"
        theme.mkdir()
        source = PAYLOAD / "editions/desktop/dotfiles/local/share/Steam/millennium/themes/khione-mocha/generate.py"
        (theme / "generate.py").write_text(source.read_text())
        (theme / "client.css").write_text("shipped")
        done = subprocess.run([sys.executable, "-I", str(theme / "generate.py"), "client"], capture_output=True, text=True,
                              env={"HOME": str(self.tmp), "PATH": "/usr/bin"})
        self.assertIn("Open it once first", done.stderr)
        self.assertEqual((theme / "client.css").read_text(), "shipped")


class Launch(unittest.TestCase):
    def test_commands(self):
        self.assertIsNone(launch.command({"app": "nothing-by-this-name"}))
        self.assertEqual(launch.command({"open": "http://localhost"}), ["xdg-open", "http://localhost"])
        self.assertEqual(launch.command({"job": ["python3", "~/x"]}), ["python3", os.path.expanduser("~/x")])

    def systemd(self, start, show="ConditionResult=yes\nResult=success\n", stderr=""):
        def run(argv, **_):
            out, code = (show, 0) if "show" in argv else ("", start)
            return subprocess.CompletedProcess(argv, code, out, stderr)
        with mock.patch.object(launch.subprocess, "run", run):
            return launch.do({"job": ["systemctl", "start", "khione-x.service"], "skipped": "Not set up."})

    def test_a_job_says_how_it_went(self):
        self.assertEqual(self.systemd(0), ("Done.", None))
        self.assertEqual(self.systemd(0, "Result=exec-condition\nConditionResult=no\n"), ("Not set up.", None))
        text, log = self.systemd(1, stderr="Job for khione-x.service failed")
        self.assertEqual((text, log[-1]), ("That didn't work.", "khione-x.service"))
        self.assertIn("password", self.systemd(1, stderr="Failed to start khione-x.service: Access denied")[0])

    def test_a_job_that_is_a_plain_command(self):
        self.assertEqual(launch.do({"job": ["true"]}), ("Done.", None))
        self.assertEqual(launch.do({"job": ["sh", "-c", "echo first; echo why >&2; exit 3"]}), ("That didn't work: why", None))


@unittest.skipUnless(BROADWAY, "GTK 4 and libadwaita aren't installed")
class OnXfce(Installed):
    def open(self, program):
        """What ULW's own copy of a window shows, and what pressing everything in it starts."""
        with tempfile.TemporaryDirectory() as run, socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
            free.close()
            screen = subprocess.Popen([BROADWAY, "--address=127.0.0.1", f"--port={port}", ":7"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      env={"PATH": "/usr/bin", "XDG_RUNTIME_DIR": run})
            try:
                until = time.monotonic() + 10
                while not (Path(run) / "broadway8.socket").exists() and time.monotonic() < until:
                    time.sleep(0.05)
                root = self.roots["ulw"]
                done = subprocess.run([sys.executable, "-I", "-c", GTK, root / f"usr/local/bin/{program}", root / "usr/local/share/khione/welcome",
                                       root / "usr/local/lib/khione"], capture_output=True, text=True, timeout=60,
                                      env={"PATH": "/usr/bin", "XDG_RUNTIME_DIR": run, "HOME": run, "GDK_BACKEND": "broadway", "BROADWAY_DISPLAY": ":7",
                                           "XDG_DATA_DIRS": f"{root}/usr/share:/usr/share", "XDG_DATA_HOME": f"{root}/home/tester/.local/share",
                                           "GSETTINGS_BACKEND": "memory", "DBUS_SESSION_BUS_ADDRESS": "disabled:", "LANG": "C.UTF-8"})
            finally:
                screen.terminate()
                screen.wait()
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_hub(self):
        seen = self.open("khione-hub")
        content = self.roots["ulw"] / "usr/local/share/khione/welcome"
        with mock.patch.dict(os.environ, {"XDG_DATA_DIRS": str(self.roots["ulw"] / "usr/share")}):
            tools = [tool for _, tools in hub.groups(content) for tool in tools]
        self.assertGreater(len(tools), 2)
        self.assertEqual(seen["ran"], ["See What's New", *(tool["label"] for tool in tools)])
        self.assertIn("Khione 99.0.0 is out", seen["text"])
        self.assertIn("v4.0.7", seen["text"])
        for tool in tools:
            self.assertIn(tool["text"], seen["text"])
        self.assertEqual(seen["pictures"], [64])

    def test_the_welcome(self):
        seen = self.open("khione-welcome")
        steps = json.loads((PAYLOAD / "editions/ulw/welcome/welcome.json").read_text())
        self.assertEqual(seen["ran"], [button["label"] for step in steps["steps"] for button in step["buttons"]])
        for text in (steps["title"], steps["intro"], *(step["text"] for step in steps["steps"])):
            self.assertIn(text, seen["text"])


class FirstLogin(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.autostart = self.home / "khione-welcome.desktop"
        self.autostart.write_text("[Desktop Entry]\n")
        self.opened = []
        for name, value in (("SHOWN", str(self.home / "state/welcome-shown")), ("AUTOSTART", str(self.autostart)),
                            ("CONTENT", str(PAYLOAD / "editions/node/welcome")),
                            ("qt_window", lambda *_: self.opened.append("qt") or 0),
                            ("gtk_window", lambda *_: self.opened.append("gtk") or 0)):
            patch = mock.patch.object(welcome, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def open(self, *args, desktop="KDE"):
        with mock.patch.object(sys, "argv", ["khione-welcome", *args]), \
                mock.patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": desktop}):
            self.assertEqual(welcome.main(), 0)
        return self.opened

    def test_opens_by_itself_once(self):
        self.assertEqual(self.open("--first-boot"), ["qt"])
        self.assertFalse(self.autostart.exists())
        self.assertEqual(self.open("--first-boot"), ["qt"])

    def test_opens_from_the_menu_any_time(self):
        self.open("--first-boot")
        self.assertEqual(self.open(), ["qt", "qt"])

    def test_xfce_gets_the_gtk_window(self):
        self.assertEqual(self.open(desktop="XFCE"), ["gtk"])


if __name__ == "__main__":
    unittest.main()
