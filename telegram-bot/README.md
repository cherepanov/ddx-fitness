# DDX Telegram bot — Serverless (future)

Telegram Serverless (`tgcloud`) scaffold is parked here until BotFather
grants Serverless access for `@ai_cherepusick_bot`.

**Do not deploy yet.** Inbound commands currently run via Python
`getUpdates` inside Sourcecraft CI (`./ddx jobs run` → `bot.process_updates`).

When Serverless appears in @BotFather → bot → Serverless:

```bash
cd telegram-bot
npx tgcloud login
npx tgcloud push
```
