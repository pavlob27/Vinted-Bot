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
CHECK_INTERVAL = float(os.getenv("CHECK_INTERVAL", "1"))  # scheduler step (the minimum interval)
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_ID", "").replace(";", ",").split(",") if x.strip().isdigit()}
TZ = ZoneInfo(os.getenv("TZ", "Europe/Warsaw"))


HARMLESS = ("query is too old", "query id is invalid", "message is not modified")


async def on_error(event: ErrorEvent) -> bool:
    """Stale button presses (after a network failure) are harmless: do not clutter the log."""
    exc = event.exception
    if isinstance(exc, TelegramBadRequest) and any(s in str(exc).lower() for s in HARMLESS):
        logging.info("Skipped a stale update: %s", exc)
        return True
    logging.error("Error while handling an update", exc_info=exc)
    return True


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not ADMIN_IDS:
        logging.warning("ADMIN_ID is not set: the admin panel will be unavailable!")

    db = Database(DB_PATH)
    await db.connect()
    for admin_id in ADMIN_IDS:
        await db.ensure_admin(admin_id)
    ctx.langs = await db.load_langs()

    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    proxies = load_proxies(os.getenv("PROXIES_FILE", "proxies.txt"))
    if proxies:
        logging.info("Proxy pool: %s (requests go only through them)", len(proxies))
    else:
        logging.info("No proxies configured: requests go directly from the server IP")
    client = VintedClient(proxies)
    monitor = Monitor(bot, db, client, CHECK_INTERVAL, ADMIN_IDS, TZ)

    ctx.bot, ctx.db, ctx.monitor, ctx.tz, ctx.admin_ids = bot, db, monitor, TZ, ADMIN_IDS

    dp = Dispatcher()
    dp.errors.register(on_error)
    dp.message.outer_middleware(AccessMiddleware())
    dp.callback_query.outer_middleware(AccessMiddleware())
    dp.include_router(admin_handlers.router)   # admin first (IsAdmin filter)
    dp.include_router(user_handlers.router)    # last: it contains the catch-all fallback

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
