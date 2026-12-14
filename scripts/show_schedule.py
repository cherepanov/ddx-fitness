#!/usr/bin/env python3
"""Print club schedule as a numbered pick-list (stdout only; mute HTTP dumps)."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api import api_ok, flatten_timetables, schedule_agenda  # noqa: E402


def load_env() -> None:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v)


class _Mute:
    def write(self, *_a, **_k):  # noqa: ANN002
        return None

    def flush(self):
        return None


def main() -> None:
    load_env()
    club = int(os.environ.get("DDX_CLUB_ID") or "553")
    tok = os.environ["DDX_ACCESS_TOKEN"]
    msk = timezone(timedelta(hours=3))
    now = datetime.now(tz=msk)
    d0 = now.strftime("%Y-%m-%d")
    d1 = (now + timedelta(days=7)).strftime("%Y-%m-%d")

    real_out = sys.stdout
    sys.stdout = _Mute()  # type: ignore[assignment]
    try:
        payload = schedule_agenda(tok, club, d0, d1, count=50)
    finally:
        sys.stdout = real_out

    if not api_ok(payload):
        print("API error", file=sys.stderr)
        sys.exit(1)

    rows = flatten_timetables(payload)
    wd = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
    print(f"DDX club {club} · {len(rows)} занятий · {d0} → {d1}\n")
    print(f"{'#':>3}  {'день':8} {'время':5}  {'своб':>5}  {'id':>8}  занятие · тренер")
    print("-" * 84)
    pick = []
    for i, r in enumerate(rows, 1):
        start_s = r.get("club_start_time") or r.get("start_time")
        dt = datetime.fromisoformat(start_s.replace("Z", "+00:00")).astimezone(msk)
        free = r.get("free_seats")
        seats = r.get("count_seats")
        emp = r.get("employee") or {}
        trainer = f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip()
        name = r.get("training_name") or ""
        avail = "ok" if free else ("queue" if r.get("queue_available") else "full")
        print(
            f"{i:3}  {wd[dt.weekday()]} {dt.strftime('%d.%m')} {dt.strftime('%H:%M')}  "
            f"{str(free) + '/' + str(seats):>5}  {r.get('id'):>8}  {name} · {trainer}  [{avail}]"
        )
        pick.append(
            {
                "n": i,
                "id": r.get("id"),
                "club_start": r.get("club_start_time"),
                "name": name,
                "trainer": trainer,
                "free": free,
                "weekday": dt.weekday(),
                "time": dt.strftime("%H:%M"),
            }
        )

    jobs_path = ROOT / "jobs.json"
    if jobs_path.exists():
        jobs = json.loads(jobs_path.read_text(encoding="utf-8"))
        print("\nУже в auto-book:")
        for j in jobs:
            print(
                f"  {j['id']}: каждый {wd[j['weekday']]} {j['time_hhmm']} · "
                f"{j.get('workout_type')} · {j.get('trainer')}"
            )

    Path("/tmp/ddx_sched_pick.json").write_text(
        json.dumps(pick, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
