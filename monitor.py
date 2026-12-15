import asyncio
import html
import logging
import os
import random
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import FSInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder

from client import RateLimited, VintedClient, VintedError, normalize, per_page_for, to_api_params
from db import Database
from filters import parse_words, passes

log = logging.getLogger(__name__)

HTML_MIN_INTERVAL = float(os.getenv("HTML_MIN_INTERVAL", "15"))  # пошуки «через сторінку» (3,7 МБ) не частіше, ніж раз на стільки с
DEEP_MIN_INTERVAL = float(os.getenv("DEEP_MIN_INTERVAL", "2"))  # не частіше раз на стільки с на один пошук (глибоке читання 96 оголошень)
BUDGET_SHARE = float(os.getenv("BUDGET_SHARE", "0.75"))        # яку частку місячного трафіку віддаємо на глибокі перевірки
MAX_NEW_PER_CYCLE = 60        # скільки сповіщень максимум за цикл на пошук
RATE_LIMIT_PAUSE = 60         # пауза після 429
USER_SEND_DELAY = float(os.getenv("USER_SEND_DELAY", "0.5"))  # пауза між сповіщеннями одному юзеру (Telegram терпить короткі пачки)
MAX_BACKLOG_PER_USER = 60     # скільки сповіщень максимум чекає в черзі на одного юзера
WORKER_IDLE = 300             # через скільки секунд бездіяльності воркер юзера завершується
MAX_SEND_RETRIES = 3
TOUCH_EVERY = 3600            # як часто оновлювати seen_at для оголошень, що ще на сторінці
CLEANUP_EVERY = 6 * 3600      # як часто чистити базу
SEEN_MAX_AGE_DAYS = 30        # скільки днів тримати «бачені» оголошення
MAINT_TICK = 600              # як часто перевіряти терміни тарифів
EXPIRY_REMIND = 3 * 86400     # нагадування за 3 дні до кінця тарифу
ALERT_AFTER = 120             # скільки секунд безперервних помилок до сповіщення адміну
DEDUPE_TTL = 600              # одне оголошення одному юзеру не частіше, ніж раз на 10 хв
DEDUPE_MAX = 5000
BACKUP_EVERY = 24 * 3600      # як часто робити резервну копію бази
BACKUP_KEEP = 7               # скільки копій тримати на сервері
BACKUP_SEND_LIMIT = 45 * 1024 * 1024  # ліміт Telegram для ботів ~50 МБ


@dataclass
class SearchStat:
    last_ok: float | None = None
    last_error: str = ""
    fail_since: float | None = None
    alerted: bool = False
    last_touch: float = 0.0
    # реальна швидкість: ковзне середнє (EWMA)
    latency: float | None = None      # скільки триває одна перевірка, с
    period: float | None = None       # реальний інтервал між початками перевірок, с
    last_start: float | None = None
    checks: int = 0

    def record(self, started: float, took: float) -> None:
        if self.last_start is not None:
            gap = started - self.last_start
            if gap < 120:  # довгі прогалини (пауза після 429 тощо) не псують середнє
                self.period = gap if self.period is None else 0.8 * self.period + 0.2 * gap
        self.latency = took if self.latency is None else 0.8 * self.latency + 0.2 * took
        self.last_start = started
        self.checks += 1


