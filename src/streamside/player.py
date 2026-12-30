"""Video side: an mpv instance rendered inside a Qt widget, fed by streamlink."""

from __future__ import annotations

import ctypes
import ctypes.util
import locale
import os
import re
import shutil
import subprocess
import sys
import threading

if sys.platform == "darwin":
    # Only Homebrew's own Python looks for libraries in Homebrew's folders.
    # ctypes reads this variable at lookup time, so setting it here is enough.
    os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = ":".join(filter(None, [
        getattr(sys, "_MEIPASS", None),  # inside streamside.app
        os.environ.get("DYLD_FALLBACK_LIBRARY_PATH"),
        "/opt/homebrew/lib", "/usr/local/lib", "/usr/lib",
    ]))

import mpv
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QLabel

MAX_VOLUME = 130  # percent; above 100 mpv amplifies


def _gl_proc_resolver():
    """Return a function that resolves OpenGL symbols for the current platform."""
    if sys.platform == "darwin":
        # macOS has no GetProcAddress: symbols are exported by the framework
        gl = ctypes.CDLL("/System/Library/Frameworks/OpenGL.framework/OpenGL")

        def resolve_macos(_ctx, name):
            try:
                return ctypes.cast(getattr(gl, name.decode()), ctypes.c_void_p).value or 0
            except AttributeError:
                return 0

        return resolve_macos
    if QGuiApplication.platformName() == "wayland":
        egl = ctypes.CDLL(ctypes.util.find_library("EGL") or "libEGL.so.1")
        fn = egl.eglGetProcAddress
    else:
        gl = ctypes.CDLL(ctypes.util.find_library("GL") or "libGL.so.1")
        fn = gl.glXGetProcAddressARB
    fn.restype = ctypes.c_void_p
    fn.argtypes = [ctypes.c_char_p]

    def resolve(_ctx, name):
        return fn(name) or 0

    return resolve


class MpvWidget(QOpenGLWidget):
    """Draws mpv frames through libmpv's render API, so it works on Wayland too."""

    _frame_ready = Signal()
    ready = Signal()  # emitted once the GL render context exists
    fullscreen_requested = Signal()
    chat_toggle_requested = Signal()
    volume_changed = Signal(int)
    mute_changed = Signal(bool)

    def __init__(self, volume: int = 70, parent=None):
        super().__init__(parent)
        locale.setlocale(locale.LC_NUMERIC, "C")  # libmpv requires this
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(160, 90)
        self.mpv = mpv.MPV(
            vo="libmpv",
            hwdec="auto-safe",
            idle="yes",
            keep_open="no",
            osc="no",
            input_default_bindings="no",
            input_vo_keyboard="no",
            cache="yes",
            demuxer_max_bytes="64MiB",
            volume=volume,
            osd_level=0,  # messages are drawn by Qt, see show_message()
            ytdl="no",
        )
        self._message = QLabel(self)
        self._message.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._message.setStyleSheet(
            "background: rgba(14, 14, 16, 190); color: #efeff1; border-radius: 4px;"
            "padding: 6px 12px; font-size: 14pt;"
        )
        self._message.move(16, 16)
        self._message.hide()
        self._message_timer = QTimer(self, singleShot=True, interval=1000)
        self._message_timer.timeout.connect(self._restore_notice)
        self._notice = ""  # stays on screen, unlike messages
        self._ctx = None
        self._resolver = None
        self._wheel = 0  # scroll distance not yet turned into a volume step
        self._frame_ready.connect(self.update, Qt.QueuedConnection)

    # --- OpenGL plumbing -------------------------------------------------
    def initializeGL(self):
        self._resolver = mpv.MpvGlGetProcAddressFn(_gl_proc_resolver())
        self._ctx = mpv.MpvRenderContext(
            self.mpv,
            "opengl",
            opengl_init_params={"get_proc_address": self._resolver},
        )
        self._ctx.update_cb = self._frame_ready.emit
        self.ready.emit()

    def paintGL(self):
        if self._ctx is None:
            return
        ratio = self.devicePixelRatioF()
        self._ctx.render(
            flip_y=True,
            opengl_fbo={
                "w": int(self.width() * ratio),
                "h": int(self.height() * ratio),
                "fbo": self.defaultFramebufferObject(),
            },
        )

    def shutdown(self):
        if self._ctx is not None:
            self.makeCurrent()
            self._ctx.free()
            self._ctx = None
            self.doneCurrent()
        self.mpv.terminate()

    # --- Controls --------------------------------------------------------
    def show_message(self, text: str):
        """Show a short on-screen message.

        Not mpv's own OSD: on NVIDIA, drawing it over hardware-decoded (NV12)
        frames corrupts the picture for as long as the text is visible.
        """
        self._message.setText(text)
        self._message.adjustSize()
        self._message.show()
        self._message_timer.start()

    def set_notice(self, text: str):
        """Show text over the video until it is replaced; empty hides it."""
        self._notice = text
        if not self._message_timer.isActive():
            self._restore_notice()

    def _restore_notice(self):
        self._message.setText(self._notice)
        self._message.adjustSize()
        self._message.setVisible(bool(self._notice))

    @property
    def volume(self) -> int:
        return int(self.mpv.volume or 0)

    def change_volume(self, delta: int):
        self.set_volume(self.volume + delta)

    def set_volume(self, volume: int):
        vol = max(0, min(MAX_VOLUME, volume))
        self.mpv.volume = vol
        self.show_message(f"Volume: {vol}%")
        self.volume_changed.emit(vol)

    def toggle_mute(self):
        self.mpv.mute = not self.mpv.mute
        self.show_message("Muted" if self.mpv.mute else f"Volume: {self.volume}%")
        self.mute_changed.emit(bool(self.mpv.mute))

    def wheelEvent(self, event):
        # Trackpads send many tiny deltas: add them up to whole wheel notches
        self._wheel += event.angleDelta().y()
        steps = int(self._wheel / 120)
        if steps:
            self._wheel -= steps * 120
            self.change_volume(5 * steps)

    def mouseDoubleClickEvent(self, _event):
        self.fullscreen_requested.emit()

    def mousePressEvent(self, event):
        self.setFocus()
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        text = event.text()
        if key in (Qt.Key_Up,) or text in ("0", "*"):
            self.change_volume(5)
        elif key in (Qt.Key_Down,) or text in ("9", "/"):
            self.change_volume(-5)
        elif text == "m":
            self.toggle_mute()
        elif text == "f":
            self.fullscreen_requested.emit()
        elif text == "c":
            self.chat_toggle_requested.emit()
        elif key == Qt.Key_Space:
            self.mpv.pause = not self.mpv.pause
        else:
            super().keyPressEvent(event)


