# DDX Fitness CLI

Book and list DDX group trainings via the mobile API. Auto-book at **T−24h** with **Sourcecraft** (RU) + **Upstash Redis**.

## Checkout & clean start

```bash
git clone git@github.com:cherepanov/ddx-fitness.git
cd ddx-fitness
cp .env.example .env
chmod 600 .env
./ddx auth guest
# then one of:
#   ./ddx auth password --login '+79…' --password '…'
#   ./ddx auth otp-request --phone '+79…' && ./ddx auth otp-verify --code '…'
./ddx auth status
./ddx cities
./ddx clubs --city Москва   # persist DDX_CITY_ID / DDX_CLUB_ID in .env when ready
./ddx schedule --days 7
./ddx book --timetable-id … --yes
./ddx jobs list
```

Optional local Telegram poller (rewrites unit paths to this checkout):

```bash
./scripts/install-telegram-timer.sh
```

## Docs

| Doc | What |
|-----|------|
| [SKILL.md](SKILL.md) | Agent/operator workflow (city → club → book → CI setup) |
| [REFERENCE.md](REFERENCE.md) | API + auto-book (Upstash keys, **Sourcecraft setup**, WAF) |
| [ddx_api_endpoints_report.md](ddx_api_endpoints_report.md) | Full endpoint inventory |

## Auto-book (quick)

1. Free Redis at [Upstash](https://console.upstash.com) → REST URL + token  
2. `./ddx auth refresh` (from a network that can reach DDX)  
3. Mirror this repo into [Sourcecraft](https://sourcecraft.dev) (GitHub → private mirror)  
4. Set secrets → keep `.sourcecraft/ci.yaml` on `main` (`interval: 15m`)

Step-by-step: [REFERENCE.md § Sourcecraft setup](REFERENCE.md#sourcecraft-setup-preferred).

GitHub-hosted Actions cannot call DDX (WAF). GitVerse config is also present under `.gitverse/workflows/` if you prefer that host.
