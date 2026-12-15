"""Тест затримки прямо з бота (/lagtest <ссилка>).

Порівнює способи отримати список за однакових умов (той самий проксі, одночасно):
  A звичайний швидкий API (як зараз у боті)
  B API з параметром time=зараз (так робить сайт)
  C API із заголовками «не кешувати»
  D сторінка сайту
  E свіжа сесія (нові cookie замість тих, що живуть у боті годинами)
  F напряму з IP сервера (без проксі), G і H — два інші проксі
  I, J звичайний API, але з іншим ключем запиту (обхід кешу гостьових відповідей)
  K як залогінений акаунт (лише якщо в .env є VINTED_TEST_TOKEN)
Для кожного нового оголошення рахує, на скільки секунд джерело відстало від найшвидшого.
Ще відкриває сторінки кількох нових оголошень і шукає там час публікації, щоб порахувати,
скільки було оголошенню, коли ми його знайшли."""
import asyncio
import os
import random
import re
import statistics
import time
from urllib.parse import parse_qsl, urlparse

import httpx

from client import HEADERS, build_url, locale_for, parse_catalog_html, to_api_params

TS_RE = re.compile(r'"([A-Za-z_]*(?:ts|time|timestamp|_at|date)[A-Za-z_]*)"\s*:\s*(\d{10})\b')
LABEL_RE = re.compile(r"(teraz|\d+\s*(?:sekund\w*|minut\w*|godzin\w*)\s+temu)", re.I)

AGE_ITEMS = 6  # скільки сторінок оголошень відкриваємо для перевірки віку


def _scan(text: str) -> tuple[list[tuple[str, int]], list[str]]:
    t = text.replace('\\"', '"')
    ts = sorted({(k, int(v)) for k, v in TS_RE.findall(t) if 1_600_000_000 < int(v) < 1_900_000_000})
    labels = sorted({m.group(1) for m in LABEL_RE.finditer(t)})
    return ts, labels


def old_api_params(target: str) -> list[tuple[str, str]]:
    """Параметри для старого ендпоінта /api/v2/catalog/items зі ссилки каталогу (там інші назви: catalog_ids...)."""
    parsed = urlparse(target)
    grouped: dict[str, list[str]] = {}
    for k, v in parse_qsl(parsed.query, keep_blank_values=True):
        if k in ("order", "page", "time", "per_page", "disabled_personalization"):
            continue
        k = k[:-2] if k.endswith("[]") else k
        k = "catalog_ids" if k in ("catalog", "catalog_id") else k
        grouped.setdefault(k, []).append(v)
    m = re.match(r"^/catalog/(\d+)", parsed.path)
    if m and "catalog_ids" not in grouped:
        grouped["catalog_ids"] = [m.group(1)]
    return [(k, ",".join(v)) for k, v in grouped.items()] + [
        ("order", "newest_first"), ("per_page", "96"), ("page", "1")]


