#!/usr/bin/env python3
"""Minimal Telegram Bot API helper (stdlib only)."""
from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import urllib.parse
from typing import Any

import envfile

_TG_HOST = "api.telegram.org"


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


def _resolve_ipv4(host: str) -> str:
    infos = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    if not infos:
        raise RuntimeError(f"no IPv4 for {host}")
    return infos[0][4][0]


def _api(method: str, *, http_timeout: float = 30, **params: Any) -> dict[str, Any]:
    """POST to Bot API over IPv4 (Host header), avoiding AAAA unreachable paths."""
    body = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}).encode()
    path = f"/bot{bot_token()}/{method}"
    ip = _resolve_ipv4(_TG_HOST)
    ctx = ssl.create_default_context()
    conn = http.client.HTTPSConnection(ip, 443, timeout=http_timeout, context=ctx)
    try:
        conn.request(
            "POST",
            path,
            body=body,
            headers={
                "Host": _TG_HOST,
                "Content-Type": "application/x-www-form-urlencoded",
                "Content-Length": str(len(body)),
            },
        )
        resp = conn.getresponse()
        raw = resp.read().decode()
        if resp.status >= 400:
            raise RuntimeError(f"telegram HTTP {resp.status}: {raw}")
        return json.loads(raw)
    finally:
        conn.close()


def send(text: str, *, chat_id: str | None = None) -> dict[str, Any]:
    chat = chat_id or allowed_chat_id()
    if not chat:
        raise RuntimeError("TELEGRAM_CHAT_ID required")
    return _api("sendMessage", chat_id=chat, text=text, disable_web_page_preview="1")


def get_updates(*, offset: int = 0, long_poll: int = 0) -> list[dict[str, Any]]:
    # long_poll is Telegram's timeout=; HTTP timeout must stay > 0 separately.
    r = _api(
        "getUpdates",
        http_timeout=max(30, long_poll + 10),
        offset=offset,
        timeout=long_poll,
        allowed_updates=json.dumps(["message"]),
    )
    if not r.get("ok"):
        raise RuntimeError(f"getUpdates failed: {r}")
    return list(r.get("result") or [])


def set_my_commands(commands: list[dict[str, str]]) -> dict[str, Any]:
    return _api("setMyCommands", commands=json.dumps(commands))
