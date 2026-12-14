#!/usr/bin/env python3
"""Telegram inbound commands via getUpdates (no Serverless)."""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from typing import Any

import api
import envfile
import jobs
import state
import telegram

HELP = """DDX commands:
/week — club trainings (7 days) → schedule auto-book
/bookings — your booked classes
/cancel — cancel next booking or recurrent job
/jobs — scheduled auto-book jobs
/ping — liveness

Menu buttons + inline submenus. Local timer polls ~1m."""

BOT_COMMANDS = [
    {"command": "help", "description": "Help + menu"},
    {"command": "week", "description": "Week schedule → add auto-book"},
    {"command": "bookings", "description": "Upcoming bookings"},
    {"command": "cancel", "description": "Cancel next or recurrent"},
    {"command": "jobs", "description": "Scheduled jobs"},
    {"command": "ping", "description": "Liveness"},
]

_MENU_LABELS = {
    "bookings": "/bookings",
    "cancel": "/cancel",
    "jobs": "/jobs",
    "help": "/help",
    "ping": "/ping",
    "week": "/week",
    "schedule": "/week",
    "menu": "/help",
}

def queue_ddx_cmds() -> bool:
    return os.environ.get("DDX_TG_QUEUE_DDX", "").strip() in ("1", "true", "yes")


def needs_ddx_text(text: str) -> bool:
    """Slash/menu commands that must hit DDX (queue on GHA)."""
    t = normalize_text(text)
    cmd = _cmd_name(t)
    if cmd in ("/bookings", "/week"):
        return True
    if cmd == "/cancel":
        return len(t.split()) >= 2
    return False


def club_id() -> int:
    raw = envfile.get("DDX_CLUB_ID") or os.environ.get("DDX_CLUB_ID") or "553"
    return int(raw)


def main_keyboard() -> dict[str, Any]:
    return {
        "keyboard": [
            [{"text": "Week"}, {"text": "Bookings"}],
            [{"text": "Cancel"}, {"text": "Jobs"}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def cancel_menu_keyboard() -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "Next booking", "callback_data": "cn"},
                {"text": "Recurrent job", "callback_data": "cr"},
            ]
        ]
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
    lines.append([{"text": "« Cancel menu", "callback_data": "cm"}])
    return {"inline_keyboard": lines}


def recurrent_cancel_keyboard(js: list[jobs.Job]) -> dict[str, Any] | None:
    if not js:
        return None
    lines: list[list[dict[str, str]]] = []
    for j in js[:12]:
        label = (j.workout_type or j.trainer or j.id)[:18]
        lines.append([{"text": f"Stop {label}", "callback_data": f"cj:{j.id}"}])
    lines.append([{"text": "« Cancel menu", "callback_data": "cm"}])
    return {"inline_keyboard": lines}


