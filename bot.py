#!/usr/bin/env python3
"""Telegram inbound commands via getUpdates (no Serverless)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any

import api
import jobs
import state
import telegram

HELP = """DDX commands:
/help — this text
/bookings — upcoming booked classes (cancellable)
/cancel <n|timetable_id> — cancel one from /bookings
/jobs — scheduled auto-book jobs
/ping — liveness

Commands are handled on the next CI poll (~15m) or via ./ddx bot once"""


def _resolve_tid(token: str, job: jobs.Job, class_start: datetime) -> int | None:
    day = class_start.astimezone(jobs.MSK).date()
    stored = state.get_booking_tid(job.id, day.isoformat())
    if stored is not None:
        return stored
    payload = api.schedule_agenda(
        token,
        job.club_id,
        day.isoformat(),
        day.isoformat(),
        user_id=api.jwt_user_id(token),
    )
    if not api.api_ok(payload):
        return None
    rows = [
        r
        for r in api.flatten_timetables(payload)
        if api.match_row(
            r,
            workout_type=job.workout_type,
            trainer=job.trainer,
            time_hhmm=job.time_hhmm,
        )
    ]
    for r in rows:
        st = api.row_start(r)
        if st and st.astimezone(jobs.MSK).date() == day:
            tid = api.row_id(r)
            if tid is not None:
                state.set_booking_tid(job.id, day.isoformat(), int(tid))
                return int(tid)
    if rows:
        tid = api.row_id(rows[0])
        if tid is not None:
            state.set_booking_tid(job.id, day.isoformat(), int(tid))
            return int(tid)
    return None


def list_upcoming_bookings(token: str, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Booked upcoming classes from scheduled jobs (last_booked_for + timetable)."""
    now = now or datetime.now(tz=jobs.MSK)
    out: list[dict[str, Any]] = []
    for job in jobs.load_jobs():
        if not job.enabled:
            continue
        start = jobs.next_occurrence(job.weekday, job.time_hhmm, after=now - timedelta(seconds=1))
        if start <= now:
            start = jobs.next_occurrence(job.weekday, job.time_hhmm, after=now)
        class_date = start.date().isoformat()
        if jobs._last_booked(job) != class_date:
            continue
        if start <= now:
            continue
        tid = _resolve_tid(token, job, start)
        if tid is None:
            continue
        out.append(
            {
                "n": 0,  # filled below
                "timetable_id": tid,
                "job_id": job.id,
                "class_start": start,
                "class_date": class_date,
                "workout_type": job.workout_type,
                "trainer": job.trainer,
                "club_id": job.club_id,
            }
        )
    out.sort(key=lambda x: x["class_start"])
    for i, row in enumerate(out, start=1):
        row["n"] = i
    return out


