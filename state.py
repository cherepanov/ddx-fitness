#!/usr/bin/env python3
"""Upstash Redis REST state for auto-book (last_booked_for + short locks)."""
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
    return bool(_env("UPSTASH_REDIS_REST_URL") and _env("UPSTASH_REDIS_REST_TOKEN"))


def _base() -> tuple[str, str]:
    url = _env("UPSTASH_REDIS_REST_URL").rstrip("/")
    token = _env("UPSTASH_REDIS_REST_TOKEN")
    if not url or not token:
        raise RuntimeError("UPSTASH_REDIS_REST_URL / UPSTASH_REDIS_REST_TOKEN required")
    return url, token


def _cmd(*parts: str | int) -> Any:
    url, token = _base()
    path = "/".join(urllib.parse.quote(str(p), safe="") for p in parts)
    req = urllib.request.Request(
        f"{url}/{path}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            payload = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode() if e.fp else ""
        raise RuntimeError(f"upstash HTTP {e.code}: {body}") from e
    if isinstance(payload, dict) and "error" in payload:
        raise RuntimeError(f"upstash error: {payload['error']}")
    return payload.get("result") if isinstance(payload, dict) else payload


def last_booked_key(job_id: str) -> str:
    return f"ddx:job:{job_id}:last_booked_for"


def lock_key(job_id: str, class_date: str) -> str:
    return f"ddx:lock:{job_id}:{class_date}"


def get_last_booked(job_id: str) -> str | None:
    if not configured():
        return None
    v = _cmd("GET", last_booked_key(job_id))
    return str(v) if v is not None else None


def set_last_booked(job_id: str, class_date: str) -> None:
    _cmd("SET", last_booked_key(job_id), class_date)


def try_lock(job_id: str, class_date: str, *, ttl_secs: int = 120) -> bool:
    """SET NX EX — True if we own the lock."""
    # Upstash REST: SET key value NX EX ttl
    result = _cmd("SET", lock_key(job_id, class_date), "1", "NX", "EX", ttl_secs)
    return result == "OK"


def get_secret(name: str) -> str | None:
    if not configured():
        return None
    v = _cmd("GET", f"ddx:secret:{name}")
    return str(v) if v is not None else None


def set_secret(name: str, value: str) -> None:
    _cmd("SET", f"ddx:secret:{name}", value)


JOBS_KEY = "ddx:jobs"


def get_jobs_json() -> str | None:
    """Raw JSON list of jobs, or None if key missing / Upstash unset."""
    if not configured():
        return None
    v = _cmd("GET", JOBS_KEY)
    return str(v) if v is not None else None


def set_jobs_json(raw: str) -> None:
    _cmd("SET", JOBS_KEY, raw)


def booking_tid_key(job_id: str, class_date: str) -> str:
    return f"ddx:job:{job_id}:timetable:{class_date}"


def get_booking_tid(job_id: str, class_date: str) -> int | None:
    if not configured():
        return None
    v = _cmd("GET", booking_tid_key(job_id, class_date))
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def set_booking_tid(job_id: str, class_date: str, timetable_id: int) -> None:
    _cmd("SET", booking_tid_key(job_id, class_date), str(timetable_id))


def del_booking_tid(job_id: str, class_date: str) -> None:
    if not configured():
        return
    _cmd("DEL", booking_tid_key(job_id, class_date))


def tg_offset_key() -> str:
    return "ddx:tg:update_offset"


def get_tg_offset() -> int:
    if not configured():
        return 0
    v = _cmd("GET", tg_offset_key())
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def set_tg_offset(offset: int) -> None:
    _cmd("SET", tg_offset_key(), str(offset))


TG_INBOX = "ddx:tg:inbox"
TG_OUTBOX = "ddx:tg:outbox"


def tg_inbox_push(raw: str) -> None:
    _cmd("RPUSH", TG_INBOX, raw)


def tg_inbox_pop() -> str | None:
    if not configured():
        return None
    v = _cmd("LPOP", TG_INBOX)
    return str(v) if v is not None else None


def tg_outbox_push(raw: str) -> None:
    _cmd("RPUSH", TG_OUTBOX, raw)


def tg_outbox_pop() -> str | None:
    if not configured():
        return None
    v = _cmd("LPOP", TG_OUTBOX)
    return str(v) if v is not None else None


def set_json(key: str, value: Any, *, ttl_secs: int | None = None) -> None:
    raw = json.dumps(value, ensure_ascii=False)
    if ttl_secs is not None:
        _cmd("SET", key, raw, "EX", int(ttl_secs))
    else:
        _cmd("SET", key, raw)


def get_json(key: str) -> Any | None:
    if not configured():
        return None
    v = _cmd("GET", key)
    if v is None:
        return None
    try:
        return json.loads(str(v))
    except json.JSONDecodeError:
        return None


def week_day_key(day: str) -> str:
    return f"ddx:tg:week:{day}"
