"""Pieces Khione's windows share, so they look and behave the same.

Installed to /usr/local/lib/khione. The windows put that folder on sys.path and import this.
Colours, fonts and icons all come from the desktop's own theme.
"""
import html
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

ADDRESS = re.compile(r"(?:https?|smb)://[^\s<>\"]+[^\s<>\".,:;!?)']")


def application(argv, title, desktop_id):
    app = QApplication(argv[:1])
    app.setApplicationDisplayName(title)
    app.setDesktopFileName(desktop_id)  # how the taskbar finds the icon
    return app


def heading(text, size=1.4):
    label = QLabel(text)
    font = label.font()
    font.setPointSizeF(font.pointSizeF() * size)
    font.setBold(True)
    label.setFont(font)
    label.setWordWrap(True)
    return label


def paragraph(text, muted=False):
    """Wrapped text. Web addresses in it open in the browser, and it can be selected to copy."""
    label = QLabel(with_links(text))
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setWordWrap(True)
    label.setOpenExternalLinks(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
    if muted:
        mute(label)
    return label


def with_links(text):
    text = html.escape(text, quote=False).replace("\n", "<br>")
    return ADDRESS.sub(lambda m: f'<a href="{html.escape(m[0])}">{m[0]}</a>', text)


def mute(label):
    """Quieter text: halfway between the theme's text and its background."""
    palette = label.palette()
    front, back = palette.color(QPalette.ColorRole.WindowText), palette.color(QPalette.ColorRole.Window)
    front.setRgbF(*(front.getRgbF()[i] * 0.65 + back.getRgbF()[i] * 0.35 for i in range(3)))
    palette.setColor(QPalette.ColorRole.WindowText, front)
    label.setPalette(palette)
    return label


def row(*items):
    """Widgets and layouts side by side; None is the gap that pushes the rest to the right."""
    return _filled(QHBoxLayout(), items)


def column(*items, spacing=12):
    """Widgets and layouts from top to bottom; None is the gap that pushes the rest down."""
    layout = _filled(QVBoxLayout(), items)
    layout.setSpacing(spacing)
    return layout


def _filled(layout, items):
    layout.setContentsMargins(0, 0, 0, 0)
    for item in items:
        if item is None:
            layout.addStretch(1)  # more than any widget wants, so the gap takes all the spare room
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def holding(layout):
    widget = QWidget()
    widget.setLayout(layout)
    return widget


def scrolling(widget):
    """widget, with a scroll bar when it's taller than the window."""
    area = QScrollArea()
    area.setWidget(widget)
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return area


def card(layout):
    """A box in the colour lists have, for one thing among several."""
    frame = QFrame()
    frame.setBackgroundRole(QPalette.ColorRole.Base)
    frame.setAutoFillBackground(True)
    layout.setContentsMargins(14, 12, 14, 12)
    frame.setLayout(layout)
    return frame


def icon(name, size=16):
    """An icon from the theme, or from a file."""
    label = QLabel()
    label.setPixmap(QIcon.fromTheme(name, QIcon(name)).pixmap(size, size))
    return label


def banner(path, name, height=64):
    """A wide picture in the middle at the top, in place of the name it spells out."""
    label = QLabel()
    sharp = label.devicePixelRatioF()
    picture = QPixmap(path).scaledToHeight(round(height * sharp), Qt.TransformationMode.SmoothTransformation)
    picture.setDevicePixelRatio(sharp)
    label.setPixmap(picture)
    label.setAccessibleName(name)
    label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    return label


def beside(middle, small):
    """middle stays in the middle, with something small right after it, level with its foot."""
    layout = QGridLayout()
    layout.addWidget(QWidget(), 0, 0)  # an empty column gets no gap beside it
    layout.addWidget(middle, 0, 1)
    layout.addWidget(small, 0, 2, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
    layout.setColumnStretch(0, 1)
    layout.setColumnStretch(2, 1)
    return layout


class Tile(QPushButton):
    """A big button: an icon, a name and what it does."""

    def __init__(self, name, text, picture):
        super().__init__()
        self.setAccessibleName(name)
        words = column(heading(name, 1), mute(paragraph(text)), None, spacing=4)
        layout = row(icon(picture, 32), words)
        layout.setSpacing(12)
        layout.setStretch(1, 1)
        layout.setAlignment(layout.itemAt(0).widget(), Qt.AlignmentFlag.AlignTop)
        layout.setContentsMargins(12, 12, 12, 12)
        self.setLayout(layout)
        for label in self.findChildren(QLabel):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def sizeHint(self):
        return self.layout().sizeHint()

    def minimumSizeHint(self):
        return self.layout().minimumSize()