def build_report(seen: dict[str, dict[int, float]], baseline: set[int], errors: dict[str, int],
                 ages: dict[str, list[float]], labels: list[str], duration: float,
                 t_start: float | None = None) -> str:
    # рахуємо оголошення, які бачить звичайний API (A): інші способи можуть мати трохи інший набір фільтрів
    ids = sorted(set(seen[next(iter(seen))]) - baseline)
    lines = [f"🧪 <b>Тест затримки</b> ({duration:.0f} с). Нових оголошень: {len(ids)}"]
    if len(ids) < 4:
        lines.append("Замало нових оголошень для висновків. Запусти ще раз із жвавішим пошуком.")
        return "\n".join(lines)

    late: dict[str, list[float]] = {n: [] for n in seen}
    for i in ids:
        times = {n: seen[n][i] for n in seen if i in seen[n]}
        first = min(times.values())
        for n, t in times.items():
            late[n].append(t - first)

    lines.append("")
    lines.append("Відставання від найшвидшого джерела (сер. / макс, с) і скільки бачило:")
    for n in seen:
        v = late[n]
        if v:
            lines.append(f"• {n}: {statistics.mean(v):.1f} / {max(v):.1f} · {len(v)} з {len(ids)}")
        else:
            lines.append(f"• {n}: нічого не побачило" + (f" (помилок: {errors.get(n, 0)})" if errors.get(n) else ""))

    means = {n: statistics.mean(v) for n, v in late.items() if v}
    best = min(means, key=means.get) if means else None
    base = means.get(next(iter(seen)), 0.0)
    lines.append("")
    if best and best != next(iter(seen)) and base - means[best] > 1.5:
        if best.startswith("E"):
            extra = " Значить, довга сесія віддає застарілий каталог: треба частіше оновлювати сесії."
        elif best.startswith("F"):
            extra = " Значить, проксі відстають від звичайного IP: різниця в регіоні/кеші, перейдемо на прямий доступ."
        elif best[0] in "GH":
            extra = " Значить, різні проксі бачать по-різному: залишимо швидші, повільні відключимо."
        elif best.startswith("Q"):
            extra = " Значить, унікальний price_to обходить кеш Vinted: переведемо бота на нього."
        elif best[0] in "MNOP":
            extra = " Значить, набір заголовків змінює знімок: надсилатимемо запити в такому вигляді (і з обома варіантами одразу)."
        elif best.startswith("L"):
            extra = " Значить, старий ендпоінт оновлюється швидше: перейдемо на нього (і матимемо час публікації)."
        elif best[0] in "IJ":
            extra = " Значить, гостьові відповіді кешуються, а зміна запиту кеш обходить: додамо це в бота."
        elif best.startswith("K"):
            extra = " Значить, залогінений користувач бачить раніше за гостя: причина в гостьовому кеші."
        else:
            extra = " Перейдемо на цей спосіб."
        lines.append(f"➡️ «{best}» помітно швидший за звичайний API (на {base - means[best]:.0f} с у середньому)."
                     + extra)
    else:
        lines.append("➡️ Усі способи бачать нові оголошення приблизно одночасно: кеш/параметри не причина.")

    if t_start:  # коли з'являлись «пачки» нових оголошень у кожному джерелі (UTC): видно фазу оновлення
        lines.append("")
        lines.append("⏱ Пачки нових оголошень (UTC, час×скільки):")
        for n, s in seen.items():
            buckets: dict[float, int] = {}
            for t in s.values():
                if t > 1.5:  # перший цикл — це стартовий список, не новинки
                    b = round(t / 2) * 2
                    buckets[b] = buckets.get(b, 0) + 1
            big = [f"{time.strftime('%H:%M:%S', time.gmtime(t_start + b))}×{c}"
                   for b, c in sorted(buckets.items()) if c >= 3]
            if len(big) > 6:  # безперервний потік: не перелічуємо всі моменти
                shown = ", ".join(big[:3]) + f" … усього {len(big)} (безперервний потік)"
            else:
                shown = ", ".join(big) if big else "—"
            lines.append(f"• {n.split()[0]}: " + shown)

    all_ages = [a for v in ages.values() for a in v]
    lines.append("")
    if all_ages:
        lines.append("🕒 Вік нових оголошень на момент, коли ми їх знайшли (за часом зі сторінки оголошення):")
        for k, v in ages.items():
            lines.append(f"• {k}: медіана {statistics.median(v):.0f} с, макс {max(v):.0f} с")
        if labels:
            lines.append("Підписи на сторінках: " + ", ".join(labels[:6]))
    else:
        lines.append("🕒 Час публікації на сторінках оголошень не знайшов.")
    return "\n".join(lines)


async def run(client, domain: str, target: str, duration: float = 270.0, poll: float = 2.0) -> str:
    pairs = to_api_params(target)
    if pairs is None:
        return "У ссилці є фільтр, якого швидкий API не знає (колір/матеріал?). Візьми ссилку без нього."

    slot = client._slots[0]
    cl = slot.client(domain)
    await client._ensure_cookies(domain, slot)
    # додаткові «виходи»: свіжа сесія тим самим проксі, прямий запит з IP сервера, ще два інші проксі.
    # Якщо хтось із них бачить новинки раніше, значить різниця в регіоні/IP, а не в способі запиту.
    def mk(proxy):
        kw = {"proxy": proxy} if proxy else {}
        return httpx.AsyncClient(http2=True, headers=HEADERS, follow_redirects=True, timeout=20, **kw)

    own: list = []
    extras: dict = {}
    try:
        fresh = mk(slot.proxy)
        own.append(fresh)
        await fresh.get(f"https://www.{domain}/")
        extras["E свіжа сесія"] = fresh
        if slot.proxy:  # якщо проксі не використовуються, «пряме» і так вже варіант A
            direct = mk(None)
            own.append(direct)
            await direct.get(f"https://www.{domain}/")
            extras["F напряму (IP сервера)"] = direct
            for n, other in zip("GH", client._slots[1:3]):
                await client._ensure_cookies(domain, other)
                extras[f"{n} інший проксі ({other.name})"] = other.client(domain)
        return await _run_variants(client, slot, cl, extras, domain, target, pairs, duration, poll)
    finally:
        for c in own:
            await c.aclose()


