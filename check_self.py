#!/usr/bin/env python3
"""Minimal self-check — fails if core booking-window / match logic breaks."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import api
import bot
import jobs
import notify
import state

MSK = timezone(timedelta(hours=3))


def main() -> None:
    start = datetime(2026, 12, 14, 18, 0, tzinfo=MSK)  # Monday
    assert start.weekday() == 0
    open_at = jobs.booking_open_at(start)
    assert open_at == start - timedelta(hours=24)

    nxt = jobs.next_occurrence(0, "18:00", after=datetime(2026, 12, 10, 12, 0, tzinfo=MSK))
    assert nxt == start

    row = {
        "id": 42,
        "club_start_time": start.isoformat(),
        "booking_start_at": open_at.isoformat(),
        "group_training": {"name": "Пилатес утро"},
        "employee": {"first_name": "Анна", "last_name": "Иванова"},
        "free_seats": 3,
    }
    assert api.row_id(row) == 42
    assert api.match_row(row, workout_type="пилатес", trainer="иванова", time_hhmm="18:00")
    assert not api.match_row(row, workout_type="йога")
    s = api.summarize_row(row)
    assert s["id"] == 42 and s["free_seats"] == 3

    flat = api.flatten_timetables({"data": [{"time_tables": [row]}]})
    assert flat == [row]

    assert api.already_booked_response({"error": "already_booked"})
    assert not api.already_booked_response({"_http_status": 200, "data": []})

    assert state.last_booked_key("abc") == "ddx:job:abc:last_booked_for"
    assert state.lock_key("abc", "2026-12-16") == "ddx:lock:abc:2026-12-16"
    assert state.JOBS_KEY == "ddx:jobs"

    # load_jobs prefers in-memory parse helper
    parsed = jobs._jobs_from_raw(
        [{"id": "t", "club_id": 1, "weekday": 0, "time_hhmm": "10:00"}]
    )
    assert parsed[0].id == "t" and parsed[0].club_id == 1

    assert state.booking_tid_key("j1", "2026-12-15") == "ddx:job:j1:timetable:2026-12-15"
    assert state.TG_INBOX == "ddx:tg:inbox" and state.TG_OUTBOX == "ddx:tg:outbox"
    assert "cancel" in bot.HELP
    assert bot.needs_ddx_text("/bookings") and bot.needs_ddx_text("/week")
    assert not bot.needs_ddx_text("/cancel")  # submenu only
    assert bot.needs_ddx_text("/cancel 1")
    assert bot.normalize_text("Week") == "/week"
    assert bot.main_keyboard()["keyboard"][0][0]["text"] == "Week"
    assert bot.cancel_menu_keyboard()["inline_keyboard"][0][0]["callback_data"] == "cn"
    assert bot.cancel_inline_keyboard([{"n": 1}])["inline_keyboard"][0][0]["callback_data"] == "c:1"
    assert bot.cancel_inline_keyboard([]) is None
    assert bot.week_days_keyboard()["inline_keyboard"][0][0]["callback_data"].startswith("wd:")

    assert notify.notify_key("j1", "2026-12-15", "1h") == "ddx:notify:j1:2026-12-15:1h"
    assert [o for o, _ in notify.REMINDERS] == ["1d", "3h", "1h"]
    fake = {
        "job_id": "j1",
        "club_id": 553,
        "workout_type": "YOGA",
        "trainer": "Test",
        "class_start": start,
        "status": "scheduled",
        "note": "",
    }
    assert "1h to training" in notify.format_reminder(fake, "1h")
    assert "Booking failed" in notify.format_failure(
        {"job_id": "j1", "class_start": start.isoformat(), "stage": "book", "row": {}, "response": {"error": {"code": "x", "message": "y"}}}
    )

    # report alignment: OTP default + filters wrapper exist
    assert api.request_otp.__defaults__ is None  # kw-only
    assert api.request_otp.__kwdefaults__["template"] == "authorization_code"
    assert callable(api.training_agenda_filters)

    print("check_self: ok")


if __name__ == "__main__":
    main()
