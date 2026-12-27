"""The window: all four editions side by side, live, and a button for everything.

It only shows what's going on and starts things. The work happens in programs of its own,
which carry on when this is closed and are found again when it's opened.
"""
import subprocess
import sys
import threading
import time

from . import DATA, EDITIONS, PASSWORD, REPO, USER, Failed, commands, jobs
from .installs import missing
from .machine import Machine

sys.path.insert(0, str(REPO / "payload/common/ui"))
from khione_ui import application, card, column, heading, holding, icon, mute, paragraph, row, scrolling  # noqa: E402
from PySide6.QtCore import QObject, QRectF, QSize, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QPainter, QPainterPath, QPalette  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton, QDialog, QGridLayout, QLabel, QMenu, QMessageBox, QProgressBar, QPushButton, QSizePolicy, QToolButton,
    QWidget,
)

TITLE = "Khione Test Lab"


def state(edition):
    """Everything a tile shows, read from the files and sockets next to the machine."""
    job = jobs.busy(edition)
    installed = jobs.read(edition, "installed")
    copies = ("base",) if job.get("stage") == "Installing" else ("test",) if job.get("stage") == "Testing" else (
        "play", "installer")
    on = next((machine for machine in (Machine(edition, copy) for copy in copies) if machine.running()), None)
    return {"job": job, "installed": installed, "tests": jobs.read(edition, "tests"), "on": on,
            "problem": {} if job else jobs.read(edition, "problem")}


def summary(now, latest):
    """What to say about an edition: the text, and the name of an icon."""
    job, tests = now["job"], now["tests"]
    if job:
        text, stage = job.get("text", ""), job["stage"]
        text = text if text.startswith(stage) else f"{stage}: {text}" if text else stage
        return f"{text}…", ""
    if now["problem"]:
        return now["problem"]["text"], "dialog-error"
    if not now["installed"]:
        return "Not built yet", ""
    old = " Khione has changed since." if now["installed"]["commit"] != latest else ""
    results = tests.get("results", [])
    if not results or not tests.get("done"):
        return f"Installed, not tested.{old}", ""
    failed = sum(not result["ok"] for result in results)
    if failed:
        return f"{failed} of {len(results)} tests failed.{old}", "dialog-warning"
    return f"All {len(results)} tests passed.{old}", "dialog-ok-apply"


def progress(job, now=None):
    """0 to 100, or None when there's no telling."""
    if not job.get("expected"):
        return None
    return min(97, int(100 * ((now or time.time()) - job["began"]) / job["expected"]))


class Watcher(QObject):
    """Looks at every machine once a second, away from the window so it never waits."""
    seen = Signal(str, object, object)

    def start(self):
        for edition in EDITIONS:
            threading.Thread(target=self.watch, args=(edition,), daemon=True).start()

    def watch(self, edition):
        while True:
            now, picture = {}, None
            try:
                now = state(edition)
                if now["on"]:
                    width, height, pixels = now["on"].picture()
                    picture = QImage(pixels, width, height, width * 4, QImage.Format.Format_RGB32).copy()
            except (Failed, OSError, ValueError):
                pass  # it was just closing
            if now:
                self.seen.emit(edition, now, picture)
            time.sleep(1)


