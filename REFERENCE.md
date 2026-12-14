# DDX API reference

Full inventory (JADX note + endpoint table + client signatures):
[ddx_api_endpoints_report.md](ddx_api_endpoints_report.md)

## Hosts

- `https://mobileapi.ddxfitness.ru` — schedule/booking
- `https://auth.ddxfitness.ru/oauth/token` — password/refresh

## Required query (every mobileapi call)

`session_id=<uuid>&request_id=<uuid>&request_source=ddx-fitness.AndroidApp`

Headers: `Authorization: Bearer <token>`, `User-Agent: Dart/3.5 (dart:io)`, `Accept/Content-Type: application/json`

Also embed `session_id` / `request_id` / `request_source` in JSON body for `/verify/get_code` (query alone → empty ids / notify failure).

## Auth

| Step | Call |
|---|---|
| Guest | `GET /service/mobile_config` → `data[0].guest_token` |
| OTP send | `POST /verify/get_code` `{"data":{"contact":"+7…","message_type":"sms","template":"…"}}` |
| OTP verify | `POST /users/verify` `{"data":[{"contact":"+7…","code":"…","operation_type":"authorization"}]}` → `verification_token` |
| Token exchange | `POST auth/oauth/token` `{"code":<verification_token>,"type":"verification_code","client_app_id":"app","client_app_secret":"appsecret"}` → access+refresh |
| Password | `POST auth/oauth/token` `{"type":"password","request_source":"android","login":…,"password":…}` |
| Refresh | `{"type":"refresh","request_source":"android","refresh_token":…}` |

### OTP `template` (live)

Default `authorization_code` — captured from the real app via Frida/MITM
2026-12-13 (`POST /verify/get_code` → 200 `{"status":"OK"}`). Override with
`--template` if needed. Observed earlier:

- `login` / `sign_in` → often `500 send_notify_error` / `record not found`
- repeated hits on same phone → `429 rate_limit` (per-phone, not WAF)
- APK has field name `loginCallTemplate` but **no literal template string**; only `sms_closing_contract`, `sms_renew_subscription_action_mobile` (subscription flows)

## Cities / clubs

| Action | Call |
|---|---|
| Cities | `GET /cities` → `data[]` with `id`, `name`, `time_zone`, `country_code` |
| Clubs | `GET /clubs` (all) or `GET /clubs?city_id=<id>` (city filter; e.g. Москва=`1`) |

App “pick city” is this catalog + `city_id` on `/clubs`. No recovered “save my city” profile endpoint; `/v2/users/` exists in the binary string table but needs a user token and is not mapped here.

## Schedule / book

| Action | Call |
|---|---|
| Clubs | `GET /clubs` / `GET /clubs?city_id=` |
| Timetable (legacy) | `GET /group_training_time_tables?...` — now **404**; use Agenda below |
| Tiny | `GET /tiny/group_training_time_table` |
| Agenda | `GET /training-agenda` (+ `/filters`) |
| Book | `POST /v2/group_training_users` `{"group_training_time_table_id":…,"user_id":…,"booking_status":"booked","cancel_blockers":false}` (captured 2026-12-13) |
| Cancel | `POST /v2/group_training_users` `{"group_training_time_table_id":…,"user_id":…,"booking_status":"cancelled","cancel_blockers":true}` (captured 2026-12-13) |

Row fields: `id`, `club_start_time`, `booking_start_at`, `group_training.name`, `employee.*`, `free_seats`.

## Booking window

Open at `booking_start_at`, else `club_start_time - 24h` (naive timestamps treated as MSK).

## Auto-book (GitHub Actions + Upstash)

Booking opens at **class start − 24h**. Cloud path: Actions cron every 5 minutes runs `./ddx jobs run`; state lives in **Upstash Redis** (not Windmill).

| Piece | Role |
|---|---|
| `jobs.json` | What to book (club, weekday, time, type/trainer) — committed |
| `.github/workflows/ddx-autobook.yml` | `*/5` + `workflow_dispatch` → write `.env` from secrets → `jobs run` |
| `state.py` | Upstash REST: last-booked, locks, refreshed tokens |
| `jobs.py` | Due-window + match + book; treats “already booked” as success |

### Redis keys

| Key | Value |
|---|---|
| `ddx:job:{id}:last_booked_for` | ISO date of class already booked → skip that occurrence |
| `ddx:lock:{id}:{date}` | `SET NX EX 120` — overlapping runs don’t double-POST |
| `ddx:secret:DDX_ACCESS_TOKEN` / `DDX_REFRESH_TOKEN` | Live tokens after refresh (GHA has no durable `.env`) |

Without `UPSTASH_*`, `last_booked_for` falls back to the field in `jobs.json` (local only).

### GitHub secrets

Required: `DDX_ACCESS_TOKEN`, `DDX_REFRESH_TOKEN`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`.  
Optional: `DDX_CLUB_ID`, `DDX_CITY_ID`, `DDX_SUBSCRIPTION_ID`.

Create the Redis DB at https://console.upstash.com (free tier). Same `UPSTASH_*` can go in local `.env` (see `.env.example`).

### Auth / WAF note

**GitHub-hosted runners cannot reach DDX.** Both `auth.ddxfitness.ru` and `mobileapi.ddxfitness.ru` return HTML `Access Blocked` (WAF) from Actions IPs. Upstash + secrets work; the booking HTTP calls do not.

Options that work:

1. **Self-hosted runner** on a machine/network that can open the DDX app (home PC or RU VPS) — keep the same workflow, set `runs-on: self-hosted`.
2. Local `./ddx jobs watch` / `./ddx jobs run` on that machine.
3. Access tokens last ~24h; `./ddx auth refresh` writes `.env` + Upstash (still useless for hosted GHA API calls).

### Local commands

```bash
./ddx jobs list|add|remove|run|watch
./ddx auth refresh
python3 -c 'import state; print(state.configured())'
```

Agent-oriented setup steps: [SKILL.md](SKILL.md) § Recurrent auto-book.
