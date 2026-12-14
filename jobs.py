#!/usr/bin/env python3
"""Persistent auto-book jobs. Booking opens at training_start - 24h."""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import state
from api import (
    already_booked_response,
    api_ok,
    book,
    flatten_timetables,
    jwt_user_id,
    match_row,
    schedule_agenda,
    row_booking_open,
    row_free_seats,
    row_id,
    row_start,
    summarize_row,
)

ROOT = Path(__file__).resolve().parent
JOBS_PATH = ROOT / "jobs.json"
MSK = timezone(timedelta(hours=3))


@dataclass
class Job:
    id: str
    club_id: int
    weekday: int  # mon=0 .. sun=6
    time_hhmm: str  # "18:00"
    workout_type: str | None = None
    trainer: str | None = None
    enabled: bool = True
    last_booked_for: str | None = None  # local fallback when Upstash unset
    note: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(tz=MSK).isoformat())

    def label(self) -> str:
        bits = [f"club={self.club_id}", f"wd={self.weekday}", self.time_hhmm]
        if self.workout_type:
            bits.append(f"type={self.workout_type}")
        if self.trainer:
            bits.append(f"trainer={self.trainer}")
        return " ".join(bits)


def _jobs_from_raw(raw: Any) -> list[Job]:
    if not isinstance(raw, list):
        raise ValueError("jobs payload must be a JSON list")
    return [Job(**item) for item in raw]


def jobs_source(path: Path = JOBS_PATH) -> str:
    """Where load_jobs will read from: 'upstash' or 'file'."""
    if state.configured() and state.get_jobs_json() is not None:
        return "upstash"
    return "file"


def load_jobs(path: Path = JOBS_PATH) -> list[Job]:
    # Prefer Upstash when the key exists (including empty list); else jobs.json.
    if state.configured():
        blob = state.get_jobs_json()
        if blob is not None:
            return _jobs_from_raw(json.loads(blob))
    if not path.exists():
        return []
    return _jobs_from_raw(json.loads(path.read_text(encoding="utf-8")))


def save_jobs(jobs: list[Job], path: Path = JOBS_PATH) -> None:
    payload = json.dumps([asdict(j) for j in jobs], ensure_ascii=False, indent=2) + "\n"
    if state.configured():
        state.set_jobs_json(payload.strip())
        return
    path.write_text(payload, encoding="utf-8")


def add_job(**kwargs: Any) -> Job:
    jobs = load_jobs()
    job = Job(id=str(uuid.uuid4())[:8], **kwargs)
    jobs.append(job)
    save_jobs(jobs)
    return job


def remove_job(job_id: str) -> bool:
    jobs = load_jobs()
    n = len(jobs)
    jobs = [j for j in jobs if j.id != job_id]
    save_jobs(jobs)
    return len(jobs) < n


def next_occurrence(weekday: int, time_hhmm: str, *, after: datetime | None = None) -> datetime:
    """Next MSK datetime for weekday+HH:MM strictly after `after` (default now)."""
    now = after or datetime.now(tz=MSK)
    hh, mm = map(int, time_hhmm.split(":"))
    candidate = now.astimezone(MSK).replace(hour=hh, minute=mm, second=0, microsecond=0)
    days_ahead = (weekday - candidate.weekday()) % 7
    candidate = candidate + timedelta(days=days_ahead)
    if candidate <= now.astimezone(MSK):
        candidate += timedelta(days=7)
    return candidate


def booking_open_at(class_start: datetime) -> datetime:
    return class_start - timedelta(hours=24)


def _last_booked(job: Job) -> str | None:
    if state.configured():
        return state.get_last_booked(job.id) or job.last_booked_for
    return job.last_booked_for


def _mark_booked(job: Job, class_date: str) -> None:
    if state.configured():
        state.set_last_booked(job.id, class_date)
    job.last_booked_for = class_date


def due_window(job: Job, *, now: datetime | None = None) -> tuple[datetime, datetime] | None:
    """Return (open_at, class_start) for the next unbooked occurrence."""
    now = now or datetime.now(tz=MSK)
    start = next_occurrence(job.weekday, job.time_hhmm, after=now - timedelta(hours=24, minutes=5))
    last = _last_booked(job)
    if last == start.date().isoformat():
        start = next_occurrence(job.weekday, job.time_hhmm, after=start + timedelta(seconds=1))
    open_at = booking_open_at(start)
    return open_at, start


