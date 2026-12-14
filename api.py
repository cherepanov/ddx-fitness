#!/usr/bin/env python3
"""DDX Fitness mobile API (stdlib only)."""
from __future__ import annotations

import json
import os
import ssl
import sys
import uuid
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

MOBILE = "https://mobileapi.ddxfitness.ru"
AUTH_HOST = "https://auth.ddxfitness.ru"
UA = 'android,3.10.9 (stable) (Tue Feb 3 00:02:25 2026 -0800) on "android_arm64",1.105.400+11054000,3:00:00.000000'  # captured app UA (2026-12-13)
SOURCE = "mobile_app"  # app request_source; "ddx-fitness.AndroidApp" now 401s on user-auth endpoints
# Set DDX_HTTP_LOG=0 to silence. Default: log request/response to stderr.
HTTP_LOG = os.environ.get("DDX_HTTP_LOG", "1") != "0"
FALLBACK_GUEST = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJhdWQiOiJzeXN0ZW0iLCJleHAiOjE3OTYyMjk1NjMsImlhdCI6MTc2NDY3MjYxMSwiaXNzIjoiYWtsZXltZW5vdiIs"
    "Imp0aSI6IjQ1MDE3YmIyLTlkOWYtNDRhMS1hMTY0LTQyMTU4ODRmODIxMCIsIm5iZiI6MTc2NDY3MjYxMSwicGVybWlz"
    "c2lvbnMiOltdLCJzdWIiOiJzeXN0ZW0iLCJzeXN0ZW1fdXNlciI6dHJ1ZSwidXNlcl9pZCI6M30."
    "HG95ZTmHMleoxQdRcv45BPxYdFRu1gAzdCL2usfE_ZA"
)


def qs(**extra: Any) -> str:
    params: dict[str, Any] = {
        "session_id": str(uuid.uuid4()),
        "request_id": str(uuid.uuid4()),
        "request_source": SOURCE,
    }
    for k, v in extra.items():
        if v is None:
            continue
        params[k] = v
    return urllib.parse.urlencode(params, doseq=True)


