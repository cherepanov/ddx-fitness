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

## Auto-book (CI + Upstash)

Booking opens at **class start − 24h**. Preferred cloud path: **Sourcecraft** (Yandex, RU) every 15 minutes → `./ddx jobs run`. State lives in **Upstash Redis**.

| Piece | Role |
|---|---|
| `ddx:jobs` (Upstash) | What to book (club, weekday, time, type/trainer) — primary |
| `jobs.json` | Fallback when Upstash unset / key missing; keep `[]` in git (`jobs.example.json` sample) |
| `.sourcecraft/ci.yaml` | `interval: 15m` → write `.env` from secrets → `jobs run` |
| `.gitverse/workflows/ddx-autobook.yaml` | Optional GitVerse (GHA-like); cloud schedule min **15m** |
| `state.py` | Upstash REST: jobs list, last-booked, locks, refreshed tokens |
| `jobs.py` | Due-window + match + book; treats “already booked” as success |

### Redis keys

| Key | Value |
|---|---|
| `ddx:jobs` | JSON array of job defs (`./ddx jobs add/remove` writes here when Upstash set) |
| `ddx:job:{id}:last_booked_for` | ISO date of class already booked → skip that occurrence |
| `ddx:lock:{id}:{date}` | `SET NX EX 120` — overlapping runs don’t double-POST |
| `ddx:notify:{id}:{date}:{1d\|3h\|1h}` | Reminder dedupe (NX) until class |
| `ddx:secret:DDX_ACCESS_TOKEN` / `DDX_REFRESH_TOKEN` | Live tokens after `./ddx auth refresh` |
| `ddx:tg:update_offset` | Telegram getUpdates offset |
| `ddx:tg:inbox` | Queued `/bookings` `/cancel` from GHA → Sourcecraft |
| `ddx:tg:outbox` | Replies / book-failure texts → GHA Telegram flush |

Without `UPSTASH_*` (or if `ddx:jobs` is missing), jobs load from `jobs.json`.

### Shared secrets (all CI hosts)

Required: `DDX_ACCESS_TOKEN`, `DDX_REFRESH_TOKEN`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`.  
Optional: `DDX_CLUB_ID`, `DDX_CITY_ID`, `DDX_SUBSCRIPTION_ID`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (reminders + book-failure alerts + bot commands).

Telegram commands: prefer local `./scripts/install-telegram-timer.sh` (1m systemd; reaches TG+DDX). GHA `telegram-bot` is backup (`*/5` cron — GitHub’s floor; schedule can lag on new repos). Sourcecraft books but cannot reach `api.telegram.org`.

Create Redis at https://console.upstash.com (free). Same keys in local `.env` (see `.env.example`).

### Sourcecraft setup (preferred)

Platform: https://sourcecraft.dev · Free: 1000 CI min/mo, private repos, GitHub pull-mirror (≤5 private mirrors, sync ~2h).

1. **Upstash** — create Redis → copy REST URL + token (or reuse existing).
2. **Refresh DDX tokens on a home/RU network** (access JWT ~24h):

```bash
./ddx auth refresh   # from checkout root; writes .env + Upstash when UPSTASH_* set
```

3. **Create / mirror the repo on Sourcecraft**
   - UI → **Создать репозиторий** → **Перенести существующие** → **GitHub**.
   - Auth with a GitHub PAT (`repo`; `read:org` if needed).
   - Pick `cherepanov/ddx-fitness` (or your fork) → enable **зеркалирование** for ongoing branch sync.
   - Visibility: **приватный**.
   - Ensure `.sourcecraft/ci.yaml` is on the **default branch** (`main`). If the mirror is GitHub→Sourcecraft only, either push this file to GitHub first or add it on Sourcecraft after the first sync.
4. **Secrets** — repo settings → secrets (names must match `${{ secrets.* }}` in `.sourcecraft/ci.yaml`):

| Secret | Source |
|--------|--------|
| `DDX_ACCESS_TOKEN` | `.env` / `./ddx auth refresh` |
| `DDX_REFRESH_TOKEN` | same |
| `UPSTASH_REDIS_REST_URL` | Upstash console |
| `UPSTASH_REDIS_REST_TOKEN` | Upstash console |
| `DDX_CLUB_ID` / `DDX_CITY_ID` | optional |

5. **Schedule** — already in `.sourcecraft/ci.yaml`:

```yaml
on:
  schedule:
    - workflows: ddx-autobook
      interval: 15m
```

   The user who last edits the `schedule` block owns scheduled runs. Manual run: CI/CD UI → workflow `ddx-autobook`.
6. **Smoke** — trigger once manually; expect `check_self: ok` and either `[]` or a booking report. If HTML `Access Blocked`, the runner IP is still WAF’d → fall back to local `jobs watch` or a self-hosted path.
7. **Token hygiene** — before access JWT expires (~24h), from home: `./ddx auth refresh`, then update Sourcecraft secrets `DDX_ACCESS_TOKEN` / `DDX_REFRESH_TOKEN` (Upstash already updated by the CLI). Prefer reading tokens from Upstash inside the job when possible so only Upstash must stay fresh.

Official refs: [migration / mirror](https://sourcecraft.dev/portal/docs/ru/sourcecraft/operations/migration), [schedule `on`](https://sourcecraft.dev/portal/docs/ru/sourcecraft/ci-cd-ref/on), [secrets](https://sourcecraft.dev/portal/docs/ru/sourcecraft/operations/secrets).

### Auth / WAF note

**GitHub-hosted runners cannot reach DDX** (`Access Blocked` on auth + mobileapi). Sourcecraft/GitVerse RU runners are the intended cloud path; still verify with one manual run.

Local fallback: `./ddx jobs watch` / `./ddx jobs run` on a machine that can open the DDX app.

### Local commands

```bash
./ddx jobs list|add|remove|run|watch
./ddx auth refresh
python3 -c 'import state; print(state.configured())'
```

Agent-oriented steps: [SKILL.md](SKILL.md) § Recurrent auto-book.