class Screen(QAbstractButton):
    """A machine's screen. Click it to use the machine."""

    def __init__(self, edition):
        super().__init__()
        self.setAccessibleName(f"Open {EDITIONS[edition]}")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumSize(320, 180)
        self.last = DATA / edition / "last.png"
        self.picture, self.live, self.words = QImage(str(self.last)), False, ""

    def sizeHint(self):
        return QSize(480, 270)

    def heightForWidth(self, width):
        return width * 9 // 16

    def show_picture(self, picture, words):
        self.live, self.words = picture is not None, words
        if picture:
            self.picture = picture
        self.update()

    def keep(self):
        """Remembers the picture for when the machine is off."""
        if self.live:
            self.picture.scaledToWidth(960, Qt.TransformationMode.SmoothTransformation).save(str(self.last))

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(self.rect())
        if area.width() * 9 > area.height() * 16:
            area.setWidth(area.height() * 16 / 9)
        else:
            area.setHeight(area.width() * 9 / 16)
        area.moveCenter(QRectF(self.rect()).center())
        shape = QPainterPath()
        shape.addRoundedRect(area, 6, 6)
        painter.setClipPath(shape)
        painter.fillRect(area, QColor("#11111b"))
        if not self.picture.isNull():
            ratio = self.devicePixelRatioF()
            size = (area.size() * ratio).toSize()
            picture = self.picture.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation)
            picture.setDevicePixelRatio(ratio)
            shown = QRectF(0, 0, picture.width() / ratio, picture.height() / ratio)
            shown.moveCenter(area.center())
            painter.drawImage(shown, picture)
        if self.words:
            if not self.picture.isNull():
                painter.fillRect(area, QColor(17, 17, 27, 170))
            painter.setPen(QColor("#cdd6f4"))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, self.words)
        painter.setClipping(False)
        if self.hasFocus() or self.underMouse():
            painter.setPen(self.palette().color(QPalette.ColorRole.Highlight))
            painter.drawPath(shape)


class Tile(QWidget):
    def __init__(self, edition, lab):
        super().__init__()
        self.edition, self.lab, self.now = edition, lab, {}
        self.screen = Screen(edition)
        self.screen.clicked.connect(self.use)
        self.sign, self.says = QLabel(), paragraph("")
        self.says.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(6)
        self.build, self.test, self.results, self.stop = (
            QPushButton("Build"), QPushButton("Test"), QPushButton("Results"), QPushButton("Stop"))
        self.build.setToolTip("Builds the ISO from the last commit and installs it")
        self.test.setToolTip("Tries out its features on a fresh copy, so yours stays as it is")
        self.build.clicked.connect(self.rebuild)
        self.test.clicked.connect(lambda: lab.start("test", edition))
        self.results.clicked.connect(lambda: Results(edition, self).exec())
        self.stop.clicked.connect(lambda: jobs.cancel(edition))
        self.more = QToolButton()
        self.more.setText("More")
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.more)
        self.off = menu.addAction(QIcon.fromTheme("system-shutdown"), "Turn Off", self.turn_off)
        self.fresh = menu.addAction(QIcon.fromTheme("view-refresh"), "Start Fresh", self.start_fresh)
        menu.addAction(QIcon.fromTheme("media-optical"), "Try the Installer Yourself",
                       lambda: lab.start("installer", edition))
        menu.addAction(QIcon.fromTheme("folder-open"), "Show Logs and Files",
                       lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA / edition))))
        self.more.setMenu(menu)
        line = row(self.sign, self.says)
        line.setStretch(1, 1)
        line.setSpacing(6)
        name = heading(EDITIONS[edition], 1.15)
        buttons = row(name, self.results, self.build, self.test, self.stop, self.more)
        buttons.setStretch(0, 1)
        buttons.setSpacing(8)
        inside = column(self.screen, self.bar, buttons, line, spacing=8)
        inside.setStretch(0, 1)
        self.setLayout(row(card(inside)))

    def update_from(self, now, picture):
        self.now = now
        job, installed, on = now["job"], bool(now["installed"]), now["on"]
        text, picture_name = summary(now, self.lab.latest)
        if self.lab.starting(self.edition) and not job:
            text, picture_name = "Starting…", ""
        self.says.setText(text)
        self.sign.setVisible(bool(picture_name))
        if picture_name:
            self.sign.setPixmap(QIcon.fromTheme(picture_name).pixmap(16, 16))
        done = progress(job) if job else None
        self.bar.setVisible(bool(job))
        self.bar.setRange(0, 0 if done is None else 100)
        self.bar.setValue(done or 0)
        words = "" if picture else "" if job else "Click to start it" if installed else "Click to build it"
        self.screen.show_picture(picture, words)
        idle = not job and not self.lab.starting(self.edition)
        self.build.setVisible(idle)
        self.build.setText("Build Again" if installed else "Build")
        self.test.setVisible(idle and installed)
        self.results.setVisible(idle and bool(now["tests"].get("results")))
        self.stop.setVisible(not idle)
        self.more.setEnabled(idle)
        self.off.setEnabled(bool(on))
        self.fresh.setEnabled(installed)

    def use(self):
        on, job = self.now.get("on"), self.now.get("job")
        if on:
            commands.view(on)
        elif job or self.lab.starting(self.edition):
            pass
        elif self.now.get("installed"):
            self.lab.start("open", self.edition)
        else:
            self.lab.start("build", self.edition)

    def rebuild(self):
        if self.now.get("installed") and not sure(
                self, f"Build {EDITIONS[self.edition]} again?",
                "This installs it from scratch. Whatever you did in the current one is lost.", "Build Again"):
            return
        self.lab.start("build", self.edition)

    def start_fresh(self):
        if sure(self, f"Start {EDITIONS[self.edition]} fresh?",
                "It goes back to the moment before its first start. Whatever you did in it is lost.", "Start Fresh"):
            self.lab.start("fresh", self.edition)

    def turn_off(self):
        if self.now.get("on"):
            threading.Thread(target=self.now["on"].stop, daemon=True).start()


