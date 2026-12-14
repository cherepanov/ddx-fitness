#!/usr/bin/env python3
"""Minimal Telegram Bot API helper (stdlib only)."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import envfile


def _env(name: str) -> str:
    return (os.environ.get(name) or envfile.get(name) or "").strip()


def configured() -> bool:
    return bool(_env("TELEGRAM_BOT_TOKEN") and _env("TELEGRAM_CHAT_ID"))


def send(text: str, *, chat_id: str | None = None) -> dict[str, Any]:
    token = _env("TELEGRAM_BOT_TOKEN")
    chat = chat_id or _env("TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID required")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body = urllib.parse.urlencode(
        {"chat_id": chat, "text": text, "disable_web_page_preview": "1"}
    ).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        err = e.read().decode() if e.fp else ""
        raise RuntimeError(f"telegram HTTP {e.code}: {err}") from e