def format_bookings(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No upcoming bookings to cancel."
    lines = ["Upcoming bookings ( /cancel <n> ):"]
    for r in rows:
        start: datetime = r["class_start"]
        lines.append(
            f"{r['n']}. {start.strftime('%a %Y-%m-%d %H:%M')} MSK  "
            f"{r.get('workout_type') or 'class'} · {r.get('trainer') or '—'}  "
            f"id={r['timetable_id']}"
        )
    return "\n".join(lines)


def cancel_booking(token: str, *, n: int | None = None, timetable_id: int | None = None) -> str:
    rows = list_upcoming_bookings(token)
    target: dict[str, Any] | None = None
    if n is not None:
        target = next((r for r in rows if r["n"] == n), None)
        if target is None:
            return f"No booking #{n}. Use /bookings."
    elif timetable_id is not None:
        target = next((r for r in rows if r["timetable_id"] == timetable_id), None)
        if target is None:
            # still try raw cancel
            r = api.cancel_booking(token, timetable_id)
            if api.api_ok(r):
                return f"Cancelled timetable {timetable_id}."
            err = r.get("error") or {}
            return f"Cancel failed: {err.get('code')}: {err.get('message')}"
    else:
        return "Usage: /cancel <n> or /cancel <timetable_id>"

    assert target is not None
    tid = int(target["timetable_id"])
    r = api.cancel_booking(token, tid)
    if not api.api_ok(r):
        err = r.get("error") or {}
        return f"Cancel failed: {err.get('code')}: {err.get('message')}"
    state.del_booking_tid(str(target["job_id"]), str(target["class_date"]))
    # Keep last_booked_for so auto-book does not immediately re-book.
    return (
        f"Cancelled #{target['n']} {target.get('workout_type')} "
        f"{target['class_start'].strftime('%Y-%m-%d %H:%M')} (id={tid})."
    )


def format_jobs_list() -> str:
    js = jobs.load_jobs()
    if not js:
        return "No scheduled jobs."
    lines = []
    for j in js:
        last = jobs._last_booked(j) or "—"
        lines.append(
            f"• {j.id}  wd={j.weekday} {j.time_hhmm}  {j.workout_type or ''} · {j.trainer or ''}  last={last}"
        )
    return "\n".join(lines)


def handle_text(token: str, text: str) -> str:
    parts = text.strip().split()
    if not parts:
        return HELP
    cmd = parts[0].split("@", 1)[0].lower()
    if cmd in ("/start", "/help"):
        try:
            telegram.set_my_commands(
                [
                    {"command": "help", "description": "Help"},
                    {"command": "bookings", "description": "Upcoming bookings"},
                    {"command": "cancel", "description": "Cancel booking #n"},
                    {"command": "jobs", "description": "Scheduled jobs"},
                    {"command": "ping", "description": "Liveness"},
                ]
            )
        except Exception:
            pass
        return HELP
    if cmd == "/ping":
        return "pong"
    if cmd == "/jobs":
        return format_jobs_list()
    if cmd == "/bookings":
        return format_bookings(list_upcoming_bookings(token))
    if cmd == "/cancel":
        if len(parts) < 2:
            return "Usage: /cancel <n> or /cancel <timetable_id>\n" + format_bookings(
                list_upcoming_bookings(token)
            )
        raw = parts[1]
        try:
            num = int(raw)
        except ValueError:
            return "Need a number (list index or timetable id)."
        rows = list_upcoming_bookings(token)
        if any(r["n"] == num for r in rows):
            return cancel_booking(token, n=num)
        return cancel_booking(token, timetable_id=num)
    return f"Unknown command.\n{HELP}"


def process_updates(token: str) -> list[dict[str, Any]]:
    """Drain Telegram getUpdates for the allowed chat; reply in-place.

    Safe to call from CI: network errors are returned, not raised.
    Note: Sourcecraft runners often cannot reach api.telegram.org — use
    GitHub Actions `telegram-bot` workflow or `./ddx bot once` locally.
    """
    if os.environ.get("DDX_SKIP_TG_COMMANDS", "").strip() in ("1", "true", "yes"):
        return [{"ok": False, "skipped": "DDX_SKIP_TG_COMMANDS"}]
    if not telegram.configured() or not state.configured():
        return [{"ok": False, "skipped": "telegram_or_upstash_unconfigured"}]
    allowed = str(telegram.allowed_chat_id())
    try:
        offset = state.get_tg_offset()
        updates = telegram.get_updates(offset=offset, long_poll=0)
    except Exception as e:
        return [{"ok": False, "error": f"getUpdates: {e}"}]
    handled: list[dict[str, Any]] = []
    for upd in updates:
        uid = int(upd["update_id"])
        try:
            state.set_tg_offset(uid + 1)
        except Exception as e:
            handled.append({"update_id": uid, "ok": False, "error": f"offset: {e}"})
            continue
        msg = upd.get("message") or {}
        chat = msg.get("chat") or {}
        text = (msg.get("text") or "").strip()
        if not text:
            continue
        if str(chat.get("id")) != allowed:
            continue
        try:
            reply = handle_text(token, text)
            telegram.send(reply, chat_id=str(chat.get("id")))
            handled.append({"ok": True, "update_id": uid, "text": text, "reply": reply[:200]})
        except Exception as e:
            handled.append({"ok": False, "update_id": uid, "text": text, "error": str(e)})
    return handled
