"""Chat side: Twitch IRC over WebSocket, third-party emotes, and the chat view."""

from __future__ import annotations

import html
import json
import random
import re
import time
import zlib
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QObject, QRectF, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QTextCursor, QTextDocument, QTextFormat
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkRequest
from PySide6.QtWebSockets import QWebSocket
from PySide6.QtWidgets import QLabel, QLineEdit, QTextBrowser, QToolTip, QVBoxLayout, QWidget

from .auth import Account

IRC_URL = "wss://irc-ws.chat.twitch.tv:443"
EMOTE_HEIGHT = 28  # logical pixels
BADGE_SIZE = 18  # logical pixels
MAX_MESSAGES = 400
ANIMATION_TICK = 20  # ms between checks for due emote frames

_TAG_ESCAPES = {"\\s": " ", "\\:": ";", "\\\\": "\\", "\\r": "\r", "\\n": "\n"}
_URL_RE = re.compile(r"^(https?://|www\.)\S+$", re.IGNORECASE)


# --------------------------------------------------------------------------
# IRC
# --------------------------------------------------------------------------
def _unescape_tag(value: str) -> str:
    return re.sub(r"\\[s:\\rn]", lambda m: _TAG_ESCAPES[m.group(0)], value)


def parse_irc(line: str):
    tags: dict[str, str] = {}
    if line.startswith("@"):
        raw, _, line = line[1:].partition(" ")
        for item in raw.split(";"):
            key, _, value = item.partition("=")
            tags[key] = _unescape_tag(value)
    prefix = ""
    if line.startswith(":"):
        prefix, _, line = line[1:].partition(" ")
    trailing = None
    if " :" in line:
        line, _, trailing = line.partition(" :")
    params = line.split()
    if trailing is not None:
        params.append(trailing)
    command = params.pop(0) if params else ""
    return tags, prefix, command, params


