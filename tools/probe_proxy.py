"""Перевірка проксі з Vinted.

Файл зі списком проксі: по одному на рядок, формат
    http://логін:пароль@хост:порт
Порожні рядки та рядки з # ігноруються.

Запуск:
    python probe_proxy.py proxies.txt [домен] [запитів на проксі] [пауза між запитами, с]
За замовчуванням: vinted.pl, 30 запитів, пауза 1 с.

Кожен проксі перевіряється окремо й одночасно з іншими. Паролі не друкуються."""
import asyncio
import os
import sys
import time
from collections import Counter
from urllib.parse import urlparse

import httpx

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def mask(proxy: str) -> str:
    """Лише хост і порт: без логіна та пароля."""
    u = urlparse(proxy)
    return f"{u.hostname}:{u.port}" if u.hostname else "?"


def load_proxies(path: str) -> list[str]:
    """Читає файл так само, як бот (усі формати). Без бота поруч: лише рядки http://..."""
    try:
        sys.path.insert(0, "/app")
        from client import load_proxies as bot_load
        return bot_load(path)
    except ImportError:
        out = []
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    out.append(line)
        return out


async def test_proxy(proxy: str, domain: str, n: int, pause: float) -> dict:
    res = {"proxy": mask(proxy), "codes": Counter(), "times": [], "error": None, "first_429": None}
    try:
        async with httpx.AsyncClient(
            proxy=proxy, http2=True, follow_redirects=True, timeout=20,
            headers={"User-Agent": UA, "Accept-Language": "pl-PL,pl;q=0.9"},
        ) as c:
            r = await c.get(f"https://www.{domain}/")
            res["home"] = r.status_code
            if r.status_code != 200:
                res["error"] = f"головна сторінка: HTTP {r.status_code}"
                return res

            headers = {
                "Accept": "application/json, text/plain, */*",
                "Origin": f"https://www.{domain}",
                "Referer": f"https://www.{domain}/",
                "Platform": "web",
                "Locale": "pl-PL",
            }
            token, anon = c.cookies.get("access_token_web"), c.cookies.get("anon_id")
            if token:
                headers["Authorization"] = f"Bearer {token}"
            if anon:
                headers["x-anon-id"] = anon

            url = f"https://api.{domain}/svc-catalogue/items"
            params = [("search_text", "nike"), ("order", "newest_first"), ("per_page", "20"), ("page", "1")]
            for i in range(n):
                t0 = time.time()
                try:
                    r = await c.get(url, params=params, headers=headers)
                    res["codes"][r.status_code] += 1
                    res["times"].append(time.time() - t0)
                    if r.status_code == 429 and res["first_429"] is None:
                        res["first_429"] = i + 1
                except httpx.HTTPError as e:
                    res["codes"][type(e).__name__] += 1
                await asyncio.sleep(pause)
    except Exception as e:  # noqa: BLE001
        res["error"] = f"{type(e).__name__}: {str(e)[:80]}"
    return res


async def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        return
    proxies = load_proxies(sys.argv[1])
    domain = sys.argv[2] if len(sys.argv) > 2 else "vinted.pl"
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 30
    pause = float(sys.argv[4]) if len(sys.argv) > 4 else 1.0
    if not proxies:
        print("У файлі немає проксі.")
        return

    print(f"Проксі: {len(proxies)} · домен: {domain} · {n} запитів на кожен із паузою {pause} с")
    print(f"Це займе приблизно {int(n * (pause + 0.3))} с...\n")
    results = await asyncio.gather(*(test_proxy(p, domain, n, pause) for p in proxies))

    good = 0
    working: list[str] = []
    for p, r in zip(proxies, results):
        print(f"=== {r['proxy']}")
        if r["error"]:
            print(f"    ПОМИЛКА: {r['error']}")
            continue
        ok = r["codes"].get(200, 0)
        total = sum(r["codes"].values())
        avg = sum(r["times"]) / len(r["times"]) if r["times"] else 0
        print(f"    коди: {dict(r['codes'])} · успішних {ok}/{total} · середня затримка {avg:.2f} с")
        if r["first_429"]:
            print(f"    перший 429 на запиті №{r['first_429']}")
        if total and ok == total:
            good += 1
            working.append(p)
            print("    ВЕРДИКТ: ПРАЦЮЄ (без 429)")
        elif ok == 0:
            print("    ВЕРДИКТ: НЕ ПІДХОДИТЬ (жодного успішного запиту)")
        else:
            print("    ВЕРДИКТ: НЕСТАБІЛЬНО (є помилки або 429)")
    print(f"\nПідходять: {good} з {len(results)}. Скопіюй весь вивід вище.")

    # Якщо папку /out змонтовано — кладемо туди proxies.ok.txt лише з робочими проксі
    out_dir = os.getenv("OUT_DIR", "/out")
    if os.path.isdir(out_dir):
        path = os.path.join(out_dir, "proxies.ok.txt")
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(working) + ("\n" if working else ""))
            print(f"Робочі проксі ({len(working)}) записано у proxies.ok.txt")
        except OSError as e:
            print(f"Не вдалося записати proxies.ok.txt: {e}")


asyncio.run(main())
