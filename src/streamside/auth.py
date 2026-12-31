"""Where the chat login comes from.

Order: environment variables, streamside's own account file, then an
existing Chatterino login (native or Flatpak). Without any of these the
chat is read-only (anonymous).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "streamside"
ACCOUNT_FILE = CONFIG_DIR / "account.json"

_CHATTERINO_SETTINGS = [
    Path.home() / "Library/Application Support/chatterino/Settings/settings.json",  # macOS
    Path.home() / ".local/share/chatterino/Settings/settings.json",
    Path.home() / ".var/app/com.chatterino.chatterino/data/chatterino/Settings/settings.json",
]


@dataclass
class Account:
    username: str
    token: str
    source: str


def _from_env() -> Account | None:
    user, token = os.environ.get("STREAMSIDE_USER"), os.environ.get("STREAMSIDE_TOKEN")
    if user and token:
        return Account(user.lower(), token.removeprefix("oauth:"), "environment")
    return None


def _from_file() -> Account | None:
    try:
        data = json.loads(ACCOUNT_FILE.read_text())
        return Account(data["username"].lower(), data["token"].removeprefix("oauth:"), "account.json")
    except (OSError, ValueError, KeyError):
        return None


def _from_chatterino() -> Account | None:
    for path in _CHATTERINO_SETTINGS:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        accounts = data.get("accounts", {})
        current = accounts.get("current")
        for key, acc in accounts.items():
            if not key.startswith("uid") or not isinstance(acc, dict):
                continue
            if current and acc.get("username") != current:
                continue
            token = acc.get("oauthToken")
            if token and acc.get("username"):
                return Account(acc["username"].lower(), token, "Chatterino")
    return None


def load_account() -> Account | None:
    for source in (_from_env, _from_file, _from_chatterino):
        account = source()
        if account:
            return account
    return None
