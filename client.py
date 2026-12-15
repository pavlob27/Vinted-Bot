import asyncio
import json
import logging
import os
import random
import re
import time
from collections import deque
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx

log = logging.getLogger(__name__)

# Параметри зі сторінки, які ми задаємо самі
DROP_PARAMS = {"page", "per_page", "order", "time", "search_id", "srt_item_id"}
DEBUG_FILE = "debug_catalog.html"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8",
}


# API визначає мову відповіді за заголовком Locale (а не Accept-Language)
LOCALES = {
    "pl": "pl-PL", "de": "de-DE", "fr": "fr-FR", "it": "it-IT", "es": "es-ES",
    "cz": "cs-CZ", "sk": "sk-SK", "nl": "nl-NL", "lt": "lt-LT", "pt": "pt-PT",
    "se": "sv-SE", "dk": "da-DK", "fi": "fi-FI", "hu": "hu-HU", "ro": "ro-RO",
    "at": "de-AT", "be": "fr-BE", "lu": "fr-LU", "hr": "hr-HR", "gr": "el-GR",
    "co.uk": "en-GB", "com": "en-US",
}


def locale_for(domain: str) -> str | None:
    """vinted.pl -> pl-PL. Для невідомого домену заголовок не додаємо."""
    return LOCALES.get(domain.removeprefix("vinted."))


class VintedError(Exception):
    pass


class RateLimited(VintedError):
    pass


class Blocked(VintedError):
    """403 навіть після оновлення cookie: цей IP, схоже, заблокований."""


class NetworkError(VintedError):
    """Збій мережі (DNS, таймаут, обрив). Повторний запит іншим шляхом не допоможе."""


def build_url(domain: str, target: str) -> str:
    """target = '/catalog/2536-slug?brand_ids[]=53' (або старий формат: лише query)."""
    if target.startswith("/"):
        path, _, query = target.partition("?")
    else:
        path, query = "/catalog", target
    pairs = [(k, v) for k, v in parse_qsl(query) if k not in DROP_PARAMS]
    pairs.append(("order", "newest_first"))
    return f"https://www.{domain}{path}?{urlencode(pairs)}"


# ---------- парсинг сторінки каталогу (дані Next.js у самій сторінці) ----------
_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_ITEMS_MARKER = '"items":{"items":['


def _clean(value) -> str:
    """Vinted кладе '$undefined' замість порожніх значень."""
    if isinstance(value, str) and not value.startswith("$"):
        return value
    return ""


def _amount(obj) -> float | None:
    try:
        return float(obj["amount"])
    except (TypeError, KeyError, ValueError):
        return None


def _money(obj) -> str:
    if isinstance(obj, dict) and obj.get("amount") is not None:
        return f"{obj['amount']} {obj.get('currencyCode', '')}".strip()
    return ""


def parse_catalog_html(text: str, domain: str) -> list[dict] | None:
    """Повертає список оголошень або None, якщо дані на сторінці не знайдено."""
    chunks = []
    for m in _PUSH_RE.finditer(text):
        try:
            chunks.append(json.loads(m.group(1)))
        except ValueError:
            continue
    payload = "".join(chunks)

    start = payload.find(_ITEMS_MARKER)
    if start == -1:
        return None
    try:
        raw_items, _ = json.JSONDecoder().raw_decode(
            payload[start + len(_ITEMS_MARKER) - 1:]
        )
    except ValueError:
        return None

    items: dict[int, dict] = {}
    for el in raw_items:
        pi = el.get("productItem") if isinstance(el, dict) else None
        if not isinstance(pi, dict) or "id" not in pi:
            continue
        item_id = int(pi["id"])

        price = _money(pi.get("price"))
        total = _money(pi.get("totalItemPrice"))
        price_text = price or "—"
        if price and total and total != price:
            price_text += f" (разом {total})"

        box = pi.get("itemBox") or {}
        photos = pi.get("photos") or []
        photo = (photos[0].get("url") if photos and isinstance(photos[0], dict) else None) \
            or _clean(pi.get("thumbnailUrl")) or None

        path = pi.get("url") or f"/items/{item_id}"
        url = path if path.startswith("http") else f"https://www.{domain}{path}"

        items[item_id] = {
            "id": item_id,
            "title": pi.get("title") or "Без назви",
            "price": price_text,
            "brand": _clean(box.get("firstLine")),
            "size": _clean(box.get("secondLine")),
            "url": url,
            "photo": photo,
            "price_value": _amount(pi.get("price")),
        }
    return list(items.values())