def _redact(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = k.lower()
            if lk in ("authorization", "access_token", "refresh_token", "password", "guest_token"):
                out[k] = "<redacted>"
            elif lk in ("contact", "phone", "login") and isinstance(v, str) and len(v) > 6:
                out[k] = v[:4] + "…" + v[-2:]
            else:
                out[k] = _redact(v)
        return out
    if isinstance(obj, list):
        return [_redact(x) for x in obj]
    return obj


def _log_http(method: str, url: str, headers: dict[str, str], payload: dict[str, Any] | None, status: int, response_body: str) -> None:
    if not HTTP_LOG:
        return
    safe_headers = {k: ("Bearer <redacted>" if k.lower() == "authorization" else v) for k, v in headers.items()}
    try:
        resp_obj: Any = json.loads(response_body) if response_body else None
        resp_print = json.dumps(_redact(resp_obj), ensure_ascii=False, indent=2)
    except json.JSONDecodeError:
        resp_print = response_body[:2000]
    print(
        "\n===== DDX HTTP =====\n"
        f"{method} {url}\n"
        f"request_headers: {json.dumps(safe_headers, ensure_ascii=False)}\n"
        f"request_body: {json.dumps(_redact(payload), ensure_ascii=False) if payload is not None else 'null'}\n"
        f"http_status: {status}\n"
        f"response_body:\n{resp_print}\n"
        "===== END =====\n",
        file=sys.stderr,
    )


def req(
    url: str,
    *,
    method: str = "GET",
    token: str | None = None,
    body: dict[str, Any] | None = None,
    embed_session: bool = False,
) -> dict[str, Any]:
    """If embed_session, copy session_id/request_id/request_source from URL into JSON body.

    /verify/get_code notify path ignores query-only session and returns empty ids.
    Response always includes `_http_status` (HTTP status code).
    """
    payload = None if body is None else dict(body)
    if embed_session and payload is not None:
        parsed = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(parsed.query)
        for key in ("session_id", "request_id", "request_source"):
            if key in q and q[key]:
                payload.setdefault(key, q[key][0])
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    headers = {
        "Accept": "application/json",
        "User-Agent": UA,
        "Content-Type": "application/json",
        "content-language": "ru_RU",
        # App sends ddx_install_id on every mobileapi/auth call; user-token
        # endpoints 401 without the app fingerprint (verified 2026-12-13).
        "ddx_install_id": os.environ.get("DDX_INSTALL_ID", "42d2159d-aa9d-412a-866b-37972d4d924f"),
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, context=ssl.create_default_context(), timeout=45) as r:
            raw = r.read().decode()
            status = getattr(r, "status", None) or r.getcode()
            _log_http(method, url, headers, payload, int(status), raw)
            parsed_json = json.loads(raw) if raw else {}
            if isinstance(parsed_json, dict):
                parsed_json["_http_status"] = int(status)
                return parsed_json
            return {"data": parsed_json, "_http_status": int(status)}
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        _log_http(method, url, headers, payload, int(e.code), raw)
        try:
            parsed_json = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return {"_http_status": int(e.code), "raw": raw[:500]}
        if isinstance(parsed_json, dict):
            parsed_json["_http_status"] = int(e.code)
            return parsed_json
        return {"data": parsed_json, "_http_status": int(e.code)}


def api_ok(r: dict[str, Any]) -> bool:
    if r.get("error"):
        return False
    status = r.get("_http_status")
    return status is None or int(status) < 400


def guest_token(bootstrap: str | None = None) -> str:
    boot = bootstrap or FALLBACK_GUEST
    r = req(f"{MOBILE}/service/mobile_config?{qs()}", token=boot)
    data = r.get("data") or []
    if not data or "guest_token" not in data[0]:
        raise RuntimeError(f"mobile_config failed: {r}")
    return data[0]["guest_token"]


def password_login(login: str, password: str) -> dict[str, Any]:
    return req(
        f"{AUTH_HOST}/oauth/token",
        method="POST",
        body={
            "type": "password",
            "request_source": "android",
            "login": login,
            "password": password,
        },
    )


def refresh_token(refresh: str) -> dict[str, Any]:
    return req(
        f"{AUTH_HOST}/oauth/token",
        method="POST",
        body={
            "type": "refresh",
            "request_source": "android",
            "refresh_token": refresh,
        },
    )


def request_otp(guest: str, phone_e164: str, *, message_type: str = "sms", template: str = "authorization_code") -> dict[str, Any]:
    return req(
        f"{MOBILE}/verify/get_code?{qs()}",
        method="POST",
        token=guest,
        body={"data": {"contact": phone_e164, "message_type": message_type, "template": template}},
        embed_session=True,
    )


def verify_otp(guest: str, phone_e164: str, code: str, *, operation_type: str = "authorization") -> dict[str, Any]:
    return req(
        f"{MOBILE}/users/verify?{qs()}",
        method="POST",
        token=guest,
        body={"data": [{"contact": phone_e164, "code": code, "operation_type": operation_type}]},
        embed_session=True,
    )


def verification_code_login(verification_token: str) -> dict[str, Any]:
    """Exchange /users/verify verification_token for access+refresh tokens.

    Captured app flow (2026-12-13): POST auth/oauth/token
    {"code": <verification_token>, "type": "verification_code",
     "client_app_id": "app", "client_app_secret": "appsecret", ...envelope}
    """
    return req(
        f"{AUTH_HOST}/oauth/token",
        method="POST",
        body={
            "code": verification_token,
            "type": "verification_code",
            "client_app_id": "app",
            "client_app_secret": "appsecret",
            "session_id": str(uuid.uuid4()),
            "request_id": str(uuid.uuid4()),
            "request_source": "mobile_app",
        },
    )


def cities(token: str) -> list[dict[str, Any]]:
    return (req(f"{MOBILE}/cities?{qs()}", token=token).get("data") or [])


def clubs(token: str, *, city_id: int | None = None) -> list[dict[str, Any]]:
    extra: dict[str, Any] = {}
    if city_id is not None:
        extra["city_id"] = city_id
    return (req(f"{MOBILE}/clubs?{qs(**extra)}", token=token).get("data") or [])


def group_training_timetables(
    token: str,
    *,
    club_ids: list[int],
    date_from: str,
    date_to: str,
) -> dict[str, Any]:
    parts = [qs(date_from=date_from, date_to=date_to)]
    parts.extend(f"club_ids={cid}" for cid in club_ids)
    return req(f"{MOBILE}/group_training_time_tables?{'&'.join(parts)}", token=token)


def tiny_timetable(token: str, **params: Any) -> dict[str, Any]:
    return req(f"{MOBILE}/tiny/group_training_time_table?{qs(**params)}", token=token)


def training_agenda(token: str, **params: Any) -> dict[str, Any]:
    return req(f"{MOBILE}/training-agenda?{qs(**params)}", token=token)


def training_agenda_filters(token: str) -> dict[str, Any]:
    return req(f"{MOBILE}/training-agenda/filters?{qs()}", token=token)


def jwt_claims(token: str) -> dict[str, Any]:
    """Unverified JWT payload (DDX tokens are opaque to us except claims we read)."""
    try:
        part = token.split(".")[1]
        return json.loads(__import__("base64").urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except Exception:
        return {}


def jwt_user_id(token: str) -> int | None:
    v = jwt_claims(token).get("user_id")
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def jwt_expired(token: str, *, skew_secs: int = 60) -> bool:
    """True if exp missing or already past (with skew)."""
    exp = jwt_claims(token).get("exp")
    if exp is None:
        return True
    try:
        return float(exp) <= (datetime.now(tz=timezone.utc).timestamp() + skew_secs)
    except (TypeError, ValueError):
        return True


def already_booked_response(r: dict[str, Any]) -> bool:
    """True when book API says this class is already on the account."""
    blob = json.dumps(r, ensure_ascii=False).lower()
    needles = (
        "already",
        "уже зап",
        "already_booked",
        "already booked",
        "duplicate",
        "занят",
    )
    return any(n in blob for n in needles)


def schedule_agenda(
    token: str,
    club_id: int,
    date_from: str,
    date_to: str,
    *,
    user_id: int | None = None,
    timezone: str = "+03:00",
    count: int = 30,
) -> dict[str, Any]:
    """Club schedule via /training-agenda (app endpoint; the legacy
    /group_training_time_tables listing now 404s). Params mirror the app:
    date_from=<d0>T<off_h>:00:00.000Z, date_to=<d1>T23:59:00.000Z,
    total_period_count 360..1439 (06:00-23:59 local), page/count paging.
    date_from/date_to are YYYY-MM-DD local dates.
    """
    try:
        off_h = int(str(timezone).replace(":", "").replace("+", "")[:2])
    except Exception:
        off_h = 3
    params: dict[str, Any] = {
        "timezone": timezone,
        "club_id": club_id,
        "date_from": f"{date_from}T{off_h:02d}:00:00.000Z",
        "date_to": f"{date_to}T23:59:00.000Z",
        "total_period_count_from": 360,
        "total_period_count_to": 1439,
        "page": 1,
        "count": count,
        "show_nero": "false",
    }
    if user_id is not None:
        params["user_id"] = user_id
    merged: list[dict[str, Any]] = []
    page = 1
    while True:
        r = training_agenda(token, **{**params, "page": page})
        if not api_ok(r):
            return r
        rows = r.get("data") or []
        merged.extend(x for x in rows if isinstance(x, dict))
        total_pages = r.get("total_pages") or 1
        if page >= int(total_pages) or not rows:
            return {"data": merged, "_http_status": r.get("_http_status", 200)}
        page += 1


def book(
    token: str,
    group_training_time_table_id: int,
    user_subscription_id: int | None = None,
    *,
    user_id: int | None = None,
) -> dict[str, Any]:
    # Captured app body (2026-12-13): flat fields + envelope embedded in body.
    # user_id is required — without it API returns 403 group_training_register_own.
    uid = user_id if user_id is not None else jwt_user_id(token)
    body: dict[str, Any] = {
        "group_training_time_table_id": group_training_time_table_id,
        "booking_status": "booked",
        "cancel_blockers": False,
    }
    if uid is not None:
        body["user_id"] = uid
    if user_subscription_id is not None:
        body["user_subscription_id"] = user_subscription_id
    return req(f"{MOBILE}/v2/group_training_users?{qs()}", method="POST", token=token, body=body, embed_session=True)


def cancel_booking(token: str, timetable_id: int, *, user_id: int | None = None) -> dict[str, Any]:
    # Captured app flow (2026-12-13): POST (not DELETE) to group_training_users
    # with booking_status="cancelled", cancel_blockers=true.
    uid = user_id if user_id is not None else jwt_user_id(token)
    body: dict[str, Any] = {
        "group_training_time_table_id": timetable_id,
        "booking_status": "cancelled",
        "cancel_blockers": True,
    }
    if uid is not None:
        body["user_id"] = uid
    return req(f"{MOBILE}/v2/group_training_users?{qs()}", method="POST", token=token, body=body, embed_session=True)


def parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # seconds or ms
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    s = str(value).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        # DDX clubs are RU; treat naive as Europe/Moscow offset +03:00 fixed (ponytail: no zoneinfo dep needed for RU)
        dt = dt.replace(tzinfo=timezone(timedelta(hours=3)))
    return dt


def dig(obj: Any, *keys: str, default: Any = None) -> Any:
    cur = obj
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


def flatten_timetables(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize unknown response shapes into a list of timetable dicts."""
    data = payload.get("data")
    if data is None:
        return []
    if isinstance(data, list):
        out: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            # nested days: {date, time_tables: [...]}
            nested = item.get("time_tables") or item.get("timetables") or item.get("items")
            if isinstance(nested, list):
                out.extend(x for x in nested if isinstance(x, dict))
            else:
                out.append(item)
        return out
    if isinstance(data, dict):
        for key in ("time_tables", "timetables", "items", "list"):
            v = data.get(key)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
        return [data]
    return []


def row_id(row: dict[str, Any]) -> int | None:
    for k in ("id", "group_training_time_table_id", "timetable_id", "time_table_id"):
        v = row.get(k)
        if isinstance(v, int):
            return v
        if isinstance(v, str) and v.isdigit():
            return int(v)
    return None


def row_start(row: dict[str, Any]) -> datetime | None:
    for k in (
        "club_start_time",
        "start_at",
        "start_time",
        "datetime",
        "date_time",
        "begin_at",
    ):
        dt = parse_dt(row.get(k))
        if dt:
            return dt
    return None


def row_booking_open(row: dict[str, Any]) -> datetime | None:
    for k in ("booking_start_at", "booking_open_at", "book_start_at"):
        dt = parse_dt(row.get(k))
        if dt:
            return dt
    start = row_start(row)
    return start - timedelta(hours=24) if start else None


def row_training_name(row: dict[str, Any]) -> str:
    gt = row.get("group_training") or row.get("training") or {}
    if isinstance(gt, dict):
        for k in ("name", "title", "short_name"):
            if gt.get(k):
                return str(gt[k])
    for k in ("group_training_name", "training_name", "name", "title"):
        if row.get(k):
            return str(row[k])
    return ""


def row_trainer_name(row: dict[str, Any]) -> str:
    emp = row.get("employee") or row.get("coach") or row.get("trainer") or {}
    if isinstance(emp, list) and emp:
        emp = emp[0]
    if isinstance(emp, dict):
        parts = [emp.get("last_name") or "", emp.get("first_name") or "", emp.get("name") or ""]
        name = " ".join(p for p in parts if p).strip()
        if name:
            return name
        for k in ("full_name", "title"):
            if emp.get(k):
                return str(emp[k])
    for k in ("employee_name", "coach_name", "trainer_name"):
        if row.get(k):
            return str(row[k])
    return ""


def row_free_seats(row: dict[str, Any]) -> int | None:
    for k in ("free_seats", "free_places", "available_seats", "seats_left"):
        v = row.get(k)
        if isinstance(v, int):
            return v
    return None


def match_row(
    row: dict[str, Any],
    *,
    workout_type: str | None = None,
    trainer: str | None = None,
    time_hhmm: str | None = None,
) -> bool:
    if workout_type:
        if workout_type.casefold() not in row_training_name(row).casefold():
            return False
    if trainer:
        if trainer.casefold() not in row_trainer_name(row).casefold():
            return False
    if time_hhmm:
        start = row_start(row)
        if not start:
            return False
        local = start.astimezone(timezone(timedelta(hours=3)))
        if local.strftime("%H:%M") != time_hhmm:
            return False
    return True


def summarize_row(row: dict[str, Any]) -> dict[str, Any]:
    st = row_start(row)
    open_at = row_booking_open(row)
    return {
        "id": row_id(row),
        "training": row_training_name(row),
        "trainer": row_trainer_name(row),
        "start": st.isoformat() if st else None,
        "booking_open": open_at.isoformat() if open_at else None,
        "free_seats": row_free_seats(row),
    }
