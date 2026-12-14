#!/usr/bin/env python3
"""Minimal Telegram Bot API helper (stdlib only)."""
from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import envfile

# Prefer IPv4 — many runners resolve AAAA first and get "Network is unreachable".
_orig_getaddrinfo = socket.getaddrinfo


def _ipv4_first_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if isinstance(host, str) and host.endswith("telegram.org"):
        family = socket.AF_INET
    return _orig_getaddrinfo(host, port, family, type, proto, flags)


socket.getaddrinfo = _ipv4_first_getaddrinfo  # type: ignore[assignment]


def _env(name: str) -> str:
    return (os.environ.get(name) or envfile.get(name) or "").strip()


def configured() -> bool:
    return bool(_env("TELEGRAM_BOT_TOKEN") and _env("TELEGRAM_CHAT_ID"))


def bot_token() -> str:
    t = _env("TELEGRAM_BOT_TOKEN")
    if not t:
        raise RuntimeError("TELEGRAM_BOT_TOKEN required")
    return t


def allowed_chat_id() -> str:
    return _env("TELEGRAM_CHAT_ID")


def _api(method: str, *, timeout: float = 20, **params: Any) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{bot_token()}/{method}"
    body = urllib.parse.urlencode(
        {k: v for k, v in params.items() if v is not None}
    ).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        err = e.read().decode() if e.fp else ""
        raise RuntimeError(f"telegram HTTP {e.code}: {err}") from e


def send(text: str, *, chat_id: str | None = None) -> dict[str, Any]:
    chat = chat_id or allowed_chat_id()
    if not chat:
        raise RuntimeError("TELEGRAM_CHAT_ID required")
    return _api("sendMessage", chat_id=chat, text=text, disable_web_page_preview="1")


def get_updates(*, offset: int = 0, timeout: int = 0) -> list[dict[str, Any]]:
    r = _api("getUpdates", offset=offset, timeout=timeout, allowed_updates=json.dumps(["message"]))
    if not r.get("ok"):
        raise RuntimeError(f"getUpdates failed: {r}")
    return list(r.get("result") or [])


def set_my_commands(commands: list[dict[str, str]]) -> dict[str, Any]:
    return _api("setMyCommands", commands=json.dumps(commands))