# ---------- швидкий шлях: JSON endpoint api.<домен>/svc-catalogue/items ----------
PER_PAGE = "20"


# Нові оголошення Vinted вставляє в список НЕ зверху (за тестом: медіана позиції 15, інколи 95),
# тому читаємо глибоко. Більше 96 за раз API не віддає.
DEEP_PER_PAGE = os.getenv("DEEP_PER_PAGE", "96")
# як часто оновлювати сесію (cookie), секунд; 0 = ніколи. Стара сесія іноді віддає каталог, що «завмер»
SESSION_ROTATE_S = float(os.getenv("SESSION_ROTATE_S", "600"))


def per_page_for(interval: float | None) -> str:
    """Скільки оголошень читати за повну перевірку (параметр інтервалу лишено для сумісності)."""
    return DEEP_PER_PAGE


# Vinted кешує відповіді API приблизно на 2 хвилини за ключем запиту, у який входять price_to / price_from
# (вимір у браузері: звичайний запит оновлюється пачками раз на 2 хв, а запит із щоразу іншим price_to
# отримує нові оголошення безперервно, у середньому на ~40 с раніше). Тому кожен запит робимо з унікальним
# значенням цих параметрів, не змінюючи результат: оголошення за межами ціни користувача відкидаємо самі.
CACHE_BUST = os.getenv("CACHE_BUST", "1") != "0"
_bust_n = random.randrange(0, 10**6)


def _num(v: str) -> float | None:
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        return None


