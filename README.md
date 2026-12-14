# DDX Fitness CLI

Book and list DDX group trainings via the mobile API. Auto-book at **T−24h** with **GitHub Actions** + **Upstash Redis**.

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
| [SKILL.md](SKILL.md) | Agent/operator workflow (city → club → book → GHA setup) |
| [REFERENCE.md](REFERENCE.md) | API + auto-book architecture (secrets, Redis keys, workflow) |
| [ddx_api_endpoints_report.md](ddx_api_endpoints_report.md) | Full endpoint inventory |

## Auto-book (quick)

1. Free Redis at [Upstash](https://console.upstash.com) → REST URL + token  
2. GitHub secrets: `DDX_ACCESS_TOKEN`, `DDX_REFRESH_TOKEN`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`  
3. Commit `jobs.json` + enable `.github/workflows/ddx-autobook.yml` (`*/5` cron)

State keys and booking semantics: [REFERENCE.md § Auto-book](REFERENCE.md#auto-book-github-actions--upstash).