class StreamSource(QObject):
    """Runs streamlink and hands its output to mpv through a pipe.

    Going through streamlink (instead of giving mpv the raw HLS URL) keeps
    streamlink's Twitch ad filtering and the user's streamlink config.
    """

    status = Signal(str)
    ad_notice = Signal(str)  # empty when the ads are over
    stopped = Signal(str)  # last error line, empty if stopped on purpose

    def __init__(self, player: MpvWidget, parent=None):
        super().__init__(parent)
        self.player = player
        self._proc: subprocess.Popen | None = None
        self._generation = 0
        self.ad_notice.connect(player.set_notice)

    @staticmethod
    def _streamlink_cmd() -> list[str]:
        if getattr(sys, "frozen", False):  # streamside.app bundles streamlink
            return [sys.executable, "--run-streamlink"]
        exe = shutil.which("streamlink")
        return [exe] if exe else [sys.executable, "-m", "streamlink"]

    def play(self, channel: str, quality: str):
        self.stop()
        self._generation += 1
        gen = self._generation
        cmd = self._streamlink_cmd() + [
            "--stdout",
            "--loglevel", "info",
            f"https://twitch.tv/{channel}",
            quality,
        ]
        self.status.emit(f"Opening twitch.tv/{channel}…")
        self._proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL
        )
        self.player.mpv.play(f"fd://{self._proc.stdout.fileno()}")
        threading.Thread(
            target=self._watch, args=(self._proc, gen), daemon=True
        ).start()

    def _watch(self, proc: subprocess.Popen, gen: int):
        last = ""
        notice = ""
        for raw in proc.stderr:
            line = raw.decode(errors="replace").strip()
            if not line:
                continue
            if gen != self._generation:
                continue  # keep draining the pipe, but another stream is on
            if match := re.search(r"advertisement break of (\d+) second", line):
                notice = f"Twitch ads: the video starts in up to {match.group(1)} seconds"
                self.ad_notice.emit(notice)
            elif "pre-roll ads" in line or "Filtering out segments" in line:
                notice = notice or "Twitch ads: the video starts when they end"
                self.ad_notice.emit(notice)
            elif "Resuming stream output" in line:
                notice = ""
                self.ad_notice.emit("")
            elif "Opening stream" in line:
                self.status.emit(line.split("Opening stream:", 1)[-1].strip())
            elif line.startswith("error:") or "[error]" in line:
                last = line.replace("error:", "").strip()
        proc.wait()
        if gen == self._generation:
            self.ad_notice.emit("")
            self.stopped.emit(last or "The stream has ended")

    def stop(self):
        self._generation += 1
        self.ad_notice.emit("")
        if self._proc is not None:
            self.player.mpv.command("stop")
            if self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
            try:
                self._proc.stdout.close()
            except OSError:
                pass
            self._proc = None
