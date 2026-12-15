# Vinted Bot

Telegram-бот (aiogram 3), який стежить за каталогами Vinted за посиланнями з фільтрами
і надсилає сповіщення про нові оголошення. Є кілька користувачів, схвалення адміном, тарифи,
іменовані пошуки, адмін-панель і резервні копії.

## Запуск (Docker)

```bash
git clone <URL-репозиторію> vinted-bot && cd vinted-bot
cp .env.example .env              # впишіть BOT_TOKEN та ADMIN_ID
cp proxies.example.txt proxies.txt   # впишіть свої проксі (або залиште порожнім для прямого з'єднання)
docker compose up -d --build
docker compose logs --tail 30
```

Докладніше про налаштування і розгортання — у `DEPLOY.md`.

## Що не зберігається в репозиторії

`.env` (токен бота), `proxies.txt` (логіни й паролі проксі) і база `*.db` — вони у `.gitignore`.