class Results(QDialog):
    """What passed and what didn't, the problems first."""

    def __init__(self, edition, parent):
        super().__init__(parent)
        self.setWindowTitle(f"{EDITIONS[edition]}: test results")
        tests = jobs.read(edition, "tests")
        results = tests.get("results", [])
        problems = [result for result in results if not result["ok"]]
        when = time.strftime("%d %B, %H:%M", time.localtime(tests.get("when", 0)))
        parts = [heading(f"{len(results) - len(problems)} of {len(results)} passed"), mute(paragraph(f"Tested {when}."))]
        for result in problems:
            words = column(heading(result["text"], 1), paragraph(result["detail"]), mute(paragraph(result["stage"])), spacing=4)
            line = row(icon("dialog-warning", 22), words)
            line.setSpacing(12)
            line.setStretch(1, 1)
            line.setAlignment(line.itemAt(0).widget(), Qt.AlignmentFlag.AlignTop)
            picture = DATA / edition / (result.get("picture") or "none")
            if picture.is_file():
                see = QPushButton("See the Screen")
                see.clicked.connect(lambda _, file=picture: QDesktopServices.openUrl(QUrl.fromLocalFile(str(file))))
                line.addWidget(see, alignment=Qt.AlignmentFlag.AlignTop)
            parts.append(card(line))
        stage = None
        for result in results:
            if not result["ok"]:
                continue
            if result["stage"] != stage:
                stage = result["stage"]
                parts.append(heading(stage, 1.1))
            detail = f" ({result['detail']})" if result["detail"] else ""
            line = row(icon("dialog-ok-apply"), paragraph(result["text"] + detail))
            line.setSpacing(8)
            line.setStretch(1, 1)
            parts.append(line)
        inside = column(*parts, None, spacing=8)
        inside.setContentsMargins(4, 4, 16, 4)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        outside = column(scrolling(holding(inside)), row(None, close))
        outside.setContentsMargins(16, 16, 16, 16)
        self.setLayout(outside)
        self.resize(760, 640)


def sure(parent, question, text, button):
    box = QMessageBox(QMessageBox.Icon.Question, TITLE, question, parent=parent)
    box.setInformativeText(text)
    yes = box.addButton(button, QMessageBox.ButtonRole.AcceptRole)
    box.addButton(QMessageBox.StandardButton.Cancel)
    box.exec()
    return box.clickedButton() is yes


