#!/usr/bin/env python3
"""Telegram inbound commands via getUpdates (no Serverless)."""
from __future__ import annotations

import json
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

Use the menu buttons or /commands. Local timer polls ~1m."""

BOT_COMMANDS = [
    {"command": "help", "description": "Help + menu"},
    {"command": "bookings", "description": "Upcoming bookings"},
    {"command": "cancel", "description": "Cancel booking #n"},
    {"command": "jobs", "description": "Scheduled jobs"},
    {"command": "ping", "description": "Liveness"},
]

# Reply-keyboard labels → slash commands
_MENU_LABELS = {
    "bookings": "/bookings",
    "cancel": "/cancel",
    "jobs": "/jobs",
    "help": "/help",
    "ping": "/ping",
    "menu": "/help",
}

# Commands that hit mobileapi.ddxfitness.ru (GHA is often WAF-blocked).
_DDX_CMDS = frozenset({"/bookings", "/cancel"})


def queue_ddx_cmds() -> bool:
    return os.environ.get("DDX_TG_QUEUE_DDX", "").strip() in ("1", "true", "yes")


def main_keyboard() -> dict[str, Any]:
    return {
        "keyboard": [
            [{"text": "Bookings"}, {"text": "Cancel"}],
            [{"text": "Jobs"}, {"text": "Help"}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def cancel_inline_keyboard(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    lines: list[list[dict[str, str]]] = []
    row: list[dict[str, str]] = []
    for r in rows[:8]:
        row.append({"text": f"Cancel #{r['n']}", "callback_data": f"c:{r['n']}"})
        if len(row) == 2:
            lines.append(row)
            row = []
    if row:
        lines.append(row)
    return {"inline_keyboard": lines}


def ensure_bot_commands() -> None:
    try:
        telegram.set_my_commands(BOT_COMMANDS)
    except Exception:
        pass


def normalize_text(text: str) -> str:
    t = text.strip()
    if not t:
        return t
    mapped = _MENU_LABELS.get(t.lower())
    return mapped if mapped else t


def _resolve_tid(token: str, job: jobs.Job, class_start: datetime) -> int | None:
    day = class_start.astimezone(jobs.MSK).date()
    stored = state.get_booking_tid(job.id, day.isoformat())
    if stored is not None:
        # 0 = cancelled for this date (keep last_booked so auto-book won't rebook).
        if stored <= 0:
            return None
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
            return _cancel_fail(r)
    else:
        return "Usage: /cancel <n> or /cancel <timetable_id>"

    assert target is not None
    tid = int(target["timetable_id"])
    r = api.cancel_booking(token, tid)
    if not api.api_ok(r):
        return _cancel_fail(r)
    # Sentinel 0 = cancelled; keep last_booked_for so auto-book does not re-book.
    state.set_booking_tid(str(target["job_id"]), str(target["class_date"]), 0)
    return (
        f"Cancelled #{target['n']} {target.get('workout_type')} "
        f"{target['class_start'].strftime('%Y-%m-%d %H:%M')} (id={tid})."
    )


def _cancel_fail(r: dict[str, Any]) -> str:
    err = r.get("error") if isinstance(r.get("error"), dict) else {}
    code = err.get("code") if err else None
    msg = err.get("message") if err else None
    if not code and not msg:
        raw = str(r.get("raw") or r.get("data") or "")[:180]
        return f"Cancel failed: HTTP {r.get('_http_status')} {raw or r}"
    return f"Cancel failed: {code}: {msg}"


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


def handle(token: str, text: str) -> tuple[str, dict[str, Any] | None]:
    """Return (reply_text, optional Telegram reply_markup)."""
    text = normalize_text(text)
    parts = text.split()
    if not parts:
        ensure_bot_commands()
        return HELP, main_keyboard()
    cmd = parts[0].split("@", 1)[0].lower()
    if cmd in ("/start", "/help"):
        ensure_bot_commands()
        return HELP, main_keyboard()
    if cmd == "/ping":
        return "pong", None
    if cmd == "/jobs":
        return format_jobs_list(), None
    if cmd == "/bookings":
        rows = list_upcoming_bookings(token)
        return format_bookings(rows), cancel_inline_keyboard(rows)
    if cmd == "/cancel":
        rows = list_upcoming_bookings(token)
        if len(parts) < 2:
            body = "Tap a button or /cancel <n>\n" + format_bookings(rows)
            return body, cancel_inline_keyboard(rows)
        raw = parts[1]
        try:
            num = int(raw)
        except ValueError:
            return "Need a number (list index or timetable id).", cancel_inline_keyboard(rows)
        if any(r["n"] == num for r in rows):
            return cancel_booking(token, n=num), None
        return cancel_booking(token, timetable_id=num), None
    return f"Unknown command.\n{HELP}", main_keyboard()


def handle_text(token: str, text: str) -> str:
    """Compat: text-only reply."""
    return handle(token, text)[0]


def handle_callback(token: str, data: str) -> tuple[str, dict[str, Any] | None]:
    data = (data or "").strip()
    if data.startswith("c:"):
        try:
            n = int(data[2:])
        except ValueError:
            return "Bad cancel button.", None
        return cancel_booking(token, n=n), None
    return "Unknown button.", main_keyboard()


def _cmd_name(text: str) -> str:
    parts = normalize_text(text).split()
    if not parts:
        return ""
    return parts[0].split("@", 1)[0].lower()


def _send_reply(chat_id: str, text: str, markup: dict[str, Any] | None = None) -> None:
    telegram.send(text, chat_id=chat_id, reply_markup=markup)


def process_updates(token: str) -> list[dict[str, Any]]:
    """Drain Telegram getUpdates for the allowed chat; reply in-place.

    Safe to call from CI: network errors are returned, not raised.
    Note: Sourcecraft runners often cannot reach api.telegram.org — use
    GitHub Actions `telegram-bot` workflow or `./ddx bot once` locally.
    With DDX_TG_QUEUE_DDX=1, /bookings+/cancel go to Upstash for Sourcecraft.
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
        try:
            cq = upd.get("callback_query")
            if cq:
                chat = (cq.get("message") or {}).get("chat") or {}
                if str(chat.get("id")) != allowed:
                    continue
                data = str(cq.get("data") or "")
                cmd_like = f"/cancel {data[2:]}" if data.startswith("c:") else data
                if queue_ddx_cmds() and data.startswith("c:"):
                    state.tg_inbox_push(
                        json.dumps(
                            {"chat_id": str(chat.get("id")), "text": cmd_like},
                            ensure_ascii=False,
                        )
                    )
                    reply, markup = (
                        "Queued — Sourcecraft will run it; result within ~15m (SC) + next TG poll.",
                        None,
                    )
                else:
                    reply, markup = handle_callback(token, data)
                try:
                    telegram.answer_callback_query(str(cq.get("id") or ""))
                except Exception:
                    pass
                _send_reply(str(chat.get("id")), reply, markup)
                handled.append(
                    {"ok": True, "update_id": uid, "text": f"callback:{data}", "reply": reply[:200]}
                )
                continue

            msg = upd.get("message") or {}
            chat = msg.get("chat") or {}
            text = (msg.get("text") or "").strip()
            if not text:
                continue
            if str(chat.get("id")) != allowed:
                continue
            cmd = _cmd_name(text)
            if queue_ddx_cmds() and cmd in _DDX_CMDS:
                state.tg_inbox_push(
                    json.dumps(
                        {"chat_id": str(chat.get("id")), "text": normalize_text(text)},
                        ensure_ascii=False,
                    )
                )
                reply, markup = (
                    "Queued — Sourcecraft will run it; result within ~15m (SC) + next TG poll.",
                    None,
                )
            else:
                reply, markup = handle(token, text)
            _send_reply(str(chat.get("id")), reply, markup)
            handled.append({"ok": True, "update_id": uid, "text": text, "reply": reply[:200]})
        except Exception as e:
            handled.append({"ok": False, "update_id": uid, "error": str(e)})
    return handled