class IrcClient(QObject):
    """Anonymous (read-only) or logged-in connection to Twitch chat."""

    message = Signal(dict)
    room_joined = Signal(str, str)  # channel, room id
    state = Signal(str)

    def __init__(self, account: Account | None, parent=None):
        super().__init__(parent)
        self.account = account
        self.channel = ""
        self.own_color = ""
        self.own_badges = ""
        self.own_name = account.username if account else ""
        self._closing = False
        self._backoff = 1
        self.ws = QWebSocket()
        self.ws.connected.connect(self._on_connected)
        self.ws.disconnected.connect(self._on_disconnected)
        self.ws.textMessageReceived.connect(self._on_text)
        self._reconnect = QTimer(self, singleShot=True)
        self._reconnect.timeout.connect(self._open)

    @property
    def can_send(self) -> bool:
        return self.account is not None

    def join(self, channel: str):
        old, self.channel = self.channel, channel
        if self.ws.state().name == "ConnectedState":
            if old:
                self._send(f"PART #{old}")
            self._send(f"JOIN #{channel}")
        else:
            self._open()

    def send_chat(self, text: str):
        if not (self.can_send and self.channel and text.strip()):
            return
        self._send(f"PRIVMSG #{self.channel} :{text}")
        action = text.startswith("/me ")
        self.message.emit({
            "kind": "action" if action else "msg",
            "user": self.own_name,
            "login": self.account.username,
            "badges": self.own_badges,
            "color": self.own_color,
            "text": text[4:] if action else text,
            "emotes": "",
            "self": True,
        })

    def close(self):
        self._closing = True
        self.ws.close()

    # --- internals -------------------------------------------------------
    def _open(self):
        self._closing = False
        self.state.emit("Connecting to chat…")
        self.ws.open(QUrl(IRC_URL))

    def _send(self, line: str):
        self.ws.sendTextMessage(line)

    def _on_connected(self):
        self._backoff = 1
        self._send("CAP REQ :twitch.tv/tags twitch.tv/commands")
        if self.account:
            self._send(f"PASS oauth:{self.account.token}")
            self._send(f"NICK {self.account.username}")
        else:
            self._send(f"NICK justinfan{random.randint(10000, 99999)}")
        if self.channel:
            self._send(f"JOIN #{self.channel}")

    def _on_disconnected(self):
        if self._closing:
            return
        self.state.emit(f"Chat disconnected, retrying in {self._backoff}s…")
        self._reconnect.start(self._backoff * 1000)
        self._backoff = min(self._backoff * 2, 30)

    def _on_text(self, text: str):
        for line in text.split("\r\n"):
            if line:
                self._handle(*parse_irc(line))

    def _handle(self, tags, prefix, command, params):
        if command == "PING":
            self._send("PONG :tmi.twitch.tv")
        elif command == "PRIVMSG" and len(params) == 2:
            text = params[1]
            action = text.startswith("\x01ACTION ") and text.endswith("\x01")
            self.message.emit({
                "kind": "action" if action else "msg",
                "user": tags.get("display-name") or prefix.split("!")[0],
                "login": prefix.split("!")[0],
                "badges": tags.get("badges", ""),
                "color": tags.get("color", ""),
                "text": text[8:-1] if action else text,
                "emotes": tags.get("emotes", ""),
                "self": False,
            })
        elif command == "USERNOTICE":
            system = tags.get("system-msg", "")
            if system:
                self.message.emit({"kind": "system", "text": system})
            if len(params) == 2:
                self.message.emit({
                    "kind": "msg",
                    "user": tags.get("display-name", ""),
                    "login": tags.get("login", ""),
                    "badges": tags.get("badges", ""),
                    "color": tags.get("color", ""),
                    "text": params[1],
                    "emotes": tags.get("emotes", ""),
                    "self": False,
                })
        elif command == "ROOMSTATE" and "room-id" in tags and params:
            self.room_joined.emit(params[0].lstrip("#"), tags["room-id"])
            self.state.emit("")
        elif command == "USERSTATE":
            self.own_color = tags.get("color", self.own_color)
            self.own_badges = tags.get("badges", self.own_badges)
            self.own_name = tags.get("display-name", self.own_name)
        elif command == "NOTICE" and params:
            notice = params[-1]
            if "authentication failed" in notice.lower() or "improperly formatted" in notice.lower():
                self.account = None
                self.message.emit({"kind": "system", "text": "Twitch rejected the login: chat is read-only."})
                self.state.emit("login")
                self.ws.close()  # reconnects anonymously
            else:
                self.message.emit({"kind": "system", "text": notice})
        elif command == "RECONNECT":
            self.ws.close()
        elif command == "CLEARCHAT" and len(params) == 1:
            self.message.emit({"kind": "system", "text": "Chat was cleared by a moderator."})


# --------------------------------------------------------------------------
# Emotes
# --------------------------------------------------------------------------
def twitch_emote_url(emote_id: str) -> str:
    return f"https://static-cdn.jtvnw.net/emoticons/v2/{emote_id}/default/dark/2.0"


def _scaled(img: QImage) -> QImage:
    img.setDevicePixelRatio(img.height() / EMOTE_HEIGHT)
    return img


class Animation:
    """Endless GIF/WebP playback, decoding one frame at a time to save memory."""

    def __init__(self, data: bytes):
        self._data = QByteArray(data)
        self._due = 0.0
        self._rewind()

    def _rewind(self):
        self._buffer = QBuffer()
        self._buffer.setData(self._data)
        self._buffer.open(QBuffer.ReadOnly)
        self._reader = QImageReader(self._buffer)

    def advance(self, now: float) -> QImage | None:
        """Return the next frame if it is due at `now` (seconds), else None."""
        if now < self._due:
            return None
        img = self._reader.read()
        if img.isNull():
            self._rewind()
            img = self._reader.read()
            if img.isNull():
                self._due = float("inf")
                return None
        delay = self._reader.nextImageDelay()
        # Like browsers, treat (nearly) zero delays as 100 ms
        delay = (delay if delay > 10 else 100) / 1000
        # Keep the cadence, unless the emote was off screen for a while
        self._due = self._due + delay if now - self._due < delay else now + delay
        return _scaled(img)


