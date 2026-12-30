"""Main window: video and chat in one window, resized together."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction, QKeySequence, QShortcut, QSurfaceFormat
from PySide6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QPushButton, QSlider, QSplitter, QVBoxLayout, QWidget,
)

from . import __version__
from .auth import load_account
from .chat import ChatPanel
from .player import MAX_VOLUME, MpvWidget, StreamSource

QUALITIES = [
    ("Source", "best"),
    ("1080p60", "1080p60,1080p,best"),
    ("720p60", "720p60,720p,best"),
    ("480p", "480p,480p30,worst"),
    ("360p", "360p,360p30,worst"),
    ("Audio only", "audio_only"),
]
DEFAULT_QUALITY = "720p60"

STYLE = """
QMainWindow, QWidget { background: #0e0e10; color: #efeff1; }
QTextBrowser { background: #18181b; border: none; font-size: 10.5pt; }
QLineEdit { background: #26262c; border: 1px solid #3a3a44; border-radius: 4px;
            padding: 5px 8px; selection-background-color: #772ce8; }
QLineEdit:focus { border-color: #a970ff; }
QLineEdit:disabled { color: #7a7a85; }
QLineEdit#chatInput { margin: 6px; }
QPushButton { background: #2f2f35; border: none; border-radius: 4px; padding: 5px 12px; }
QPushButton:hover { background: #3a3a44; }
QPushButton#primary { background: #772ce8; }
QPushButton#primary:hover { background: #8b45f0; }
QComboBox { background: #2f2f35; border: none; border-radius: 4px; padding: 5px 28px 5px 10px; }
QComboBox:hover { background: #3a3a44; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right;
                       width: 24px; border: none; background: transparent; }
QComboBox::down-arrow { image: url("@CHEVRON@"); width: 12px; height: 12px; }
QComboBox QAbstractItemView { background: #1f1f23; border: 1px solid #3a3a44; outline: none;
                              padding: 4px; selection-background-color: #772ce8; }
QLabel#status, QLabel#chatStatus { color: #adadb8; padding: 0 6px; }
QLabel#chatStatus { background: #26262c; padding: 4px 8px; }
QSlider::groove:horizontal { background: #3a3a44; height: 4px; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #a970ff; border-radius: 2px; }
QSlider::handle:horizontal { background: #efeff1; width: 12px; height: 12px; margin: -4px 0;
                             border-radius: 6px; }
QSplitter::handle { background: #26262c; }
QSplitter::handle:hover { background: #772ce8; }
"""


if sys.platform == "darwin":  # 1pt is 1px here, not 1.33px as on Linux
    STYLE = STYLE.replace("font-size: 10.5pt", "font-size: 14px")


def normalize_channel(text: str) -> str:
    text = text.strip()
    match = re.search(r"twitch\.tv/([A-Za-z0-9_]+)", text)
    return (match.group(1) if match else text.lstrip("#@")).lower()


class MainWindow(QMainWindow):
    def __init__(self, channel: str | None, quality: str | None):
        super().__init__()
        self.settings = QSettings("streamside", "streamside")
        self.account = load_account()
        self.channel = ""
        self._pending = (
            normalize_channel(channel or self.settings.value("channel", "") or ""),
            quality,
        )

        self.player = MpvWidget(volume=int(self.settings.value("volume", 70)))
        self.source = StreamSource(self.player, self)
        self.chat = ChatPanel(self.account)

        # top bar
        self.channel_edit = QLineEdit()
        self.channel_edit.setPlaceholderText("Channel or twitch.tv/… link")
        self.channel_edit.setMaximumWidth(260)
        self.channel_edit.returnPressed.connect(self._open_from_bar)
        open_btn = QPushButton("Open", objectName="primary")
        open_btn.clicked.connect(self._open_from_bar)
        self.quality = QComboBox()
        for label, value in QUALITIES:
            self.quality.addItem(label, value)
        self.quality.setCurrentText(
            quality_label(quality) or quality_label(self.settings.value("quality")) or DEFAULT_QUALITY
        )
        self.quality.activated.connect(lambda _i: self.channel and self.open_channel(self.channel))
        self.status = QLabel(objectName="status")
        self.mute_btn = QPushButton("Mute")
        self.mute_btn.setToolTip("Mute/unmute (M)")
        self.mute_btn.clicked.connect(self.player.toggle_mute)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, MAX_VOLUME)
        self.volume.setValue(self.player.volume)
        self.volume.setFixedWidth(110)
        self.volume.setFocusPolicy(Qt.NoFocus)
        self.volume.setToolTip("Volume (↑ ↓ or scroll over the video)")
        self.volume.valueChanged.connect(self.player.set_volume)
        chat_btn = QPushButton("Chat")
        chat_btn.setToolTip("Show/hide chat (C)")
        chat_btn.clicked.connect(self.toggle_chat)
        account_lbl = QLabel(
            f"{self.account.username} · {self.account.source}" if self.account else "anonymous",
            objectName="status",
        )

        self.bar = QWidget()
        bar_layout = QHBoxLayout(self.bar)
        bar_layout.setContentsMargins(8, 6, 8, 6)
        bar_layout.addWidget(self.channel_edit)
        bar_layout.addWidget(open_btn)
        bar_layout.addWidget(self.quality)
        bar_layout.addWidget(self.status, 1)
        bar_layout.addWidget(self.mute_btn)
        bar_layout.addWidget(self.volume)
        bar_layout.addWidget(account_lbl)
        bar_layout.addWidget(chat_btn)

        # video | chat, both scale with the window (3:1)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(self.player)
        self.splitter.addWidget(self.chat)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setHandleWidth(3)
        self.splitter.setCollapsible(0, False)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.bar)
        layout.addWidget(self.splitter, 1)
        self.setCentralWidget(central)

        self.player.ready.connect(self._on_player_ready)
        self.player.fullscreen_requested.connect(self.toggle_fullscreen)
        self.player.chat_toggle_requested.connect(self.toggle_chat)
        self.player.volume_changed.connect(self._on_volume)
        self.player.mute_changed.connect(lambda muted: self.mute_btn.setText("Unmute" if muted else "Mute"))
        self.source.status.connect(self.status.setText)
        self.source.stopped.connect(self.status.setText)

        QShortcut(QKeySequence(Qt.Key_Escape), self, self._exit_fullscreen)
        QShortcut(QKeySequence(Qt.Key_F11), self, self.toggle_fullscreen)
        QShortcut(QKeySequence("Ctrl+L"), self, self.channel_edit.setFocus)
        quit_action = QAction(self, shortcut=QKeySequence.Quit, triggered=self.close)
        self.addAction(quit_action)

        self.resize(1400, 760)
        if geometry := self.settings.value("geometry"):
            self.restoreGeometry(geometry)
        if sizes := self.settings.value("splitter"):
            self.splitter.restoreState(sizes)
        else:
            self.splitter.setSizes([1050, 350])
        if self.settings.value("chat_hidden", False, type=bool):
            self.chat.hide()
        self.setWindowTitle("streamside")

    # --- actions ---------------------------------------------------------
    def _on_player_ready(self):
        channel, _ = self._pending
        if channel:
            self.open_channel(channel)
        else:
            self.channel_edit.setFocus()
            self.status.setText("Type a channel and press Enter")

    def _open_from_bar(self):
        if channel := normalize_channel(self.channel_edit.text()):
            self.open_channel(channel)
            self.player.setFocus()

    def open_channel(self, channel: str):
        new_channel = channel != self.channel
        self.channel = channel
        self.channel_edit.setText(channel)
        self.setWindowTitle(f"{channel} · streamside")
        self.source.play(channel, self.quality.currentData())
        if new_channel:
            self.chat.join(channel)
        self.settings.setValue("channel", channel)
        self.settings.setValue("quality", self.quality.currentText())

    def _on_volume(self, volume: int):
        self.settings.setValue("volume", volume)
        self.volume.blockSignals(True)
        self.volume.setValue(volume)
        self.volume.blockSignals(False)

    def toggle_chat(self):
        self.chat.setVisible(not self.chat.isVisible())
        self.settings.setValue("chat_hidden", not self.chat.isVisible())

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self._exit_fullscreen()
        else:
            self.bar.hide()
            self.showFullScreen()

    def _exit_fullscreen(self):
        if self.isFullScreen():
            self.bar.show()
            self.showNormal()

    def closeEvent(self, event):
        if not self.isFullScreen():
            self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("splitter", self.splitter.saveState())
        self.settings.setValue("volume", self.player.volume)
        self.source.stop()
        self.chat.close_chat()
        self.player.shutdown()
        super().closeEvent(event)


def quality_label(value: str | None) -> str | None:
    if not value:
        return None
    for label, val in QUALITIES:
        if value in (label, val) or val.startswith(value + ","):
            return label
    return None


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--run-streamlink"]:  # see StreamSource._streamlink_cmd
        from streamlink_cli.main import main as streamlink_main
        sys.argv = ["streamlink", *argv[1:]]
        return streamlink_main() or 0

    parser = argparse.ArgumentParser(prog="streamside", description="Watch a Twitch stream and its chat in one window")
    parser.add_argument("channel", nargs="?", help="Twitch channel or link (e.g. xqc)")
    parser.add_argument("-q", "--quality", help="quality: best, 1080p60, 720p60, 480p, 360p, audio_only")
    parser.add_argument("--version", action="version", version=f"streamside {__version__}")
    args = parser.parse_args(argv)

    if sys.platform == "darwin":
        # The default is OpenGL 2.1, too old for mpv's hardware decoding path
        fmt = QSurfaceFormat()
        fmt.setVersion(4, 1)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
        QSurfaceFormat.setDefaultFormat(fmt)

    app = QApplication(sys.argv[:1])
    app.setApplicationName("streamside")
    app.setDesktopFileName("streamside")
    chevron = (Path(__file__).parent / "chevron.svg").as_posix()
    app.setStyleSheet(STYLE.replace("@CHEVRON@", chevron))
    window = MainWindow(args.channel, args.quality)
    window.show()
    return app.exec()
