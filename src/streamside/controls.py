"""Control bar shown over the video: pause, seek bar, LIVE, volume, fullscreen.

Drawn with Qt rather than mpv's own controller: on NVIDIA, mpv's OSD corrupts
hardware-decoded frames.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QWidget

MAX_VOLUME = 130  # percent; above 100 mpv amplifies

_ICONS = {
    "pause": '<path d="M6 4h4v16H6zM14 4h4v16h-4z"/>',
    "play": '<path d="M7 4l13 8-13 8z"/>',
    "volume": '<path d="M3 9h4l5-5v16l-5-5H3z"/><path d="M15 8.5a5 5 0 0 1 0 7M17.5 5.5a9 9 0 0 1 0 13"'
              ' fill="none" stroke="#efeff1" stroke-width="2" stroke-linecap="round"/>',
    "muted": '<path d="M3 9h4l5-5v16l-5-5H3z"/><path d="M16 9l6 6M22 9l-6 6"'
             ' stroke="#efeff1" stroke-width="2" stroke-linecap="round"/>',
    "fullscreen": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"'
                  ' fill="none" stroke="#efeff1" stroke-width="2"/>',
}

_STYLE = """
#controlBar { background: rgba(14, 14, 16, 200); }
#controlBar QWidget { background: transparent; color: #efeff1; }
#controlBar QPushButton { border: none; border-radius: 4px; padding: 5px; }
#controlBar QPushButton:hover { background: rgba(255, 255, 255, 40); }
#controlBar QPushButton#live { background: #3a3a44; padding: 4px 10px; font-weight: bold; }
#controlBar QPushButton#live:hover { background: #53535f; }
#controlBar QPushButton#live[live="true"] { background: #e91916; }
#controlBar QSlider::groove:horizontal { height: 4px; border-radius: 2px; background: #53535f; }
#controlBar QSlider::sub-page:horizontal { border-radius: 2px; background: #efeff1; }
#controlBar QSlider::handle:horizontal { width: 12px; margin: -4px 0; border-radius: 6px;
                                         background: #efeff1; }
"""


def _icon(name: str) -> QIcon:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="80" viewBox="0 0 24 24"'
        f' fill="#efeff1">{_ICONS[name]}</svg>'
    )
    pixmap = QPixmap()
    pixmap.loadFromData(svg.encode(), "SVG")
    return QIcon(pixmap)


def format_behind(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"-{minutes}:{secs:02d}"


class SeekBar(QWidget):
    """The part of the stream still in memory; the right end is live."""

    seek_requested = Signal(float)  # 0 = oldest second available, 1 = live
    preview = Signal(float)  # same scale, while dragging

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(40)
        self.setFixedHeight(24)
        self.setCursor(Qt.PointingHandCursor)
        self.dragging = False
        self._position = 1.0

    def set_position(self, fraction: float):
        if not self.dragging:
            self._position = fraction
            self.update()

    def _drag_to(self, x: float):
        self._position = max(0.0, min(1.0, (x - 6) / max(1, self.width() - 12)))
        self.preview.emit(self._position)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.dragging = True
            self._drag_to(event.position().x())

    def mouseMoveEvent(self, event):
        if self.dragging:
            self._drag_to(event.position().x())

    def mouseReleaseEvent(self, event):
        if self.dragging and event.button() == Qt.LeftButton:
            self.dragging = False
            self.seek_requested.emit(self._position)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        middle, width = self.height() / 2, self.width() - 12
        painter.setBrush(QColor("#53535f"))
        painter.drawRoundedRect(QRectF(6, middle - 2, width, 4), 2, 2)
        painter.setBrush(QColor("#a970ff"))
        painter.drawRoundedRect(QRectF(6, middle - 2, width * self._position, 4), 2, 2)
        painter.drawEllipse(QRectF(width * self._position, middle - 6, 12, 12))


class ControlBar(QWidget):
    pause_clicked = Signal()
    live_clicked = Signal()
    mute_clicked = Signal()
    fullscreen_clicked = Signal()
    volume_moved = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent, objectName="controlBar")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(_STYLE)
        self._icons = {name: _icon(name) for name in _ICONS}

        self.pause_btn = self._button("pause", "Pause (Space)", self.pause_clicked)
        self.seek_bar = SeekBar()
        self.behind = QLabel()
        self.behind.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.behind.setFixedWidth(self.fontMetrics().horizontalAdvance("-000:00") + 8)
        self.live_btn = QPushButton("LIVE", objectName="live")
        self.live_btn.setFocusPolicy(Qt.NoFocus)
        self.live_btn.setToolTip("Back to live")
        self.live_btn.clicked.connect(lambda: self.live_clicked.emit())
        self.mute_btn = self._button("volume", "Mute (M)", self.mute_clicked)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setFocusPolicy(Qt.NoFocus)
        self.volume.setRange(0, MAX_VOLUME)
        self.volume.setFixedWidth(90)
        self.volume.valueChanged.connect(self.volume_moved)
        fullscreen_btn = self._button("fullscreen", "Fullscreen (F)", self.fullscreen_clicked)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.addWidget(self.pause_btn)
        layout.addWidget(self.seek_bar, 1)
        layout.addWidget(self.behind)
        layout.addWidget(self.live_btn)
        layout.addWidget(self.mute_btn)
        layout.addWidget(self.volume)
        layout.addWidget(fullscreen_btn)

    def _button(self, icon: str, tip: str, signal) -> QPushButton:
        button = QPushButton()
        button.setIcon(self._icons[icon])
        button.setIconSize(QSize(20, 20))
        button.setToolTip(tip)
        button.setFocusPolicy(Qt.NoFocus)
        button.clicked.connect(lambda: signal.emit())
        return button

    def set_state(self, paused: bool, muted: bool, volume: int):
        self.pause_btn.setIcon(self._icons["play" if paused else "pause"])
        self.pause_btn.setToolTip("Play (Space)" if paused else "Pause (Space)")
        self.mute_btn.setIcon(self._icons["muted" if muted else "volume"])
        if not self.volume.isSliderDown():
            self.volume.blockSignals(True)
            self.volume.setValue(volume)
            self.volume.blockSignals(False)

    def set_live(self, live: bool):
        if self.live_btn.property("live") != live:
            self.live_btn.setProperty("live", live)
            self.live_btn.style().unpolish(self.live_btn)
            self.live_btn.style().polish(self.live_btn)

    # clicks on the bar's empty areas must not reach the video (double-click = fullscreen)
    def mousePressEvent(self, event):
        event.accept()

    def mouseDoubleClickEvent(self, event):
        event.accept()
