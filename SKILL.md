---
name: ddx
description: Book and list DDX Fitness group trainings via mobile API (select city, find club, schedule, book by type/trainer/id, Sourcecraft/Upstash auto-book at T-24h). Use when user mentions DDX, ddxfitness, city, club, group training booking, Upstash, Sourcecraft, GitVerse, or GitHub Actions.
---

# DDX Fitness booking

Run everything from the **repo checkout root**. CLI is `./ddx`. Tokens live in `.env` (`chmod 600`).

Clean start: [README.md](README.md) § Checkout & clean start (`git clone` → `.env` → auth → city/club).

## Auth first

```bash
./ddx auth guest
./ddx auth password --login '+79…' --password '…'   # preferred if account has password
# or OTP:
./ddx auth otp-request --phone '+79…'   # template default: login
./ddx auth otp-verify --code '1234'
./ddx auth status
```

Never paste passwords into chat; use CLI flags/env only. Refresh: `./ddx auth refresh` (also writes Upstash when `UPSTASH_*` set — needed because GitHub-hosted runners are often WAF-blocked on `auth.ddxfitness.ru`; access JWT ~24h).

## Select city → find club

App order: **city first**, then clubs. API: `GET /cities`, then `GET /clubs?city_id=`. No separate “save city on profile” call; we persist locally in `.env`.

Catalog works with **guest**. Prefer user token when present.

```bash
./ddx cities                     # id + name (Москва=1, СПб=87, …)
./ddx clubs --city Москва       # resolves via /cities → /clubs?city_id=
./ddx clubs --city-id 1         # explicit
./ddx clubs                     # uses DDX_CITY_ID from .env if set
```

### Workflow

1. If `DDX_CLUB_ID` already set (`./ddx auth status`) → use it (confirm if ambiguous). Skip to schedule/book.
2. **Select city**
   - If `DDX_CITY_ID` set → reuse (confirm with user).
   - Else run `./ddx cities` (or ask the user for a city name).
   - Present a short city pick-list (`id`, `name`). Do not dump full JSON.
   - User picks → persist with their OK:

```bash
# e.g. Москва → 1
grep -q '^DDX_CITY_ID=' .env && sed -i 's/^DDX_CITY_ID=.*/DDX_CITY_ID=1/' .env \
  || echo 'DDX_CITY_ID=1' >> .env
```

3. **List clubs in that city:** `./ddx clubs --city-id <id>` (or `--city <name>` / bare `./ddx clubs` after `DDX_CITY_ID` is set).
4. Present a short club pick-list (`id`, `name`, `city`, `street`).
5. User picks club → persist:

```bash
# e.g. DDX Страстной → 146
grep -q '^DDX_CLUB_ID=' .env && sed -i 's/^DDX_CLUB_ID=.*/DDX_CLUB_ID=146/' .env \
  || echo 'DDX_CLUB_ID=146' >> .env
```

6. If the club is still missing after the right city, it is not in `/clubs` for that `city_id` (some `/cities` entries have zero clubs). Ask for another name/city; do not invent an id.
7. Membership-only “my club” needs login; catalog alone cannot prove which club is theirs.

## Schedule

```bash
./ddx schedule --club 146 --days 7
./ddx schedule --club 146 --type 'йога' --trainer 'Иван' --date 2026-12-12
./ddx schedule --club 146 --time 18:00 --days 3
```

`schedule` / `jobs` read `DDX_CLUB_ID` when `--club` is omitted.

## Book one class

```bash
./ddx book --timetable-id 123456
./ddx book --club 146 --type 'Smart Start' --date 2026-12-12 --time 10:00 --yes
./ddx book --club 146 --trainer 'Петрова' --date 2026-12-12 --wait-open --yes
```

`--wait-open` blocks until `booking_start` (class start − 24h), then books.

## Recurrent auto-book (T−24h)

Booking opens **exactly 24 hours before** class. Prefer **Sourcecraft** (`interval: 15m`) + **Upstash Redis** over GitHub Actions (WAF) and over PC `jobs watch`.

Full Sourcecraft mirror + secrets checklist: [REFERENCE.md § Sourcecraft setup](REFERENCE.md#sourcecraft-setup-preferred).

### State (Upstash)

Keys (REST Redis):

- `ddx:jobs` — scheduled job defs (primary; `./ddx jobs add/remove`)
- `ddx:job:{id}:last_booked_for` — ISO date already booked (skip that occurrence)
- `ddx:lock:{id}:{date}` — short NX lock so overlapping CI runs don’t double-POST
- `ddx:notify:{id}:{date}:{1d|3h|1h}` — Telegram reminder dedupe
- `ddx:tg:inbox` / `ddx:tg:outbox` — GHA queues `/bookings` `/cancel`; Sourcecraft runs DDX; GHA flushes replies
- `ddx:secret:DDX_*` — refreshed tokens (`./ddx auth refresh`)

Jobs live in Upstash when configured; `jobs.json` is fallback only (`[]` in git, see `jobs.example.json`). Config: `.sourcecraft/ci.yaml` (preferred); optional `.gitverse/workflows/ddx-autobook.yaml`. GitHub Actions disabled (WAF).

### Quick setup

1. Upstash Redis → `UPSTASH_*` in `.env`.
2. `./ddx auth refresh` (home/RU network).
3. Mirror GitHub repo into Sourcecraft (private) → set the same secrets → ensure `.sourcecraft/ci.yaml` on `main`.
4. Manual CI run once; leave `interval: 15m` schedule on.

Local smoke:

```bash
python3 -c 'import state; print(state.configured()); state.set_last_booked("test","2099-01-01"); print(state.get_last_booked("test"))'
./ddx jobs run
```

### Local fallback

```bash
./ddx jobs add --club 146 --weekday 0 --time 18:00 --type 'Пилатес'
./ddx jobs list
./ddx jobs run
./ddx jobs watch
./ddx jobs remove --id abcd1234
```

Without Upstash, jobs + `last_booked_for` stay in `jobs.json` only.

## Agent workflow

1. Read this skill; run commands from the repo checkout root (`./ddx`, not a hardcoded home path).
2. If `.env` missing access token → auth before schedule/book (cities/clubs OK with guest).
3. **Select city** then **find club** (section above) before schedule/book/jobs; persist `DDX_CITY_ID` + `DDX_CLUB_ID` with user OK.
4. List with filters → book by `--timetable-id` or filters + `--yes`.
5. For recurring auto-book → Sourcecraft + Upstash ([REFERENCE.md](REFERENCE.md)); `jobs watch` only if user insists on local.
6. API details: [REFERENCE.md](REFERENCE.md), full table: [ddx_api_endpoints_report.md](ddx_api_endpoints_report.md).
