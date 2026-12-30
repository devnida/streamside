"""Draw the app icon: a video pane with a play mark, and chat lines beside it."""

import subprocess
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPolygonF


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 1024, size / 1024)
    p.setPen(Qt.NoPen)
    body = QPainterPath()
    body.addRoundedRect(QRectF(100, 100, 824, 824), 185, 185)
    p.setClipPath(body)
    p.fillRect(QRectF(100, 100, 824, 824), QColor("#772ce8"))
    p.fillRect(QRectF(640, 100, 284, 824), QColor("#18181b"))
    p.setBrush(QColor("white"))
    p.drawPolygon(QPolygonF([QPointF(285, 372), QPointF(285, 652), QPointF(515, 512)]))
    for y, width, color in [(300, 170, "#a970ff"), (400, 120, "#efeff1"), (500, 170, "#efeff1"),
                            (600, 90, "#a970ff"), (700, 150, "#efeff1")]:
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(696, y, width, 40), 20, 20)
    p.end()
    return img


with tempfile.TemporaryDirectory(suffix=".iconset") as folder:
    for size in (16, 32, 128, 256, 512):
        draw(size).save(str(Path(folder) / f"icon_{size}x{size}.png"))
        draw(size * 2).save(str(Path(folder) / f"icon_{size}x{size}@2x.png"))
    subprocess.run(["iconutil", "-c", "icns", folder, "-o", sys.argv[1]], check=True)