def week_days_keyboard(*, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(tz=jobs.MSK)
    start = now.astimezone(jobs.MSK).date()
    row: list[dict[str, str]] = []
    lines: list[list[dict[str, str]]] = []
    for i in range(7):
        d = start + timedelta(days=i)
        row.append({"text": d.strftime("%a %d"), "callback_data": f"wd:{d.isoformat()}"})
        if len(row) == 4:
            lines.append(row)
            row = []
    if row:
        lines.append(row)
    return {"inline_keyboard": lines}


def day_schedule_keyboard(day: str, picks: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not picks:
        return {"inline_keyboard": [[{"text": "« Week", "callback_data": "w"}]]}
    lines: list[list[dict[str, str]]] = []
    row: list[dict[str, str]] = []
    for p in picks[:24]:
        row.append({"text": f"Add #{p['n']}", "callback_data": f"a:{day}:{p['n']}"})
        if len(row) == 3:
            lines.append(row)
            row = []
    if row:
        lines.append(row)
    lines.append([{"text": "« Week", "callback_data": "w"}])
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
                "n": 0,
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
    lines = ["Upcoming bookings:"]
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
    lines = ["Auto-book jobs:"]
    for j in js:
        last = jobs._last_booked(j) or "—"
        en = "on" if j.enabled else "off"
        lines.append(
            f"• {j.id} [{en}] wd={j.weekday} {j.time_hhmm}  "
            f"{j.workout_type or ''} · {j.trainer or ''}  last={last}"
        )
    return "\n".join(lines)


def find_similar_job(
    *,
    club: int,
    weekday: int,
    time_hhmm: str,
    workout_type: str | None,
    trainer: str | None,
) -> jobs.Job | None:
    for j in jobs.load_jobs():
        if j.club_id != club or j.weekday != weekday or j.time_hhmm != time_hhmm:
            continue
        if workout_type and j.workout_type and workout_type.casefold() == j.workout_type.casefold():
            return j
        if trainer and j.trainer and trainer.casefold() in j.trainer.casefold():
            return j
        if not workout_type and not trainer:
            return j
        if workout_type and not j.workout_type and trainer and not j.trainer:
            return j
    return None


def list_day_trainings(token: str, day: str) -> tuple[str, list[dict[str, Any]]]:
    """Fetch one club day; cache picks in Redis for Add #n callbacks."""
    club = club_id()
    payload = api.schedule_agenda(
        token, club, day, day, user_id=api.jwt_user_id(token), count=50
    )
    if not api.api_ok(payload):
        return f"Schedule failed for {day}: HTTP {payload.get('_http_status')}", []
    day_d = date.fromisoformat(day)
    picks: list[dict[str, Any]] = []
    lines = [f"Club {club} · {day_d.strftime('%a %Y-%m-%d')} — tap Add #n to auto-book weekly:"]
    n = 0
    for r in api.flatten_timetables(payload):
        st = api.row_start(r)
        if not st:
            continue
        local = st.astimezone(jobs.MSK)
        if local.date() != day_d:
            continue
        tid = api.row_id(r)
        if tid is None:
            continue
        n += 1
        name = api.row_training_name(r)
        trainer = api.row_trainer_name(r)
        free = api.row_free_seats(r)
        seats = r.get("count_seats")
        free_s = f"{free}/{seats}" if free is not None else "?"
        lines.append(f"{n}. {local.strftime('%H:%M')}  {free_s:>5}  {name} · {trainer}")
        picks.append(
            {
                "n": n,
                "timetable_id": int(tid),
                "club_id": club,
                "weekday": local.weekday(),
                "time_hhmm": local.strftime("%H:%M"),
                "workout_type": name,
                "trainer": trainer,
            }
        )
    if not picks:
        lines.append("(no classes)")
    if state.configured():
        state.set_json(state.week_day_key(day), picks, ttl_secs=86400)
    return "\n".join(lines), picks


def schedule_from_pick(day: str, n: int) -> str:
    picks = state.get_json(state.week_day_key(day)) if state.configured() else None
    if not isinstance(picks, list):
        return "List expired — open Week → day again."
    pick = next((p for p in picks if int(p.get("n") or 0) == n), None)
    if not pick:
        return f"No #{n} on {day}. Open the day again."
    club = int(pick["club_id"])
    weekday = int(pick["weekday"])
    time_hhmm = str(pick["time_hhmm"])
    wtype = str(pick.get("workout_type") or "") or None
    trainer = str(pick.get("trainer") or "") or None
    existing = find_similar_job(
        club=club, weekday=weekday, time_hhmm=time_hhmm, workout_type=wtype, trainer=trainer
    )
    if existing:
        return (
            f"Already scheduled as {existing.id}: wd={existing.weekday} {existing.time_hhmm} "
            f"{existing.workout_type or ''} · {existing.trainer or ''}"
        )
    job = jobs.add_job(
        club_id=club,
        weekday=weekday,
        time_hhmm=time_hhmm,
        workout_type=wtype,
        trainer=trainer,
        note=f"bot week {day}",
    )
    window = jobs.due_window(job)
    nxt = window[1].isoformat() if window else "?"
    return (
        f"Scheduled {job.id}: every wd={weekday} {time_hhmm} "
        f"{wtype or ''} · {trainer or ''}\nNext class {nxt}"
    )


def stop_recurrent(job_id: str) -> str:
    js = jobs.load_jobs()
    hit = next((j for j in js if j.id == job_id), None)
    if hit is None:
        return f"No job {job_id}."
    ok = jobs.remove_job(job_id)
    if not ok:
        return f"Failed to remove {job_id}."
    return (
        f"Removed recurrent {job_id}: wd={hit.weekday} {hit.time_hhmm} "
        f"{hit.workout_type or ''} · {hit.trainer or ''}\n"
        "(Existing next booking kept — use Cancel → Next booking to drop it.)"
    )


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
    if cmd == "/week":
        body = "Week schedule — pick a day:"
        return body, week_days_keyboard()
    if cmd == "/bookings":
        rows = list_upcoming_bookings(token)
        return format_bookings(rows), cancel_inline_keyboard(rows)
    if cmd == "/cancel":
        if len(parts) >= 2:
            rows = list_upcoming_bookings(token)
            raw = parts[1]
            try:
                num = int(raw)
            except ValueError:
                return "Need a number (list index or timetable id).", cancel_menu_keyboard()
            if any(r["n"] == num for r in rows):
                return cancel_booking(token, n=num), cancel_menu_keyboard()
            return cancel_booking(token, timetable_id=num), cancel_menu_keyboard()
        return "Cancel — choose what to stop:", cancel_menu_keyboard()
    return f"Unknown command.\n{HELP}", main_keyboard()


def handle_text(token: str, text: str) -> str:
    """Compat: text-only reply."""
    return handle(token, text)[0]


def handle_callback(token: str, data: str) -> tuple[str, dict[str, Any] | None]:
    data = (data or "").strip()
    if data in ("cm", "cancel"):
        return "Cancel — choose what to stop:", cancel_menu_keyboard()
    if data == "cn":
        rows = list_upcoming_bookings(token)
        return format_bookings(rows), cancel_inline_keyboard(rows)
    if data == "cr":
        js = [j for j in jobs.load_jobs() if j.enabled]
        if not js:
            return "No recurrent jobs.", cancel_menu_keyboard()
        return "Stop recurrent auto-book:", recurrent_cancel_keyboard(js)
    if data.startswith("cj:"):
        return stop_recurrent(data[3:]), cancel_menu_keyboard()
    if data.startswith("c:"):
        try:
            n = int(data[2:])
        except ValueError:
            return "Bad cancel button.", None
        return cancel_booking(token, n=n), cancel_menu_keyboard()
    if data == "w":
        return "Week schedule — pick a day:", week_days_keyboard()
    if data.startswith("wd:"):
        day = data[3:]
        try:
            date.fromisoformat(day)
        except ValueError:
            return "Bad day.", week_days_keyboard()
        body, picks = list_day_trainings(token, day)
        return body, day_schedule_keyboard(day, picks)
    if data.startswith("a:"):
        # a:YYYY-MM-DD:N
        rest = data[2:]
        try:
            day, n_s = rest.rsplit(":", 1)
            n = int(n_s)
            date.fromisoformat(day)
        except ValueError:
            return "Bad Add button.", week_days_keyboard()
        return schedule_from_pick(day, n), week_days_keyboard()
    return "Unknown button.", main_keyboard()


def _cmd_name(text: str) -> str:
    parts = normalize_text(text).split()
    if not parts:
        return ""
    return parts[0].split("@", 1)[0].lower()


def _ddx_callback(data: str) -> bool:
    """True if callback needs DDX API (queue on GHA)."""
    if data == "cn" or data.startswith(("wd:", "a:")):
        return True
    # c:N cancel booking — not cj: (recurrent job id, Redis-only)
    return data.startswith("c:") and not data.startswith("cj:")


def _callback_queue_text(data: str) -> str:
    """Synthetic slash command so Sourcecraft drain can replay via handle()."""
    if data.startswith("c:"):
        return f"/cancel {data[2:]}"
    if data == "cn":
        return "/bookings"
    if data == "w" or data.startswith("wd:") or data.startswith("a:"):
        # drain uses handle_callback path via special inbox marker
        return f"__cb__:{data}"
    return f"__cb__:{data}"


def _send_reply(chat_id: str, text: str, markup: dict[str, Any] | None = None) -> None:
    telegram.send(text, chat_id=chat_id, reply_markup=markup)


def process_updates(token: str) -> list[dict[str, Any]]:
    """Drain Telegram getUpdates for the allowed chat; reply in-place."""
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
                if queue_ddx_cmds() and _ddx_callback(data):
                    state.tg_inbox_push(
                        json.dumps(
                            {
                                "chat_id": str(chat.get("id")),
                                "text": _callback_queue_text(data),
                            },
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
            if queue_ddx_cmds() and needs_ddx_text(text):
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
            if text.startswith("__cb__:"):
                reply, markup = handle_callback(token, text[7:])
            else:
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