class EmoteStore(QObject):
    """Emote maps for 7TV, BTTV and FFZ, Twitch badges, and an image cache."""

    image_ready = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.nam = QNetworkAccessManager(self)
        cache = QNetworkDiskCache(self)
        cache_dir = Path(QStandardPaths.writableLocation(QStandardPaths.CacheLocation)) / "http"
        cache.setCacheDirectory(str(cache_dir))
        cache.setMaximumCacheSize(200 * 1024 * 1024)
        self.nam.setCache(cache)
        self.global_emotes: dict[str, str] = {}
        self.channel_emotes: dict[str, str] = {}
        # "set/version" → (image URL, title)
        self.global_badges: dict[str, tuple[str, str]] = {}
        self.channel_badges: dict[str, tuple[str, str]] = {}
        self.bots: set[str] = set()  # logins of known bots, from FFZ
        self.images: dict[str, QImage] = {}
        self.animations: dict[str, Animation] = {}
        self._pending: set[str] = set()
        self._channel_gen = 0
        self._load_globals()

    def lookup(self, word: str) -> str | None:
        return self.channel_emotes.get(word) or self.global_emotes.get(word)

    def badges(self, tag: str, login: str) -> list[tuple[str, str]]:
        """Resolve an IRC `badges` tag to (image URL, title) pairs."""
        keys = [key for key in tag.split(",") if key]
        # Many bots chat from ordinary accounts, without Twitch's bot badge
        if login.lower() in self.bots and not any(k.startswith("bot-badge/") for k in keys):
            keys.insert(0, "bot-badge/1")
        found = (self.channel_badges.get(k) or self.global_badges.get(k) for k in keys)
        return [badge for badge in found if badge]

    def image(self, url: str) -> QImage | None:
        img = self.images.get(url)
        if img is None and url not in self._pending:
            self._pending.add(url)
            reply = self.nam.get(self._request(url))
            reply.finished.connect(lambda r=reply, u=url: self._on_image(r, u))
        return img

    def load_channel(self, room_id: str):
        self._channel_gen += 1
        gen = self._channel_gen
        self.channel_emotes = {}
        self.channel_badges = {}
        target = self.channel_emotes
        badges = self.channel_badges  # replaced, not mutated, on the next join

        def add(mapping):
            if gen == self._channel_gen:
                target.update(mapping)

        self._get_json(f"https://7tv.io/v3/users/twitch/{room_id}",
                       lambda d: add(self._parse_7tv((d.get("emote_set") or {}).get("emotes"))))
        self._get_json(f"https://api.betterttv.net/3/cached/users/twitch/{room_id}",
                       lambda d: add(self._parse_bttv(d.get("channelEmotes", []) + d.get("sharedEmotes", []))))
        self._get_json(f"https://api.betterttv.net/3/cached/frankerfacez/users/twitch/{room_id}",
                       lambda d: add(self._parse_ffz(d)))
        self._get_json(f"https://api.ivr.fi/v2/twitch/badges/channel?id={room_id}",
                       lambda d: badges.update(self._parse_badges(d)))

    # --- internals -------------------------------------------------------
    @staticmethod
    def _request(url: str) -> QNetworkRequest:
        req = QNetworkRequest(QUrl(url))
        req.setAttribute(QNetworkRequest.CacheLoadControlAttribute, QNetworkRequest.PreferCache)
        req.setRawHeader(b"User-Agent", b"streamside")
        return req

    def _load_globals(self):
        self._get_json("https://7tv.io/v3/emote-sets/global",
                       lambda d: self.global_emotes.update(self._parse_7tv(d.get("emotes"))))
        self._get_json("https://api.betterttv.net/3/cached/emotes/global",
                       lambda d: self.global_emotes.update(self._parse_bttv(d)))
        self._get_json("https://api.betterttv.net/3/cached/frankerfacez/emotes/global",
                       lambda d: self.global_emotes.update(self._parse_ffz(d)))
        # Twitch's own badge API needs a login; IVR mirrors it publicly
        self._get_json("https://api.ivr.fi/v2/twitch/badges/global",
                       lambda d: self.global_badges.update(self._parse_badges(d)))
        self._get_json("https://api.frankerfacez.com/v1/badge/bot",
                       lambda d: self.bots.update(n.lower() for names in d["users"].values() for n in names))

    def _get_json(self, url: str, callback):
        reply = self.nam.get(self._request(url))

        def done():
            try:
                if reply.error().name == "NoError":
                    callback(json.loads(bytes(reply.readAll())))
            except (ValueError, TypeError, AttributeError):
                pass
            finally:
                reply.deleteLater()

        reply.finished.connect(done)

    @staticmethod
    def _parse_7tv(emotes) -> dict[str, str]:
        return {e["name"]: f"https://cdn.7tv.app/emote/{e['id']}/2x.webp"
                for e in emotes or [] if "name" in e and "id" in e}

    @staticmethod
    def _parse_bttv(emotes) -> dict[str, str]:
        return {e["code"]: f"https://cdn.betterttv.net/emote/{e['id']}/2x"
                for e in emotes or [] if "code" in e and "id" in e}

    @staticmethod
    def _parse_ffz(emotes) -> dict[str, str]:
        out = {}
        for e in emotes if isinstance(emotes, list) else []:
            images = e.get("images") or {}
            url = images.get("2x") or images.get("1x")
            if e.get("animated") and e.get("id"):  # the plain URLs are stills
                url = f"https://cdn.betterttv.net/frankerfacez_emote/{e['id']}/animated/2"
            if e.get("code") and url:
                out[e["code"]] = url
        return out

    @staticmethod
    def _parse_badges(sets) -> dict[str, tuple[str, str]]:
        return {f"{s['set_id']}/{v['id']}": (v["image_url_2x"], v.get("title") or s["set_id"])
                for s in sets for v in s["versions"]}

    def _on_image(self, reply, url: str):
        self._pending.discard(url)
        data = bytes(reply.readAll())
        img = QImage.fromData(data)
        reply.deleteLater()
        if img.isNull():
            return
        self.images[url] = _scaled(img)
        buffer = QBuffer()
        buffer.setData(data)
        buffer.open(QBuffer.ReadOnly)
        reader = QImageReader(buffer)
        # imageCount() is 0 when the format cannot tell without decoding
        if reader.supportsAnimation() and reader.imageCount() != 1:
            self.animations[url] = Animation(data)
        self.image_ready.emit(url)


