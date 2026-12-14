#!/usr/bin/env python3
"""Telegram reminders (1d / 3h / 1h) for scheduled jobs + book-failure alerts."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any

import jobs
import state
import telegram

REMINDERS: tuple[tuple[str, timedelta], ...] = (
    ("1d", timedelta(days=1)),
    ("3h", timedelta(hours=3)),
    ("1h", timedelta(hours=1)),
)


def notify_key(job_id: str, class_date: str, offset: str) -> str:
    return f"ddx:notify:{job_id}:{class_date}:{offset}"


def _claim(key: str, *, ttl_secs: int) -> bool:
    """True once — needs Upstash so CI polls don't re-spam."""
    if not state.configured():
        return True
    ttl = max(60, ttl_secs)
    return state._cmd("SET", key, "1", "NX", "EX", ttl) == "OK"


def _job_next_start(job: jobs.Job, now: datetime) -> datetime:
    start = jobs.next_occurrence(job.weekday, job.time_hhmm, after=now - timedelta(seconds=1))
    if start <= now:
        start = jobs.next_occurrence(job.weekday, job.time_hhmm, after=now)
    return start


def upcoming_scheduled(now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(tz=jobs.MSK)
    out: list[dict[str, Any]] = []
    for job in jobs.load_jobs():
        if not job.enabled:
            continue
        start = _job_next_start(job, now)
        class_date = start.date().isoformat()
        booked = jobs._last_booked(job) == class_date
        out.append(
            {
                "job_id": job.id,
                "club_id": job.club_id,
                "workout_type": job.workout_type,
                "trainer": job.trainer,
                "class_start": start,
                "class_date": class_date,
                "status": "booked" if booked else "scheduled",
                "note": job.note,
            }
        )
    return out


def format_reminder(ev: dict[str, Any], offset: str) -> str:
    start: datetime = ev["class_start"]
    bits = [
        f"⏰ {offset} to training",
        f"{start.strftime('%a %Y-%m-%d %H:%M')} MSK",
        f"{ev.get('workout_type') or 'class'} · {ev.get('trainer') or '—'}",
        f"club {ev.get('club_id')} · {ev.get('status')}",
    ]
    if ev.get("note"):
        bits.append(str(ev["note"]))
    return "\n".join(bits)


def format_failure(report: dict[str, Any]) -> str:
    err = (report.get("response") or {}).get("error") or {}
    row = report.get("row") or {}
    return "\n".join(
        [
            "❌ Booking failed",
            f"job {report.get('job_id')} · {report.get('class_start')}",
            f"{row.get('training') or '—'} · {row.get('trainer') or '—'}",
            f"{err.get('code') or report.get('stage')}: {err.get('message') or report}",
        ]
    )


def run_reminders(*, now: datetime | None = None) -> list[dict[str, Any]]:
    """Send due 1d/3h/1h reminders for scheduled jobs. No-op without Telegram."""
    if os.environ.get("DDX_SKIP_TG_COMMANDS", "").strip() in ("1", "true", "yes"):
        return [{"ok": False, "skipped": "DDX_SKIP_TG_COMMANDS"}]
    if not telegram.configured():
        return []
    now = now or datetime.now(tz=jobs.MSK)
    sent: list[dict[str, Any]] = []
    for ev in upcoming_scheduled(now):
        start: datetime = ev["class_start"]
        if start <= now:
            continue
        for offset, delta in REMINDERS:
            remind_at = start - delta
            if now < remind_at:
                continue
            key = notify_key(ev["job_id"], ev["class_date"], offset)
            ttl = int((start - now).total_seconds()) + 3600
            if not _claim(key, ttl_secs=ttl):
                continue
            text = format_reminder(ev, offset)
            try:
                telegram.send(text)
            except Exception as e:
                sent.append({"ok": False, "error": str(e), "offset": offset, "job_id": ev["job_id"]})
                continue
            sent.append({"offset": offset, "job_id": ev["job_id"], "class_date": ev["class_date"]})
    return sent


def notify_book_failures(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if os.environ.get("DDX_SKIP_TG_COMMANDS", "").strip() in ("1", "true", "yes"):
        return []
    if not telegram.configured():
        return []
    sent: list[dict[str, Any]] = []
    for report in reports:
        if report.get("ok") or report.get("skipped") == "locked":
            continue
        try:
            telegram.send(format_failure(report))
        except Exception as e:
            sent.append({"ok": False, "job_id": report.get("job_id"), "error": str(e)})
            continue
        sent.append({"job_id": report.get("job_id"), "stage": report.get("stage")})
    return sent