def find_and_book(
    token: str,
    job: Job,
    *,
    class_start: datetime,
    subscription_id: int | None = None,
) -> dict[str, Any]:
    day = class_start.astimezone(MSK).date()
    payload = schedule_agenda(
        token,
        job.club_id,
        day.isoformat(),
        day.isoformat(),
        user_id=jwt_user_id(token),
    )
    if not api_ok(payload):
        return {"ok": False, "stage": "schedule", "response": payload}

    rows = [
        r
        for r in flatten_timetables(payload)
        if match_row(r, workout_type=job.workout_type, trainer=job.trainer, time_hhmm=job.time_hhmm)
    ]
    matched: list[dict[str, Any]] = []
    for r in rows:
        st = row_start(r)
        if st and st.astimezone(MSK).date() == day:
            matched.append(r)
    if not matched:
        matched = rows
    if not matched:
        return {"ok": False, "stage": "match", "response": payload, "hint": "no timetable row matched filters"}

    matched.sort(key=lambda r: (row_free_seats(r) is not None and row_free_seats(r) == 0, row_id(r) or 0))
    target = matched[0]
    tid = row_id(target)
    if tid is None:
        return {"ok": False, "stage": "id", "row": target}

    open_at = row_booking_open(target)
    now = datetime.now(tz=timezone.utc)
    if open_at and now < open_at - timedelta(seconds=2):
        return {"ok": False, "stage": "too_early", "open_at": open_at.isoformat(), "row": summarize_row(target)}

    result = book(token, tid, subscription_id)
    ok = api_ok(result) or already_booked_response(result)
    return {
        "ok": ok,
        "already_booked": already_booked_response(result),
        "stage": "book",
        "timetable_id": tid,
        "row": summarize_row(target),
        "response": result,
    }


def run_due_jobs(token: str, *, lead_seconds: float = 0.5, subscription_id: int | None = None) -> list[dict[str, Any]]:
    """Book any job whose open window has started and class not yet booked."""
    now = datetime.now(tz=MSK)
    jobs = load_jobs()
    reports: list[dict[str, Any]] = []
    changed = False
    for job in jobs:
        if not job.enabled:
            continue
        window = due_window(job, now=now)
        if not window:
            continue
        open_at, class_start = window
        if now + timedelta(seconds=lead_seconds) < open_at:
            continue
        if now >= class_start:
            continue
        class_date = class_start.date().isoformat()
        if state.configured() and not state.try_lock(job.id, class_date):
            reports.append(
                {
                    "ok": True,
                    "skipped": "locked",
                    "job_id": job.id,
                    "class_start": class_start.isoformat(),
                }
            )
            continue
        report = find_and_book(token, job, class_start=class_start, subscription_id=subscription_id)
        report["job_id"] = job.id
        report["class_start"] = class_start.isoformat()
        reports.append(report)
        if report.get("ok"):
            _mark_booked(job, class_date)
            tid = report.get("timetable_id")
            if tid is not None and state.configured():
                state.set_booking_tid(job.id, class_date, int(tid))
            changed = True
    if changed:
        save_jobs(jobs)  # mirror last_booked_for locally; Redis is source of truth when configured
    return reports


def watch_forever(token_provider, *, poll_seconds: float = 1.0, subscription_id: int | None = None) -> None:
    """Sleep until next booking_open, then book. token_provider() -> access token str."""
    while True:
        jobs = [j for j in load_jobs() if j.enabled]
        if not jobs:
            time.sleep(5)
            continue
        now = datetime.now(tz=MSK)
        upcoming: list[tuple[datetime, Job, datetime]] = []
        for job in jobs:
            window = due_window(job, now=now)
            if not window:
                continue
            open_at, class_start = window
            upcoming.append((open_at, job, class_start))
        upcoming.sort(key=lambda x: x[0])
        open_at, job, class_start = upcoming[0]
        wait = (open_at - datetime.now(tz=MSK)).total_seconds()
        if wait > 2:
            time.sleep(min(wait - 1.0, 3600))
            continue
        while datetime.now(tz=MSK) < open_at:
            time.sleep(0.05)
        class_date = class_start.date().isoformat()
        if state.configured() and not state.try_lock(job.id, class_date):
            print(json.dumps({"ok": True, "skipped": "locked", "job_id": job.id}))
            time.sleep(poll_seconds)
            continue
        token = token_provider()
        report = find_and_book(token, job, class_start=class_start, subscription_id=subscription_id)
        if report.get("ok"):
            jobs_all = load_jobs()
            for j in jobs_all:
                if j.id == job.id:
                    _mark_booked(j, class_date)
            save_jobs(jobs_all)
        print(json.dumps(report, ensure_ascii=False))
        time.sleep(poll_seconds)
