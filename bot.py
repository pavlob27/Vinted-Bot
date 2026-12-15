import asyncio
import logging
import os
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import ErrorEvent
from dotenv import load_dotenv

import admin_handlers
import user_handlers
from access import AccessMiddleware
from client import VintedClient, load_proxies
from ctx import ctx
from db import Database
from monitor import Monitor

load_dotenv()

BOT_TOKEN = os.environ["BOT_TOKEN"]
DB_PATH = os.getenv("DB_PATH", "vinted.db")
CHECK_INTERVAL = float(os.getenv("CHECK_INTERVAL", "1"))  # крок планувальника (мінімальний інтервал)
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_ID", "").replace(";", ",").split(",") if x.strip().isdigit()}
TZ = ZoneInfo(os.getenv("TZ", "Europe/Warsaw"))


HARMLESS = ("query is too old", "query id is invalid", "message is not modified")


async def on_error(event: ErrorEvent) -> bool:
    """Застарілі натискання кнопок (після збою мережі) нешкідливі: не засмічуємо логи."""
    exc = event.exception
    if isinstance(exc, TelegramBadRequest) and any(s in str(exc).lower() for s in HARMLESS):
        logging.info("Пропущено застаріле оновлення: %s", exc)
        return True
    logging.error("Помилка обробки оновлення", exc_info=exc)
    return True


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not ADMIN_IDS:
        logging.warning("ADMIN_ID не задано: адмін-панель буде недоступна!")

    db = Database(DB_PATH)
    await db.connect()
    for admin_id in ADMIN_IDS:
        await db.ensure_admin(admin_id)

    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    proxies = load_proxies(os.getenv("PROXIES_FILE", "proxies.txt"))
    if proxies:
        logging.info("Пул проксі: %s шт. (запити йдуть лише через них)", len(proxies))
    else:
        logging.info("Проксі не задано: запити йдуть напряму з IP сервера")
    client = VintedClient(proxies)
    monitor = Monitor(bot, db, client, CHECK_INTERVAL, ADMIN_IDS, TZ)

    ctx.bot, ctx.db, ctx.monitor, ctx.tz, ctx.admin_ids = bot, db, monitor, TZ, ADMIN_IDS

    dp = Dispatcher()
    dp.errors.register(on_error)
    dp.message.outer_middleware(AccessMiddleware())
    dp.callback_query.outer_middleware(AccessMiddleware())
    dp.include_router(admin_handlers.router)   # спершу адмін (фільтр IsAdmin)
    dp.include_router(user_handlers.router)    # останнім: містить загальний fallback

    monitor_task = asyncio.create_task(monitor.run())
    try:
        await dp.start_polling(bot)
    finally:
        monitor_task.cancel()
        await client.close()
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