async def _run_variants(client, slot, cl, extras, domain, target, pairs, duration, poll) -> str:
    api_url = f"https://api.{domain}/svc-catalogue/items"
    base = pairs + [("order", "newest_first"), ("per_page", "96"), ("page", "1")]

    def headers(c, extra: dict | None = None) -> dict:
        h = {
            "Accept": "application/json, text/plain, */*",
            "Origin": f"https://www.{domain}", "Referer": f"https://www.{domain}/", "Platform": "web",
        }
        loc = locale_for(domain)
        if loc:
            h["Locale"] = loc
        if c.cookies.get("access_token_web"):
            h["Authorization"] = f"Bearer {c.cookies.get('access_token_web')}"
        if c.cookies.get("anon_id"):
            h["x-anon-id"] = c.cookies.get("anon_id")
        if extra:
            h.update(extra)
        return h

    async def api(extra_params=(), extra_headers=None, c=None, drop=()) -> list[int]:
        c = c or cl
        over = {k for k, _ in extra_params}  # параметр, заданий вручну, заміняє той, що в base
        params = [p for p in base if p[0] not in over] + list(extra_params)
        hh = headers(c, extra_headers)
        for name in drop:  # заголовки, яких браузерний запит не надсилає
            hh.pop(name, None)
        r = await c.get(api_url, params=params, headers=hh)
        r.raise_for_status()
        return [int(i["id"]) for i in r.json().get("items", []) if "id" in i]

    async def html() -> list[int]:
        r = await cl.get(build_url(domain, target))
        r.raise_for_status()
        return [int(i["id"]) for i in (parse_catalog_html(r.text, domain) or [])]

    old_ts: dict[int, float] = {}  # id -> час фото зі старого API (з нього сайт рахує «teraz»)

    async def old_api() -> list[int]:
        r = await cl.get(f"https://www.{domain}/api/v2/catalog/items", params=old_api_params(target),
                         headers=headers(cl))
        r.raise_for_status()
        ids = []
        for it in r.json().get("items", []):
            if "id" not in it:
                continue
            ids.append(int(it["id"]))
            ph = it.get("photo") or {}
            for src in (ph.get("high_resolution"), ph):
                ts = src.get("timestamp") if isinstance(src, dict) else None
                if isinstance(ts, (int, float)) and ts > 1_000_000_000:
                    old_ts.setdefault(int(it["id"]), float(ts))
                    break
        return ids

    variants = {
        "A звичайний API": lambda: api(),
        "L старий API (з часом фото)": old_api,
        "B API + time=зараз": lambda: api([("time", str(int(time.time())))]),
        "C API без кешу": lambda: api(extra_headers={"Cache-Control": "no-cache", "Pragma": "no-cache"}),
        "D сторінка сайту": html,
    }
    for name, c in extras.items():
        variants[name] = (lambda c=c: api(c=c))
    # спроби обійти кеш гостьових відповідей: кожного разу інший ключ запиту
    variants["I API + випадковий параметр"] = lambda: api([("_", f"{random.randrange(10**9)}")])
    variants["J API + інший per_page"] = lambda: api([("per_page", str(random.randint(90, 95)))])
    # браузерний запит до API не надсилає Authorization/x-anon-id/Platform/Locale (лише cookie) і отримує
    # «свіжіший» знімок: перевіряємо, який саме заголовок змінює відповідь
    variants["M лише cookie (як браузер)"] = lambda: api(
        drop=("Authorization", "x-anon-id", "Platform", "Locale"))
    # кеш Vinted залежить від price_to: щоразу інше значення = промах повз кеш = свіжі дані без пачок раз на 2 хв
    variants["Q унікальний price_to"] = lambda: api([("price_to", str(random.randrange(1_000_000, 900_000_000)))])
    variants["N без Authorization"] = lambda: api(drop=("Authorization",))
    variants["O без x-anon-id"] = lambda: api(drop=("x-anon-id",))
    variants["P без Platform і Locale"] = lambda: api(drop=("Platform", "Locale"))
    token = os.getenv("VINTED_TEST_TOKEN", "").strip()
    if token:  # токен акаунта (тимчасовий): чи бачить залогінений користувач раніше за гостя
        variants["K залогінений акаунт"] = lambda: api(extra_headers={"Authorization": f"Bearer {token}"})
    seen: dict[str, dict[int, float]] = {n: {} for n in variants}
    errors: dict[str, int] = {n: 0 for n in variants}
    baseline: set[int] = set()
    first_abs: dict[int, float] = {}

    async def one(name: str, first: bool, t0: float) -> None:
        try:
            ids = await variants[name]()
        except Exception:  # noqa: BLE001
            errors[name] += 1
            return
        now = time.time()
        for i in ids:
            seen[name].setdefault(i, now - t0)
            first_abs.setdefault(i, now)
            if first:
                baseline.add(i)

    t0 = time.time()
    first = True
    rnd = 0
    while time.time() - t0 < duration:
        t_round = time.time()
        names = [n for n in variants if n != "D сторінка сайту" or rnd % 2 == 0]
        await asyncio.gather(*(one(n, first, t0) for n in names))
        first = False
        rnd += 1
        await asyncio.sleep(max(0.0, poll - (time.time() - t_round)))

    # вік оголошень за сторінками
    ages: dict[str, list[float]] = {}
    labels: list[str] = []
    new_ids = [i for i in sorted(first_abs, key=first_abs.get) if i not in baseline][:AGE_ITEMS]
    for i in new_ids:
        try:
            r = await cl.get(f"https://www.{domain}/items/{i}", headers={"Accept": "text/html"})
        except httpx.HTTPError:
            continue
        ts, lbl = _scan(r.text)
        labels += lbl
        for k, v in ts:
            ages.setdefault(k, []).append(first_abs[i] - v)
    ages = {k: v for k, v in ages.items() if len(v) >= max(2, len(new_ids) // 2) and statistics.median(v) > -30}
    real = [first_abs[i] - old_ts[i] for i in first_abs if i not in baseline and i in old_ts]
    if len(real) >= 3:
        ages["час фото зі старого API"] = real
    return build_report(seen, baseline, errors, ages, sorted(set(labels)), duration, t_start=t0)