def drain_inbox(token: str) -> list[dict[str, Any]]:
    """Execute queued DDX Telegram commands (Sourcecraft). Replies go to outbox."""
    if not state.configured():
        return [{"ok": False, "skipped": "upstash_unconfigured"}]
    out: list[dict[str, Any]] = []
    while True:
        raw = state.tg_inbox_pop()
        if raw is None:
            break
        try:
            item = json.loads(raw)
            text = str(item.get("text") or "")
            chat_id = str(item.get("chat_id") or telegram.allowed_chat_id())
            reply, markup = handle(token, text)
            payload: dict[str, Any] = {"chat_id": chat_id, "text": reply}
            if markup is not None:
                payload["reply_markup"] = markup
            state.tg_outbox_push(json.dumps(payload, ensure_ascii=False))
            out.append({"ok": True, "text": text, "reply": reply[:200]})
        except Exception as e:
            out.append({"ok": False, "raw": str(raw)[:120], "error": str(e)})
    return out


def flush_outbox() -> list[dict[str, Any]]:
    """Send queued Telegram replies (GHA / local)."""
    if not telegram.configured() or not state.configured():
        return [{"ok": False, "skipped": "telegram_or_upstash_unconfigured"}]
    if os.environ.get("DDX_SKIP_TG_COMMANDS", "").strip() in ("1", "true", "yes"):
        return [{"ok": False, "skipped": "DDX_SKIP_TG_COMMANDS"}]
    sent: list[dict[str, Any]] = []
    while True:
        raw = state.tg_outbox_pop()
        if raw is None:
            break
        try:
            item = json.loads(raw)
            chat_id = str(item.get("chat_id") or telegram.allowed_chat_id())
            text = str(item.get("text") or "")
            markup = item.get("reply_markup")
            if markup is not None and not isinstance(markup, dict):
                markup = None
            _send_reply(chat_id, text, markup)
            sent.append({"ok": True, "reply": text[:200]})
        except Exception as e:
            sent.append({"ok": False, "raw": str(raw)[:120], "error": str(e)})
    return sent
