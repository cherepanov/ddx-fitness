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