class Lab(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(TITLE)
        self.setWindowIcon(QIcon.fromTheme("computer"))
        self.started, self.latest = {}, jobs.latest()
        self.tiles = {edition: Tile(edition, self) for edition in EDITIONS}
        grid = QGridLayout()
        grid.setSpacing(12)
        for place, tile in enumerate(self.tiles.values()):
            grid.addWidget(tile, place // 2, place % 2)
            grid.setRowStretch(place // 2, 1)
            grid.setColumnStretch(place % 2, 1)
        self.everything = QPushButton(QIcon.fromTheme("run-build"), "Build and Test All")
        self.everything.clicked.connect(self.build_all)
        remove = QPushButton(QIcon.fromTheme("edit-delete"), "Remove All…")
        remove.clicked.connect(self.remove_all)
        self.note = mute(paragraph(f"Sign in to any of them as {USER}, password {PASSWORD}."))
        top = row(column(heading(TITLE), self.note, spacing=2), remove, self.everything)
        top.setStretch(0, 1)
        top.setSpacing(8)
        whole = column(top, grid)
        whole.setStretch(1, 1)
        whole.setContentsMargins(16, 16, 16, 16)
        self.setLayout(whole)
        self.resize(1240, 900)
        self.watcher = Watcher()
        self.watcher.seen.connect(lambda edition, now, picture: self.tiles[edition].update_from(now, picture))
        self.watcher.start()
        self.timer = QTimer(self, interval=5000)
        self.timer.timeout.connect(self.tidy)
        self.timer.start()

    def start(self, action, edition):
        self.launch([action, edition], [edition])

    def launch(self, arguments, editions):
        (DATA / editions[0]).mkdir(parents=True, exist_ok=True)
        log = DATA / editions[0] / "command.log"
        with open(log, "wb") as output:
            process = subprocess.Popen([sys.executable, REPO / "tools/test-lab.py", *arguments], stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=output, start_new_session=True)
        for edition in editions:
            self.started[edition] = time.monotonic()

        def wait():
            code = process.wait()
            said = log.read_text(errors="replace").strip().splitlines()
            for edition in editions:
                self.started.pop(edition, None)
                # Tests that found something also end with a code; they've written down what.
                if code and said and said[-1].startswith("Didn't work: ") and not jobs.read(edition, "problem"):
                    jobs.write(edition, "problem", {"text": jobs.sentence(said[-1].removeprefix("Didn't work: "))})
        threading.Thread(target=wait, daemon=True).start()

    def starting(self, edition):
        """Whether something was only just started, and hasn't said what it's doing yet."""
        return time.monotonic() - self.started.get(edition, -100) < 15

    def build_all(self):
        if sure(self, "Build and test all four?", "They're installed from scratch, as many at a time as there's memory "
                "for. It takes about 50 minutes, and this PC will be slower. You can close this window meanwhile.", "Build and Test All"):
            self.launch(["all"], list(EDITIONS))

    def remove_all(self):
        if sure(self, "Remove all test machines?", "This deletes the machines, their ISOs and the Khione Test Lab menu "
                "entry. QEMU stays installed. To use the lab again, run tools/test-lab.py.", "Remove All"):
            self.timer.stop()
            commands.remove()
            self.close()

    def tidy(self):
        try:
            self.latest = jobs.latest()
        except subprocess.SubprocessError:
            pass  # git is busy
        for tile in self.tiles.values():
            tile.screen.keep()
        self.everything.setEnabled(not any(tile.now.get("job") for tile in self.tiles.values()))

    def closeEvent(self, event):
        on = [tile.now["on"] for tile in self.tiles.values() if tile.now.get("on") and not tile.now.get("job")]
        if self.timer.isActive():
            self.tidy()
        if on and sure(self, "Turn the machines off too?", f"{', '.join(EDITIONS[machine.edition] for machine in on)} "
                       "would otherwise keep running, and using memory.", "Turn Off"):
            for machine in on:
                threading.Thread(target=machine.stop).start()
        event.accept()


def get_tools(needed):
    """The programs this needs, installed with the usual password window."""
    if not sure(None, "Install what the lab needs?", f"It needs {', '.join(needed)}.", "Install"):
        return False
    return subprocess.run(["pkexec", "pacman", "-S", "--needed", "--noconfirm", *needed]).returncode == 0


def show():
    app = application(sys.argv, TITLE, "khione-test-lab")
    try:
        needed = missing()
        if needed and not get_tools(needed):
            return 1
        commands.ready()
    except Failed as problem:
        QMessageBox.critical(None, TITLE, str(problem))
        return 1
    commands.add_to_menu()
    lab = Lab()
    lab.show()
    return app.exec()