class Monitor:
    def __init__(
        self,
        bot: Bot,
        db: Database,
        client: VintedClient,
        interval: float,
        admin_ids: set[int] | None = None,
        tz: ZoneInfo | None = None,
    ):
        self.bot = bot
        self.db = db
        self.client = client
        self.interval = interval                  # мінімальний інтервал (крок планувальника)
        self.admin_ids = admin_ids or set()
        self.tz = tz or ZoneInfo("UTC")

        self.user_queues: dict[int, asyncio.Queue] = {}
        self.user_tasks: dict[int, asyncio.Task] = {}
        self.overflow_users: set[int] = set()
        self.dropped = 0
        self.baselined: set[tuple[str, str]] = set()
        self.rate_limited = False
        self.last_run: dict[tuple[str, str], float] = {}
        self.recent: dict[tuple[int, int], float] = {}

        self.stats: dict[tuple[str, str], SearchStat] = {}
        self.started = time.time()
        self.sent = 0
        self.errors = 0
        self.rate_limit_hits = 0
        self._backup_alerted = False
        self.key_interval: dict[tuple[str, str], float] = {}
        self._deep_seeded: set[tuple[str, str]] = set()           # першу глибоку перевірку після запуску лише запам'ятовуємо
        # вимір затримок: (скільки оголошенню було на Vinted при знаходженні, скільки пролежало в боті)
        self.delays: deque[tuple[float | None, float]] = deque(maxlen=200)
        self._inflight: dict[tuple[str, str], asyncio.Task] = {}
        self._sem = asyncio.Semaphore(max(3, client.pool_size))
        self._check_times: deque[float] = deque(maxlen=20000)  # початки успішних перевірок

    # ---------- публічне ----------
    async def seed(self, domain: str, params: str) -> None:
        """Позначає наявні оголошення як «бачені» (щоб не спамити старими)."""
        items = await self.client.fetch_items(domain, params, per_page=per_page_for(None))
        await self.db.mark_seen(domain, params, [i["id"] for i in items])
        self.baselined.add((domain, params))

    def status_of(self, domain: str, params: str) -> SearchStat:
        return self.stats.get((domain, params), SearchStat())

    def global_stats(self) -> dict:
        return {
            "uptime": time.time() - self.started,
            "sent": self.sent,
            "errors": self.errors,
            "rate_limit_hits": self.rate_limit_hits,
            "queue": sum(q.qsize() for q in self.user_queues.values()),
            "dropped": self.dropped,
            "interval": self.interval,
        }

    def deep_interval(self, n_searches: int | None = None) -> float:
        """Як часто (с) глибоко перевіряти кожен пошук. За замовчуванням: так швидко, як дозволяє
        DEEP_MIN_INTERVAL, без оглядки на ліміт трафіку. LIMIT_BY_TRAFFIC=1 вмикає підлаштування під ліміт."""
        floor = DEEP_MIN_INTERVAL
        if os.getenv("LIMIT_BY_TRAFFIC", "0") != "1":
            return floor
        try:
            budget_gb = float(os.getenv("TRAFFIC_BUDGET_GB", "0") or 0)
        except ValueError:
            budget_gb = 0.0
        if budget_gb <= 0:
            return floor
        n = n_searches if n_searches is not None else len(self.last_run)
        bytes_per_s = budget_gb * 1e9 / (30 * 86400) * BUDGET_SHARE
        return max(floor, n * self.client.avg_deep_bytes / bytes_per_s)

    def speed_stats(self, window: float = 30.0) -> dict:
        """Реальна швидкість за останні `window` секунд."""
        now = time.monotonic()
        while self._check_times and now - self._check_times[0] > 120:
            self._check_times.popleft()
        recent = sum(1 for t in self._check_times if now - t <= window)
        live = [
            s for s in self.stats.values()
            if s.last_start is not None and now - s.last_start <= 60 and s.period is not None
        ]
        lat = [s.latency for s in live if s.latency is not None]
        per = [s.period for s in live]
        return {
            "rate": recent / window,
            "avg_latency": sum(lat) / len(lat) if lat else None,
            "min_period": min(per) if per else None,
            "avg_period": sum(per) / len(per) if per else None,
            "searches": len(live),
        }

    async def run(self) -> None:
        maintenance = asyncio.create_task(self._maintenance())
        try:
            while True:
                t0 = time.monotonic()
                await self._check_due()
                if self.rate_limited:
                    log.warning("429 від Vinted (усі проксі/IP), пауза %s сек", RATE_LIMIT_PAUSE)
                    self.rate_limited = False
                    await asyncio.sleep(RATE_LIMIT_PAUSE)
                # віднімаємо час самих запитів, щоб реальна частота була ближчою до інтервалу
                gap = self.interval + random.uniform(0, self.interval * 0.3)
                await asyncio.sleep(max(0.02, gap - (time.monotonic() - t0)))
        finally:
            maintenance.cancel()
            for task in list(self.user_tasks.values()) + list(self._inflight.values()):
                task.cancel()

    # ---------- обслуговування ----------
    def _fmt_date(self, ts: int) -> str:
        return datetime.fromtimestamp(ts, self.tz).strftime("%d.%m.%Y")

    async def _tell(self, user_id: int, text: str) -> None:
        try:
            await self.bot.send_message(user_id, text)
        except TelegramForbiddenError:
            await self.db.pause_user_searches(user_id)
        except Exception:
            log.exception("Не вдалося написати користувачу %s", user_id)

    @property
    def backup_dir(self) -> str:
        return os.path.join(os.path.dirname(os.path.abspath(self.db.path)), "backups")

    async def backup_now(self, send_to: list[int] | None = None) -> str:
        """Створює копію бази й надсилає файл адмінам (або лише вказаним)."""
        path = await self.db.backup(self.backup_dir, BACKUP_KEEP)
        await self.db.set_setting("last_backup", str(int(time.time())))
        size = os.path.getsize(path)
        caption = (
            f"💾 Резервна копія бази · {datetime.now(self.tz).strftime('%d.%m.%Y %H:%M')} · "
            f"{size / 1024:.0f} КБ"
        )
        for admin_id in (send_to if send_to is not None else sorted(self.admin_ids)):
            try:
                if size <= BACKUP_SEND_LIMIT:
                    await self.bot.send_document(admin_id, FSInputFile(path), caption=caption)
                else:
                    await self.bot.send_message(
                        admin_id, f"💾 Копію створено на сервері, але файл завеликий для Telegram: {path}"
                    )
            except Exception:
                log.exception("Не вдалося надіслати копію адміну %s", admin_id)
        log.info("Резервну копію створено: %s (%s байт)", path, size)
        return path

    async def _maybe_backup(self) -> None:
        last = int(await self.db.get_setting("last_backup", "0") or 0)
        if time.time() - last < BACKUP_EVERY:
            return
        try:
            await self.backup_now()
            self._backup_alerted = False
        except Exception as e:
            log.exception("Не вдалося створити резервну копію")
            if not self._backup_alerted:
                self._backup_alerted = True
                await self._alert(f"⚠️ Не вдалося створити резервну копію бази: {type(e).__name__}: {e}")

    async def _maintenance(self) -> None:
        last_cleanup = 0.0
        while True:
            await self._maybe_backup()
            try:
                await self._tariff_maintenance()
                if time.time() - last_cleanup >= CLEANUP_EVERY:
                    deleted = await self.db.cleanup_seen(SEEN_MAX_AGE_DAYS)
                    last_cleanup = time.time()
                    log.info("Очищення бази: видалено %s записів", deleted)
            except Exception:
                log.exception("Помилка обслуговування")
            await asyncio.sleep(MAINT_TICK)

    async def _tariff_maintenance(self) -> None:
        now = int(time.time())

        for acc in await self.db.expired_accounts(now):
            uid = acc["user_id"]
            await self.db.set_tariff(uid, "free", None)
            paused = await self.db.enforce_limit(uid)
            text = "⌛ Тариф закінчився, тебе переведено на Безкоштовний."
            if paused:
                text += f"\nПризупинено пошуків: {paused} (ліміт безкоштовного тарифу)."
            text += "\nЩоб продовжити, відкрий «💳 Тариф» і надішли запит."
            await self._tell(uid, text)
            for admin_id in self.admin_ids:
                await self._tell(admin_id, f"⌛ У користувача {uid} закінчився тариф «{acc['tariff']}».")

        for acc in await self.db.expiring_accounts(now, EXPIRY_REMIND):
            await self._tell(
                acc["user_id"],
                f"⏰ Тариф закінчується {self._fmt_date(acc['tariff_until'])}. "
                "Щоб не втратити швидкість і пошуки, відкрий «💳 Тариф» і надішли запит на продовження.",
            )
            await self.db.mark_reminded(acc["user_id"])

    async def _alert(self, text: str) -> None:
        log.warning("ALERT: %s", text)
        for admin_id in self.admin_ids:
            try:
                await self.bot.send_message(admin_id, text)
            except Exception:
                log.exception("Не вдалося надіслати сповіщення адміну")

    async def _ok(self, key: tuple[str, str]) -> None:
        st = self.stats.setdefault(key, SearchStat())
        if st.alerted:
            down = int(time.time() - (st.fail_since or time.time()))
            await self._alert(f"✅ Відновилось: {key[0]} (не працювало ~{down} с)")
        st.last_ok = time.time()
        st.fail_since = None
        st.alerted = False
        st.last_error = ""

    async def _fail(self, key: tuple[str, str], error: str) -> None:
        self.errors += 1
        st = self.stats.setdefault(key, SearchStat())
        now = time.time()
        st.last_error = error
        if st.fail_since is None:
            st.fail_since = now
        if not st.alerted and now - st.fail_since >= ALERT_AFTER:
            st.alerted = True
            await self._alert(
                f"⚠️ Пошук не працює вже {int(now - st.fail_since)} с\n"
                f"{key[0]}\nПомилка: {error}\n\n"
                "Якщо так у всіх пошуків, Vinted міг змінити API."
            )

    # ---------- перевірка ----------
    async def _check_due(self) -> None:
        """Перевіряє лише ті пошуки, яким настав час (інтервал залежить від тарифів підписників)."""
        rows = await self.db.search_intervals()
        now = time.monotonic()
        deep = self.deep_interval(len(rows))
        keys = set()
        for r in rows:
            key = (r["domain"], r["params"])
            keys.add(key)
            if key in self._inflight:
                continue  # попередня перевірка цього пошуку ще йде: не накладаємо нову
            wait = max(float(r["interval"]), self.interval)
            if to_api_params(key[1]) is None:
                wait = max(wait, HTML_MIN_INTERVAL)  # важка сторінка: часто не качаємо, інакше з'їсть увесь трафік
            else:
                wait = max(wait, deep)               # глибока перевірка: частота під ліміт трафіку
            self.key_interval[key] = wait
            if now - self.last_run.get(key, float("-inf")) >= wait:
                self.last_run[key] = now
                task = asyncio.create_task(self._run_one(key))
                self._inflight[key] = task
                task.add_done_callback(lambda _t, k=key: self._inflight.pop(k, None))
        for key in list(self.last_run):
            if key not in keys:
                del self.last_run[key]

    async def _run_one(self, key: tuple[str, str]) -> None:
        """Одна перевірка пошуку. Кожен пошук працює незалежно: повільний не гальмує швидкі."""
        async with self._sem:
            t0 = time.monotonic()
            try:
                await self._check(*key)
                self.stats.setdefault(key, SearchStat()).record(t0, time.monotonic() - t0)
                self._check_times.append(t0)
                await self._ok(key)
            except RateLimited:
                self.rate_limited = True
                self.rate_limit_hits += 1
                await self._fail(key, "429 (забагато запитів)")
            except VintedError as e:
                log.warning("%s: %s", key[0], e)
                await self._fail(key, str(e))
            except Exception as e:
                log.exception("Помилка перевірки %s", key[0])
                await self._fail(key, f"{type(e).__name__}: {e}")

    async def _check(self, domain: str, params: str) -> None:
        key = (domain, params)
        interval = self.key_interval.get(key)

        items = await self.client.fetch_items(domain, params, per_page=per_page_for(interval))
        ids = [i["id"] for i in items]

        # Перша глибока перевірка після запуску: лише запам'ятовуємо, щоб старі оголошення
        # з глибини списку не прийшли як «нові»
        if key not in self._deep_seeded:
            self._deep_seeded.add(key)
            self.baselined.add(key)
            await self.db.mark_seen(domain, params, ids)
            self.stats.setdefault(key, SearchStat()).last_touch = time.time()
            return

        # Страховка: якщо seed при додаванні не відпрацював
        if key not in self.baselined:
            self.baselined.add(key)
            if not await self.db.has_seen(domain, params):
                await self.db.mark_seen(domain, params, ids)
                self.stats.setdefault(key, SearchStat()).last_touch = time.time()
                return

        new_ids = set(await self.db.filter_new(domain, params, ids))
        if new_ids:
            await self.db.mark_seen(domain, params, list(new_ids))

            # шлемо від старих до нових (id зростає з часом)
            new_items = sorted(
                (i for i in items if i["id"] in new_ids), key=lambda i: i["id"]
            )[-MAX_NEW_PER_CYCLE:]

            subscribers = await self.db.subscribers(domain, params)
            for raw in new_items:
                item = normalize(raw, domain)
                for sub in subscribers:
                    if not passes(
                        item,
                        parse_words(sub["include_words"]),
                        parse_words(sub["exclude_words"]),
                        sub["price_min"],
                        sub["price_max"],
                    ):
                        continue
                    if self._already_sent(sub["user_id"], item["id"]):
                        continue
                    quiet = (sub["quiet_from"], sub["quiet_to"])
                    self._enqueue(
                        sub["user_id"],
                        {"sid": sub["id"], "name": sub["name"], "quiet": quiet, "item": item,
                         "t_found": time.time()},
                    )

        # Раз на годину оновлюємо мітку часу для оголошень, що ще на сторінці,
        # щоб очищення бази не видалило їх і вони не прийшли повторно як «нові».
        st = self.stats.setdefault(key, SearchStat())
        if time.time() - st.last_touch > TOUCH_EVERY:
            await self.db.mark_seen(domain, params, ids)
            st.last_touch = time.time()

    def _already_sent(self, user_id: int, item_id: int) -> bool:
        """Те саме оголошення двічі одному юзеру (збіг двох його пошуків) не шлемо."""
        now = time.time()
        if len(self.recent) > DEDUPE_MAX:
            self.recent = {k: t for k, t in self.recent.items() if now - t < DEDUPE_TTL}
        key = (user_id, item_id)
        if now - self.recent.get(key, 0.0) < DEDUPE_TTL:
            return True
        self.recent[key] = now
        return False

    def _is_quiet(self, quiet: tuple) -> bool:
        start, end = quiet
        if start is None or end is None or start == end:
            return False
        hour = datetime.now(self.tz).hour
        return start <= hour < end if start < end else (hour >= start or hour < end)

    # ---------- відправка ----------
    def _enqueue(self, user_id: int, payload: dict) -> None:
        q = self.user_queues.get(user_id)
        task = self.user_tasks.get(user_id)
        if q is None or task is None or task.done():
            q = asyncio.Queue()
            self.user_queues[user_id] = q
            self.user_tasks[user_id] = asyncio.create_task(self._user_worker(user_id, q))

        # Якщо юзер не встигає читати, викидаємо найстаріше: свіжі важливіші
        while q.qsize() >= MAX_BACKLOG_PER_USER:
            q.get_nowait()
            self.dropped += 1
            self.overflow_users.add(user_id)
        q.put_nowait(payload)

    async def _user_worker(self, user_id: int, q: asyncio.Queue) -> None:
        """Одна черга на користувача: не частіше ~1 повідомлення на секунду."""
        try:
            while True:
                try:
                    payload = await asyncio.wait_for(q.get(), WORKER_IDLE)
                except asyncio.TimeoutError:
                    if q.empty():
                        break
                    continue

                # Пошук могли видалити чи призупинити, поки сповіщення чекало в черзі
                if not await self.db.is_active_search(payload["sid"], user_id):
                    continue

                if not await self._send(user_id, payload):
                    break  # юзер заблокував бота

                await asyncio.sleep(USER_SEND_DELAY)
                if user_id in self.overflow_users:
                    self.overflow_users.discard(user_id)
                    await self._notify_overflow(user_id)
                    await asyncio.sleep(USER_SEND_DELAY)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Помилка воркера користувача %s", user_id)
        finally:
            if self.user_queues.get(user_id) is q:
                self.user_queues.pop(user_id, None)
                self.user_tasks.pop(user_id, None)

    async def _notify_overflow(self, user_id: int) -> None:
        try:
            await self.bot.send_message(
                user_id,
                "⚠️ Нових оголошень забагато, частину я пропустив. "
                "Звузь фільтри (бренд, розмір, ціна, слова), щоб нічого не губити.",
            )
        except Exception:
            pass

    def _record_delay(self, payload: dict, name: str) -> None:
        now = time.time()
        found_at = payload.get("t_found") or now
        created = payload["item"].get("created_ts")
        age = found_at - created if created else None      # скільки вже було на Vinted
        in_bot = now - found_at                            # черга бота + Telegram
        self.delays.append((age, in_bot))
        log.info("Затримка «%s»: у боті %.1f с%s", name, in_bot,
                 f" · на Vinted було {age:.0f} с" if age is not None else "")

    def delay_stats(self) -> dict:
        ages = [a for a, _ in self.delays if a is not None and -30 < a < 3600]
        bots = [b for _, b in self.delays]
        return {
            "n": len(self.delays),
            "age_avg": sum(ages) / len(ages) if ages else None,
            "age_max": max(ages) if ages else None,
            "bot_avg": sum(bots) / len(bots) if bots else None,
            "bot_max": max(bots) if bots else None,
        }

    async def _send(self, user_id: int, payload: dict) -> bool:
        """False, якщо юзер заблокував бота."""
        item = payload["item"]
        lines = [
            f"🔖 <b>{html.escape(payload['name'])}</b>",
            f"🆕 {html.escape(item['title'])}",
            f"💰 {html.escape(item['price'])}",
        ]
        if item["brand"]:
            lines.append(f"🏷 {html.escape(item['brand'])}")
        if item["size"]:
            lines.append(f"📏 {html.escape(item['size'])}")
        caption = "\n".join(lines)

        kb = InlineKeyboardBuilder()
        kb.button(text="Відкрити на Vinted", url=item["url"])
        markup = kb.as_markup()
        silent = self._is_quiet(payload["quiet"])

        for _ in range(MAX_SEND_RETRIES):
            try:
                if item["photo"]:
                    try:
                        await self.bot.send_photo(
                            user_id, item["photo"], caption=caption,
                            reply_markup=markup, disable_notification=silent,
                        )
                        self.sent += 1
                        self._record_delay(payload, payload["name"])
                        return True
                    except TelegramBadRequest:
                        pass  # фото не підійшло, шлемо текстом
                await self.bot.send_message(
                    user_id, caption, reply_markup=markup, disable_notification=silent
                )
                self.sent += 1
                self._record_delay(payload, payload["name"])
                return True
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 0.5)
            except TelegramForbiddenError:
                log.info("Юзер %s заблокував бота, ставлю його пошуки на паузу", user_id)
                await self.db.pause_user_searches(user_id)
                return False
        log.warning("Не вдалося надіслати користувачу %s після %s спроб", user_id, MAX_SEND_RETRIES)
        return True
