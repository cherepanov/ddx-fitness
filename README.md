# DDX Fitness CLI

Book and list DDX group trainings via the mobile API. Auto-book at **T−24h** with **Sourcecraft** (RU) + **Upstash Redis**.

```bash
cd ~/Downloads/ddx
cp .env.example .env   # then ./ddx auth …
./ddx schedule --club 553 --days 7
./ddx book --timetable-id … --yes
./ddx jobs list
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
