# Vinted Bot

A Telegram bot (aiogram 3) that watches Vinted catalogs and messages you the moment a new listing matching your filters appears.

*Українською: докладніша інструкція з розгортання є у [docs/DEPLOY.uk.md](docs/DEPLOY.uk.md); бот має український і англійський інтерфейс.*

## Features

- Watches any Vinted catalog link with its filters; one named search per link.
- Fast mode through Vinted's JSON API (with a cache bypass, so new listings arrive within seconds); falls back to reading the page for filters the API does not support (colour, material).
- Extra filters on top of the link: required words, excluded words, minimum and maximum price.
- Several users: admin approval (or open / closed registration), plans with a search limit and a check interval, plan expiry reminders.
- Admin panel: requests, users, plans, registration mode, broadcast, statistics, live state of every search, database backups.
- Quiet hours (silent notifications at night), pause / resume per search straight from the notification.
- Optional proxy pool with automatic disabling of proxies that get 429 / 403.
- Interface in English and Ukrainian, switchable per user (`/lang`).

## Quick start (Docker)

```bash
git clone <repository-url> vinted-bot && cd vinted-bot
cp .env.example .env                  # put your BOT_TOKEN and ADMIN_ID into it
cp proxies.example.txt proxies.txt    # add proxies, or leave it as is to connect directly
docker compose up -d --build
docker compose logs --tail 30         # look for "Start polling"
```

Create the bot token in [@BotFather](https://t.me/BotFather); your numeric Telegram ID (for `ADMIN_ID`) is shown by the bot's `/id` command, or by any "get my ID" bot.

A step-by-step guide for a fresh VPS (SSH key, Docker, first IP check, updates, backups, proxies) is in [docs/DEPLOY.md](docs/DEPLOY.md).

## Configuration (`.env`)

| Variable | Meaning |
|---|---|
| `BOT_TOKEN` | Telegram bot token (required) |
| `ADMIN_ID` | Telegram ID(s) of the administrator(s), comma-separated (required for the admin panel) |
| `TZ` | Time zone for dates and quiet hours, e.g. `Europe/Warsaw` |
| `CHECK_INTERVAL` | Scheduler step, seconds; the real interval of a search comes from the user's plan |
| `DEEP_MIN_INTERVAL` | Minimum seconds between two deep checks of one search (default 2) |
| `CACHE_BUST` | `1` (default) bypasses Vinted's 2-minute response cache; `0` turns it off |
| `TRAFFIC_BUDGET_GB` | Monthly proxy traffic allowance, only used for a hint in the statistics |
| `PROXIES_FILE` | Path to the proxy list (set by `docker-compose.yml`) |

More knobs (`DEEP_PER_PAGE`, `HTML_MIN_INTERVAL`, `USER_SEND_DELAY`, `SESSION_ROTATE_S`, `LIMIT_BY_TRAFFIC`, `BUDGET_SHARE`) are documented in the comments of `app/monitor.py` and `app/client.py`.

## Project structure

```
app/    the bot (bot.py, client.py, monitor.py, db.py, i18n.py, handlers, ...)
tools/  helper scripts: probe_proxy.py (check proxies), probe_403.py (diagnose 403 answers)
docs/   deployment guide (English and Ukrainian)
Dockerfile, docker-compose.yml, .env.example, proxies.example.txt, requirements.txt
```

`/lagtest <link>` (admin) is a diagnostic that compares several ways of reading a search and reports how far each lags behind the fastest one.

## Languages

All user-facing texts live in `app/i18n.py` as `key -> (English, Ukrainian)`. New users get the language of their Telegram client; they can change it in Settings or with `/lang`. To add a language, add its code to `LANGS` and one more translation to each entry.

## What is not in the repository

`.env` (bot token), `proxies.txt` (proxy logins and passwords) and the database `*.db` are listed in `.gitignore` and `.dockerignore`. Never commit them.

## Disclaimer

This project is for educational purposes. You are responsible for how you use it, including compliance with Vinted's terms of use and the laws of your country. The authors are not affiliated with Vinted and do not guarantee that the bot keeps working: the website can change at any time.

## Authors

- [pavlob27](https://github.com/pavlob27): idea, testing, deployment
- Claude (Anthropic): code and documentation (co-author)

## License

MIT, see [LICENSE](LICENSE).