def bust_params(pairs: list[tuple[str, str]]) -> tuple[list[tuple[str, str]], float | None, float | None]:
    """(параметри з унікальним ключем кешу, нижня межа ціни, верхня межа ціни користувача)."""
    global _bust_n
    d = dict(pairs)
    hi = _num(d["price_to"]) if "price_to" in d else None
    lo = _num(d["price_from"]) if "price_from" in d else None
    if ("price_to" in d and hi is None) or ("price_from" in d and lo is None):
        return pairs, None, None  # дивне значення: нічого не чіпаємо
    _bust_n += 1
    n = _bust_n
    out = [(k, v) for k, v in pairs if k not in ("price_to", "price_from")]
    if hi is None:
        # верхньої межі немає: щоразу інше велике число, на результат не впливає
        out.append(("price_to", str(1_000_000 + random.randrange(900_000_000))))
        if lo is not None:
            out.append(("price_from", d["price_from"]))
        return out, lo, None
    # верхня межа є: додаємо копійки (до +0,99) і трохи опускаємо нижню (до -0,99); комбінацій 99*99
    a, b = n % 99 + 1, (n // 99) % 99
    out.append(("price_to", f"{hi + a / 100:.2f}"))
    base_lo = lo or 0.0
    out.append(("price_from", f"{max(0.0, base_lo - b / 100) if base_lo > 0 else b / 100:.2f}"))
    return out, lo, hi


def _outside_price(item: dict, lo: float | None, hi: float | None) -> bool:
    pv = item.get("price_value")
    if not isinstance(pv, (int, float)):
        return False
    return (hi is not None and pv > hi + 1e-9) or (lo is not None and pv < lo - 1e-9)


# Перевірено тестом: категорія, бренд, розмір, стан реально фільтрують. Старі (brand_ids, catalog[]...) API ігнорує.
API_RENAMES = {
    "catalog[]": "attribute_ids[catalog]",
    "catalog_ids[]": "attribute_ids[catalog]",
    "catalog_ids": "attribute_ids[catalog]",
    "catalog": "attribute_ids[catalog]",
    "brand_ids[]": "attribute_ids[brand]",
    "brand_ids": "attribute_ids[brand]",
    "size_ids[]": "attribute_ids[size]",
    "size_ids": "attribute_ids[size]",
    "status_ids[]": "attribute_ids[status]",
    "status_ids": "attribute_ids[status]",
}
# Колір і матеріал НЕ перевірені: з ними бот іде через сторінку (повільніше, але точно).
API_PASSTHROUGH = {"search_text", "price_from", "price_to", "currency"}
API_IGNORED = DROP_PARAMS | {"disabled_personalization"}


def to_api_params(target: str) -> list[tuple[str, str]] | None:
    """Переводить фільтри зі ссилки в параметри швидкого API.
    Повертає None, якщо є фільтр, який ми не перевіряли (тоді йдемо через сторінку)."""
    if target.startswith("/"):
        path, _, query = target.partition("?")
    else:
        path, query = "/catalog", target

    grouped: dict[str, list[str]] = {}
    for key, value in parse_qsl(query, keep_blank_values=True):
        if key in API_IGNORED or value == "":
            continue
        if key in API_RENAMES:
            grouped.setdefault(API_RENAMES[key], []).extend(v for v in value.split(",") if v)
        elif key in API_PASSTHROUGH:
            grouped.setdefault(key, []).append(value)
        else:
            return None

    # Категорія може бути в шляху: /catalog/2536-jackets
    m = re.match(r"^/catalog/(\d+)", path)
    if m and "attribute_ids[catalog]" not in grouped:
        grouped["attribute_ids[catalog]"] = [m.group(1)]

    return [(k, ",".join(v)) for k, v in grouped.items()]


def _photo_ts(photo: dict) -> float | None:
    """Час публікації за версією Vinted (саме з нього сайт рахує «teraz / 2 хв тому»)."""
    for src in (photo.get("high_resolution"), photo):
        if isinstance(src, dict):
            ts = src.get("timestamp")
            if isinstance(ts, (int, float)) and ts > 1_000_000_000:
                return float(ts)
    return None


def normalize_api_item(it: dict, domain: str) -> dict:
    price = _money_api(it.get("price"))
    total = _money_api(it.get("total_item_price"))
    price_text = price or "—"
    if price and total and total != price:
        price_text += f" (разом {total})"

    box = it.get("item_box") or {}
    photo = it.get("photo") or {}
    path = it.get("url") or f"/items/{it['id']}"

    return {
        "id": int(it["id"]),
        "title": it.get("title") or "Без назви",
        "price": price_text,
        "brand": box.get("first_line") or "",
        "size": box.get("second_line") or "",
        "url": path if path.startswith("http") else f"https://www.{domain}{path}",
        "photo": photo.get("url") or photo.get("full_size_url"),
        "price_value": _amount(it.get("price")),
        "created_ts": _photo_ts(photo),
    }


def _money_api(obj) -> str:
    if isinstance(obj, dict) and obj.get("amount") is not None:
        return f"{obj['amount']} {obj.get('currency_code', '')}".strip()
    return ""


def normalize(item: dict, domain: str) -> dict:
    return item  # обидва шляхи вже віддають потрібний формат


# ---------- пул проксі ----------
BAN_429 = 60          # на скільки секунд відключаємо проксі після 429
BAN_403 = 300         # ... після 403
BAN_NET = 20          # ... після мережевого збою
MAX_TRIES = 3         # скільки різних проксі пробуємо за один запит
PROXY_TIMEOUT = 8     # через проксі чекаємо менше, щоб швидко перейти до іншого


def _mask(proxy: str) -> str:
    """Лише хост і порт: логін і пароль у логи не потрапляють."""
    u = urlparse(proxy)
    return f"{u.hostname}:{u.port}" if u.hostname else "?"


def _normalize_proxy(line: str) -> str | None:
    """Приводить рядок до http://[логін:пароль@]хост:порт. None, якщо формат незрозумілий."""
    line = line.strip().strip(",;")
    if "://" in line:
        scheme = line.split("://", 1)[0].lower()
        if scheme.startswith("socks"):
            log.warning("SOCKS-проксі не підтримуються (потрібен тип HTTP/HTTPS), рядок пропущено")
            return None
        return line
    if "@" in line:  # логін:пароль@хост:порт
        return f"http://{line}"
    parts = line.split(":")
    if len(parts) == 5 and re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", parts[4]):
        parts = parts[:4]  # хост:порт:логін:пароль:IP — п'яте поле (IP) відкидаємо
    if len(parts) == 4:  # хост:порт:логін:пароль
        host, port, user, pwd = parts
        return f"http://{user}:{pwd}@{host}:{port}"
    if len(parts) == 2 and parts[1].isdigit():  # хост:порт (авторизація за IP сервера, без логіна)
        return f"http://{parts[0]}:{parts[1]}"
    return None


def load_proxies(path: str) -> list[str]:
    """Файл: по одному проксі на рядок. Формати: http://логін:пароль@хост:порт, логін:пароль@хост:порт,
    хост:порт:логін:пароль, хост:порт (якщо проксі авторизує за IP сервера). Порожні рядки та # ігноруються."""
    if not path or not os.path.isfile(path):
        return []
    out, skipped = [], 0
    with open(path, encoding="utf-8-sig") as f:  # utf-8-sig: прибирає невидимий BOM з початку файлу з Windows
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            proxy = _normalize_proxy(line)
            if proxy:
                out.append(proxy)
            else:
                skipped += 1
    if skipped:
        log.warning("Проксі: пропущено %d рядків невідомого формату (завантажено %d)", skipped, len(out))
    return out


class Slot:
    """Один «вихід в інтернет»: проксі (або пряме з'єднання) зі своїми cookie."""

    def __init__(self, idx: int, proxy: str | None) -> None:
        self.idx = idx
        self.proxy = proxy
        self.name = _mask(proxy) if proxy else "напряму"
        self.clients: dict[str, httpx.AsyncClient] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.banned_until = 0.0
        self.ban_reason = ""
        self.cookie_born: dict[str, float] = {}  # коли отримано cookie для домену
        # у кожного слота свій момент оновлення сесії, щоб усі не оновлювались одночасно
        self.rotate_s = SESSION_ROTATE_S * random.uniform(0.7, 1.3)
        self.last_used = 0.0
        self.ok = 0
        self.rate_limited = 0
        self.net_errors = 0

    @property
    def banned(self) -> bool:
        return time.monotonic() < self.banned_until

    def ban(self, seconds: float, reason: str) -> None:
        if self.proxy:  # пряме з'єднання не відключаємо: інакше бот зупиниться
            self.banned_until = time.monotonic() + seconds
            self.ban_reason = reason

    def client(self, domain: str) -> httpx.AsyncClient:
        if domain not in self.clients:
            kw = {"proxy": self.proxy} if self.proxy else {}
            self.clients[domain] = httpx.AsyncClient(
                http2=True, headers=HEADERS, follow_redirects=True,
                timeout=PROXY_TIMEOUT if self.proxy else 15, **kw,
            )
            self.locks[domain] = asyncio.Lock()
        return self.clients[domain]


class VintedClient:
    def __init__(self, proxies: list[str] | None = None) -> None:
        self._slots = [Slot(i, p) for i, p in enumerate(proxies)] if proxies else [Slot(0, None)]
        self._announced: set[str] = set()
        self._traffic: deque[tuple[float, int]] = deque(maxlen=100000)  # (час, байтів)
        self._started = time.monotonic()
        self.bytes_total = 0
        self.avg_deep_bytes = 41000.0  # середній розмір відповіді на 96 оголошень (уточнюється з реальних запитів)
        self.bytes_html = 0   # з них — читання повної сторінки (режим «сторінка»)
        # сторінка важить ~3,7 МБ: не парсимо кілька одночасно (економія пам'яті)
        self._html_sem = asyncio.Semaphore(1)

    # ----- пул -----
    @property
    def pool_size(self) -> int:
        return len(self._slots)

    def pool_summary(self) -> str | None:
        """Рядок для /status. None, якщо проксі не використовуються."""
        if not self._slots[0].proxy:
            return None
        banned = [s for s in self._slots if s.banned]
        rl = sum(s.rate_limited for s in self._slots)
        net = sum(s.net_errors for s in self._slots)
        text = f"Проксі: {len(self._slots) - len(banned)} активних з {len(self._slots)}"
        if banned:
            text += " (відключені: " + ", ".join(s.name for s in banned) + ")"
        return text + f" · 429: {rl} · мережевих збоїв: {net}"

    def _pick(self) -> Slot | None:
        """Вільний слот, яким користувались найдавніше (рівномірний розподіл)."""
        free = [s for s in self._slots if not s.banned]
        if not free:
            return None
        slot = min(free, key=lambda s: s.last_used)
        slot.last_used = time.monotonic()
        return slot

    async def _run(self, op):
        """Виконує op(slot); при 429/403/збої мережі відключає проксі й пробує інший."""
        last: Exception | None = None
        for _ in range(min(MAX_TRIES, len(self._slots))):
            slot = self._pick()
            if slot is None:
                break
            try:
                result = await op(slot)
                slot.ok += 1
                return result
            except RateLimited as e:
                slot.rate_limited += 1
                slot.ban(BAN_429, "429")
                last = e
            except Blocked as e:
                slot.ban(BAN_403, "403")
                last = e
            except NetworkError as e:
                slot.net_errors += 1
                slot.ban(BAN_NET, "мережа")
                last = e
                log.info("Проксі %s: %s", slot.name, e)
        if last is not None:
            raise last
        # усі слоти відключені: скажемо, чому
        soon = min(self._slots, key=lambda s: s.banned_until)
        if soon.ban_reason == "мережа":
            raise NetworkError("усі проксі тимчасово недоступні (мережа)")
        raise RateLimited("усі проксі тимчасово відключені")

    def _note_bytes(self, r) -> None:
        n = int(getattr(r, "num_bytes_downloaded", 0) or 0)
        if n:
            self.bytes_total += n
            self._traffic.append((time.monotonic(), n))

    def traffic_stats(self, window: float = 60.0) -> dict:
        """Реальний трафік (те, що рахує постачальник проксі): швидкість і прогноз."""
        now = time.monotonic()
        while self._traffic and now - self._traffic[0][0] > 300:
            self._traffic.popleft()
        span = min(window, now - self._started) or 1.0
        recent = sum(b for t, b in self._traffic if now - t <= window)
        rate = recent / span  # байт/с
        return {
            "rate_kb": rate / 1024,
            "day_gb": rate * 86400 / 1e9,
            "month_gb": rate * 86400 * 30 / 1e9,
            "total_mb": self.bytes_total / 1e6,
            "html_mb": self.bytes_html / 1e6,
        }

    # ----- HTTP -----
    async def _get(self, client: httpx.AsyncClient, url: str, **kwargs) -> httpx.Response:
        """GET із нормальною обробкою мережевих збоїв."""
        for attempt in range(2):
            try:
                r = await client.get(url, **kwargs)
                self._note_bytes(r)
                return r
            except httpx.RemoteProtocolError as e:
                # Сервер закрив HTTP/2-з'єднання (напр. після ~20 тис. запитів): пул відкриє нове
                if attempt == 0:
                    log.info("З'єднання закрито сервером, повторюю запит")
                    continue
                raise NetworkError(f"з'єднання закрито сервером ({type(e).__name__})") from e
            except httpx.TimeoutException as e:
                raise NetworkError(f"таймаут ({type(e).__name__})") from e
            except httpx.TransportError as e:
                raise NetworkError(f"мережа: {type(e).__name__}") from e
        raise NetworkError("не вдалося виконати запит")

    async def _refresh_cookies(self, domain: str, slot: Slot, only_if_older: float | None = None) -> None:
        client = slot.client(domain)
        async with slot.locks[domain]:
            # планове оновлення: якщо поки чекали замок, хтось уже оновив — вдруге не треба
            if only_if_older is not None and client.cookies and \
                    time.monotonic() - slot.cookie_born.get(domain, 0.0) < only_if_older:
                return
            client.cookies.clear()
            r = await self._get(client, f"https://www.{domain}/")
            if r.status_code == 429:
                raise RateLimited("429 при отриманні cookie")
            if r.status_code == 403:
                raise Blocked("403 при отриманні cookie")
            if r.status_code >= 400:
                raise VintedError(f"Головна сторінка: HTTP {r.status_code}")
            slot.cookie_born[domain] = time.monotonic()
            log.info("Cookie оновлено для %s (%s)", domain, slot.name)

    async def _ensure_cookies(self, domain: str, slot: Slot) -> None:
        """Є cookie й вони не застарі. Стара сесія Vinted може тихо віддавати завмерлий каталог."""
        client = slot.client(domain)
        age = time.monotonic() - slot.cookie_born.get(domain, 0.0)
        if not client.cookies:
            await self._refresh_cookies(domain, slot)
        elif SESSION_ROTATE_S > 0 and age > slot.rotate_s:
            await self._refresh_cookies(domain, slot, only_if_older=slot.rotate_s)

    def _announce(self, key: str, text: str) -> None:
        if key not in self._announced:
            self._announced.add(key)
            log.info(text)

    async def fetch_items(self, domain: str, target: str, per_page: str | None = None) -> list[dict]:
        pairs = to_api_params(target)
        if pairs is not None:
            self._announce(f"{domain}{target}", f"Режим: швидкий API ({domain}): {target[:70]}")
            try:
                return await self._run(lambda s: self._fetch_api(domain, pairs, s, per_page or PER_PAGE))
            except (RateLimited, NetworkError, Blocked):
                raise  # мережа лежить або IP заблоковано: читати 3,7 МБ сторінку немає сенсу
            except VintedError as e:
                log.warning("Швидкий API не спрацював (%s), читаю сторінку", e)
        else:
            self._announce(
                f"{domain}{target}",
                f"Режим: сторінка ({domain}): у ссилці є фільтр, якого швидкий API не підтримує",
            )
        return await self._run(lambda s: self._fetch_html(domain, target, s))

    async def _fetch_api(
        self, domain: str, pairs: list[tuple[str, str]], slot: Slot, per_page: str = PER_PAGE
    ) -> list[dict]:
        client = slot.client(domain)
        await self._ensure_cookies(domain, slot)
        url = f"https://api.{domain}/svc-catalogue/items"
        lo = hi = None
        eff = pairs
        if CACHE_BUST and per_page == DEEP_PER_PAGE:
            eff, lo, hi = bust_params(pairs)
        params = eff + [("order", "newest_first"), ("per_page", per_page), ("page", "1")]

        for attempt in range(2):
            headers = {
                "Accept": "application/json, text/plain, */*",
                "Origin": f"https://www.{domain}",
                "Referer": f"https://www.{domain}/",
                "Platform": "web",
            }
            locale = locale_for(domain)
            if locale:
                headers["Locale"] = locale
            try:
                token = client.cookies.get("access_token_web")
                anon = client.cookies.get("anon_id")
            except Exception:  # noqa: BLE001
                token = anon = None
            if token:
                headers["Authorization"] = f"Bearer {token}"
            if anon:
                headers["x-anon-id"] = anon

            r = await self._get(client, url, params=params, headers=headers)
            if r.status_code in (401, 403) and attempt == 0:
                await self._refresh_cookies(domain, slot)
                continue
            if r.status_code == 429:
                raise RateLimited("429 від Vinted")
            if r.status_code == 403:
                raise Blocked("API HTTP 403")
            if r.status_code >= 400:
                raise VintedError(f"API HTTP {r.status_code}")
            try:
                data = r.json()
            except ValueError as e:
                raise VintedError("API повернув не JSON") from e
            if not isinstance(data, dict) or "items" not in data:
                raise VintedError("У відповіді API немає поля 'items' (формат змінився?)")
            if per_page == DEEP_PER_PAGE:
                n = int(getattr(r, "num_bytes_downloaded", 0) or 0)
                if n:
                    self.avg_deep_bytes = 0.95 * self.avg_deep_bytes + 0.05 * n
            items = [normalize_api_item(i, domain) for i in data["items"] if "id" in i]
            if lo is not None or hi is not None:
                items = [i for i in items if not _outside_price(i, lo, hi)]
            return items

        raise VintedError("API: не вдалося після оновлення cookie")

    async def _fetch_html(self, domain: str, target: str, slot: Slot) -> list[dict]:
        async with self._html_sem:
            return await self._fetch_html_locked(domain, target, slot)

    async def _fetch_html_locked(self, domain: str, target: str, slot: Slot) -> list[dict]:
        client = slot.client(domain)
        await self._ensure_cookies(domain, slot)
        url = build_url(domain, target)

        for attempt in range(2):
            r = await self._get(client, url)
            self.bytes_html += int(getattr(r, "num_bytes_downloaded", 0) or 0)
            if r.status_code in (401, 403) and attempt == 0:
                await self._refresh_cookies(domain, slot)
                continue
            if r.status_code == 429:
                raise RateLimited("429 від Vinted")
            if r.status_code == 403:
                raise Blocked("HTTP 403")
            if r.status_code >= 400:
                raise VintedError(f"HTTP {r.status_code}")

            items = parse_catalog_html(r.text, domain)
            if items is None:
                with open(DEBUG_FILE, "w", encoding="utf-8") as f:
                    f.write(r.text)
                raise VintedError(
                    f"На сторінці не знайдено список оголошень. HTML збережено у {DEBUG_FILE}"
                )
            return items

        raise VintedError("Не вдалося отримати дані після оновлення cookie")

    async def close(self) -> None:
        for s in self._slots:
            for c in s.clients.values():
                await c.aclose()