# --------------------------------------------------------------------------
# View
# --------------------------------------------------------------------------
_FALLBACK_COLORS = ["#ff7f50", "#1e90ff", "#00ff7f", "#daa520", "#ff69b4",
                    "#9acd32", "#5f9ea0", "#d2691e", "#8a2be2", "#b22222"]


def readable_color(color: str, name: str) -> str:
    c = QColor(color) if color else QColor(_FALLBACK_COLORS[zlib.crc32(name.lower().encode()) % 10])
    h, s, light, _ = c.getHsl()
    if light < 120:
        c.setHsl(h, s, 120 + light // 3)
    return c.name()


class ChatView(QTextBrowser):
    def __init__(self, store: EmoteStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.own_name = ""
        self.setOpenExternalLinks(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.document().setMaximumBlockCount(MAX_MESSAGES)
        self.document().setDocumentMargin(8)
        self._placeholder = QImage(1, EMOTE_HEIGHT, QImage.Format_ARGB32)
        self._placeholder.fill(Qt.transparent)
        self._queue: list[dict] = []
        self._flush_timer = QTimer(self, interval=120)
        self._flush_timer.timeout.connect(self._flush)
        self._flush_timer.start()
        self._relayout = QTimer(self, singleShot=True, interval=150)
        self._relayout.timeout.connect(self._do_relayout)
        store.image_ready.connect(self._on_image)
        # Animated emotes on screen: url → document rects; None = needs a rescan
        self._visible: dict[str, list[QRectF]] | None = None
        self._animate = QTimer(self, interval=ANIMATION_TICK)
        self._animate.timeout.connect(self._next_frames)
        self.document().contentsChanged.connect(self._rescan)
        self.document().documentLayout().documentSizeChanged.connect(self._rescan)
        self.verticalScrollBar().valueChanged.connect(self._rescan)

    def add(self, msg: dict):
        self._queue.append(msg)

    def clear_chat(self):
        self._queue.clear()
        self.clear()

    # QTextBrowser calls this for every <img src=...> it has not cached yet
    def loadResource(self, rtype, url):
        if rtype == QTextDocument.ImageResource:
            img = self.store.image(url.toString())
            return img if img is not None else self._placeholder
        return super().loadResource(rtype, url)

    def _on_image(self, url: str):
        self.document().addResource(QTextDocument.ImageResource, QUrl(url), self.store.images[url])
        self._relayout.start()

    def _do_relayout(self):
        bar = self.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        doc = self.document()
        doc.markContentsDirty(0, doc.characterCount())
        self._rescan()
        if at_bottom:
            bar.setValue(bar.maximum())

    def viewportEvent(self, event):
        if event.type() == QEvent.ToolTip:  # emote or badge name
            pos = event.pos()
            pos.setX(pos.x() + self.horizontalScrollBar().value())
            pos.setY(pos.y() + self.verticalScrollBar().value())
            title = self.document().documentLayout().formatAt(pos).property(QTextFormat.ImageTitle)
            if title:
                QToolTip.showText(event.globalPos(), f"<span>{html.escape(title)}</span>", self)
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)

    # --- animated emotes --------------------------------------------------
    def _rescan(self, *_):
        self._visible = None
        if self.store.animations and self.isVisible() and not self._animate.isActive():
            self._animate.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescan()

    def showEvent(self, event):
        super().showEvent(event)
        self._rescan()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._animate.stop()

    def _find_visible(self) -> dict[str, list[QRectF]]:
        found: dict[str, list[QRectF]] = {}
        doc = self.document()
        layout = doc.documentLayout()
        top = self.verticalScrollBar().value()
        bottom = top + self.viewport().height()
        block = self.cursorForPosition(self.viewport().rect().topLeft()).block()
        while block.isValid():
            origin = layout.blockBoundingRect(block).topLeft()
            if origin.y() > bottom:
                break
            text_layout = block.layout()
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                it += 1
                fmt = fragment.charFormat()
                if not fmt.isImageFormat():
                    continue
                url = fmt.toImageFormat().name()
                if url not in self.store.animations:
                    continue
                # Identical neighbouring emotes share one fragment
                first = fragment.position() - block.position()
                for pos in range(first, first + fragment.length()):
                    line = text_layout.lineForTextPosition(pos)
                    if not line.isValid():
                        continue
                    x1, x2 = line.cursorToX(pos)[0], line.cursorToX(pos + 1)[0]
                    rect = QRectF(x1, line.y(), x2 - x1, line.height()).translated(origin)
                    if rect.bottom() >= top and rect.top() <= bottom:
                        found.setdefault(url, []).append(rect)
            block = block.next()
        return found

    def _next_frames(self):
        window = self.window().windowHandle()
        if window is not None and not window.isExposed():
            return
        if self._visible is None:
            self._visible = self._find_visible()
        if not self._visible:
            self._animate.stop()  # _rescan() starts it again
            return
        now = time.monotonic()
        dx, dy = -self.horizontalScrollBar().value(), -self.verticalScrollBar().value()
        for url, rects in self._visible.items():
            frame = self.store.animations[url].advance(now)
            if frame is None:
                continue
            self.store.images[url] = frame
            self.document().addResource(QTextDocument.ImageResource, QUrl(url), frame)
            for rect in rects:
                self.viewport().update(rect.translated(dx, dy).toAlignedRect().adjusted(-1, -1, 1, 1))

    def _flush(self):
        if not self._queue:
            return
        batch, self._queue = self._queue[-MAX_MESSAGES:], []
        bar = self.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        for msg in batch:
            if not self.document().isEmpty():
                cursor.insertBlock()
            cursor.insertHtml(self._render(msg))
        if at_bottom:
            bar.setValue(bar.maximum())

    # --- message → HTML --------------------------------------------------
    def _render(self, msg: dict) -> str:
        stamp = f'<span style="color:#6b6b75">{time.strftime("%H:%M")}</span> '
        if msg["kind"] == "system":
            return f'{stamp}<span style="color:#a0a0ab"><i>{html.escape(msg["text"])}</i></span>'
        user = msg["user"]
        color = readable_color(msg.get("color", ""), user)
        body = self._content(msg["text"], msg.get("emotes", ""))
        badges = "".join(
            f'<img src="{html.escape(url)}" title="{html.escape(title)}" width="{BADGE_SIZE}" '
            f'height="{BADGE_SIZE}" style="vertical-align:middle"> '
            for url, title in self.store.badges(msg.get("badges", ""), msg.get("login", "")))
        name = f'{badges}<b><span style="color:{color}">{html.escape(user)}</span></b>'
        if msg["kind"] == "action":
            line = f'{stamp}{name} <span style="color:{color}">{body}</span>'
        else:
            line = f"{stamp}{name}: {body}"
        own = self.own_name.lower()
        if own and not msg.get("self") and re.search(rf"\b@?{re.escape(own)}\b", msg["text"], re.I):
            line = f'<span style="background-color:#4a2f12">{line}</span>'
        return line

    def _content(self, text: str, emotes_tag: str) -> str:
        ranges = []
        for part in filter(None, emotes_tag.split("/")):
            emote_id, _, positions = part.partition(":")
            for pos in positions.split(","):
                start, _, end = pos.partition("-")
                if start.isdigit() and end.isdigit():
                    ranges.append((int(start), int(end), emote_id))
        ranges.sort()
        out, i = [], 0
        for start, end, emote_id in ranges:
            if start < i:
                continue
            out.append(self._words(text[i:start]))
            out.append(self._img(twitch_emote_url(emote_id), text[start:end + 1]))
            i = end + 1
        out.append(self._words(text[i:]))
        return "".join(out)

    def _words(self, text: str) -> str:
        parts = []
        for word in text.split(" "):
            url = self.store.lookup(word) if word else None
            if url:
                parts.append(self._img(url, word))
            elif _URL_RE.match(word):
                href = word if word.lower().startswith("http") else f"https://{word}"
                parts.append(f'<a style="color:#a970ff" href="{html.escape(href)}">{html.escape(word)}</a>')
            else:
                parts.append(html.escape(word))
        return " ".join(parts)

    @staticmethod
    def _img(url: str, name: str) -> str:
        return f'<img src="{html.escape(url)}" title="{html.escape(name)}" style="vertical-align:middle">'


class ChatPanel(QWidget):
    """Chat view + input box, wired to an IrcClient and an EmoteStore."""

    def __init__(self, account: Account | None, parent=None):
        super().__init__(parent)
        self.store = EmoteStore(self)
        self.irc = IrcClient(account, self)
        self.view = ChatView(self.store)
        self.view.own_name = account.username if account else ""
        self.status = QLabel()
        self.status.setObjectName("chatStatus")
        self.status.hide()
        self.input = QLineEdit()
        self.input.setObjectName("chatInput")
        self.input.returnPressed.connect(self._send)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.status)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.input)

        self.irc.message.connect(self.view.add)
        self.irc.room_joined.connect(lambda _ch, room: self.store.load_channel(room))
        self.irc.state.connect(self._on_state)
        self._update_input()

    def join(self, channel: str):
        self.view.clear_chat()
        self.view.add({"kind": "system", "text": f"Joined {channel}'s chat"})
        self.irc.join(channel)

    def close_chat(self):
        self.irc.close()

    def _send(self):
        self.irc.send_chat(self.input.text())
        self.input.clear()

    def _update_input(self):
        if self.irc.can_send:
            self.input.setEnabled(True)
            self.input.setPlaceholderText(f"Send a message as {self.irc.account.username}…")
        else:
            self.input.setEnabled(False)
            self.input.setPlaceholderText("Read-only: log in to chat (see README)")

    def _on_state(self, text: str):
        if text == "login":
            self._update_input()
            return
        self.status.setText(text)
        self.status.setVisible(bool(text))
