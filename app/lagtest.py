"""Latency test straight from the bot (/lagtest <link>). Admin-only diagnostic, English only.

Compares ways to get the list under identical conditions (the same proxy, at the same time):
  A  the normal fast API (as the bot uses it now)
  B  API with the parameter time=now (what the website does)
  C  API with "do not cache" headers
  D  the website page
  E  a fresh session (new cookies instead of the ones the bot keeps for hours)
  F  directly from the server IP (no proxy), G and H: two other proxies
  I, J  the normal API but with a different request key (bypassing the guest response cache)
  K  as a logged-in account (only if .env has VINTED_TEST_TOKEN)
For every new listing it counts how many seconds each source lagged behind the fastest one.
It also opens the pages of a few new listings and looks for the publication time there, to count
how old a listing already was when we found it."""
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

AGE_ITEMS = 6  # how many listing pages to open to check the age


def _scan(text: str) -> tuple[list[tuple[str, int]], list[str]]:
    t = text.replace('\\"', '"')
    ts = sorted({(k, int(v)) for k, v in TS_RE.findall(t) if 1_600_000_000 < int(v) < 1_900_000_000})
    labels = sorted({m.group(1) for m in LABEL_RE.finditer(t)})
    return ts, labels


def old_api_params(target: str) -> list[tuple[str, str]]:
    """Parameters of the old endpoint /api/v2/catalog/items built from a catalog link (it uses other names: catalog_ids...)."""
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
    # count the listings seen by the normal API (A): other variants may have a slightly different set of filters
    ids = sorted(set(seen[next(iter(seen))]) - baseline)
    lines = [f"🧪 <b>Latency test</b> ({duration:.0f} s). New listings: {len(ids)}"]
    if len(ids) < 4:
        lines.append("Too few new listings to draw conclusions. Run it again with a busier search.")
        return "\n".join(lines)

    late: dict[str, list[float]] = {n: [] for n in seen}
    for i in ids:
        times = {n: seen[n][i] for n in seen if i in seen[n]}
        first = min(times.values())
        for n, t in times.items():
            late[n].append(t - first)

    lines.append("")
    lines.append("Lag behind the fastest source (avg / max, s) and how many it saw:")
    for n in seen:
        v = late[n]
        if v:
            lines.append(f"• {n}: {statistics.mean(v):.1f} / {max(v):.1f} · {len(v)} of {len(ids)}")
        else:
            lines.append(f"• {n}: saw nothing" + (f" (errors: {errors.get(n, 0)})" if errors.get(n) else ""))

    means = {n: statistics.mean(v) for n, v in late.items() if v}
    best = min(means, key=means.get) if means else None
    base = means.get(next(iter(seen)), 0.0)
    lines.append("")
    if best and best != next(iter(seen)) and base - means[best] > 1.5:
        if best.startswith("E"):
            extra = " So a long session returns a stale catalog: sessions should be refreshed more often."
        elif best.startswith("F"):
            extra = " So proxies lag behind a normal IP: a regional/cache difference, switch to direct access."
        elif best[0] in "GH":
            extra = " So different proxies see different data: keep the faster ones, disable the slow ones."
        elif best.startswith("Q"):
            extra = " So a unique price_to bypasses the Vinted cache: switch the bot to it."
        elif best[0] in "MNOP":
            extra = " So the header set changes the snapshot: send requests in that form (and with both variants at once)."
        elif best.startswith("L"):
            extra = " So the old endpoint is refreshed faster: switch to it (and get the publication time)."
        elif best[0] in "IJ":
            extra = " So guest responses are cached and changing the request bypasses the cache: add it to the bot."
        elif best.startswith("K"):
            extra = " So a logged-in user sees listings earlier than a guest: the cause is the guest cache."
        else:
            extra = " Switch to this variant."
        lines.append(f"➡️ \"{best}\" is clearly faster than the normal API (by {base - means[best]:.0f} s on average)."
                     + extra)
    else:
        lines.append("➡️ All variants see new listings at about the same time: the cache/parameters are not the cause.")

    if t_start:  # when "bursts" of new listings appeared in each source (UTC): shows the refresh phase
        lines.append("")
        lines.append("⏱ Bursts of new listings (UTC, time×count):")
        for n, s in seen.items():
            buckets: dict[float, int] = {}
            for t in s.values():
                if t > 1.5:  # the first cycle is the starting list, not new listings
                    b = round(t / 2) * 2
                    buckets[b] = buckets.get(b, 0) + 1
            big = [f"{time.strftime('%H:%M:%S', time.gmtime(t_start + b))}×{c}"
                   for b, c in sorted(buckets.items()) if c >= 3]
            if len(big) > 6:  # a continuous stream: do not list every moment
                shown = ", ".join(big[:3]) + f" … {len(big)} in total (continuous stream)"
            else:
                shown = ", ".join(big) if big else "—"
            lines.append(f"• {n.split()[0]}: " + shown)

    all_ages = [a for v in ages.values() for a in v]
    lines.append("")
    if all_ages:
        lines.append("🕒 Age of new listings at the moment we found them (by the time from the listing page):")
        for k, v in ages.items():
            lines.append(f"• {k}: median {statistics.median(v):.0f} s, max {max(v):.0f} s")
        if labels:
            lines.append("Labels on the pages: " + ", ".join(labels[:6]))
    else:
        lines.append("🕒 No publication time found on the listing pages.")
    return "\n".join(lines)


async def run(client, domain: str, target: str, duration: float = 270.0, poll: float = 2.0) -> str:
    pairs = to_api_params(target)
    if pairs is None:
        return "The link has a filter the fast API does not know (colour/material?). Use a link without it."

    slot = client._slots[0]
    cl = slot.client(domain)
    await client._ensure_cookies(domain, slot)
    # extra "ways out": a fresh session through the same proxy, a direct request from the server IP, two other proxies.
    # If one of them sees new listings earlier, the difference is in the region/IP, not in the way of requesting.
    def mk(proxy):
        kw = {"proxy": proxy} if proxy else {}
        return httpx.AsyncClient(http2=True, headers=HEADERS, follow_redirects=True, timeout=20, **kw)

    own: list = []
    extras: dict = {}
    try:
        fresh = mk(slot.proxy)
        own.append(fresh)
        await fresh.get(f"https://www.{domain}/")
        extras["E fresh session"] = fresh
        if slot.proxy:  # if no proxies are used, "direct" is already variant A
            direct = mk(None)
            own.append(direct)
            await direct.get(f"https://www.{domain}/")
            extras["F direct (server IP)"] = direct
            for n, other in zip("GH", client._slots[1:3]):
                await client._ensure_cookies(domain, other)
                extras[f"{n} another proxy ({other.name})"] = other.client(domain)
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
        over = {k for k, _ in extra_params}  # a manually given parameter replaces the one in base
        params = [p for p in base if p[0] not in over] + list(extra_params)
        hh = headers(c, extra_headers)
        for name in drop:  # headers that a browser request does not send
            hh.pop(name, None)
        r = await c.get(api_url, params=params, headers=hh)
        r.raise_for_status()
        return [int(i["id"]) for i in r.json().get("items", []) if "id" in i]

    async def html() -> list[int]:
        r = await cl.get(build_url(domain, target))
        r.raise_for_status()
        return [int(i["id"]) for i in (parse_catalog_html(r.text, domain) or [])]

    old_ts: dict[int, float] = {}  # id -> photo time from the old API (the site computes "teraz" from it)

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
        "A normal API": lambda: api(),
        "L old API (with photo time)": old_api,
        "B API + time=now": lambda: api([("time", str(int(time.time())))]),
        "C API without cache": lambda: api(extra_headers={"Cache-Control": "no-cache", "Pragma": "no-cache"}),
        "D website page": html,
    }
    for name, c in extras.items():
        variants[name] = (lambda c=c: api(c=c))
    # attempts to bypass the guest response cache: a different request key every time
    variants["I API + random parameter"] = lambda: api([("_", f"{random.randrange(10**9)}")])
    variants["J API + other per_page"] = lambda: api([("per_page", str(random.randint(90, 95)))])
    # a browser request to the API does not send Authorization/x-anon-id/Platform/Locale (cookie only) and gets
    # a "fresher" snapshot: check which header changes the response
    variants["M cookie only (like a browser)"] = lambda: api(
        drop=("Authorization", "x-anon-id", "Platform", "Locale"))
    # the Vinted cache depends on price_to: a different value every time = a cache miss = fresh data, no 2-minute bursts
    variants["Q unique price_to"] = lambda: api([("price_to", str(random.randrange(1_000_000, 900_000_000)))])
    variants["N no Authorization"] = lambda: api(drop=("Authorization",))
    variants["O no x-anon-id"] = lambda: api(drop=("x-anon-id",))
    variants["P no Platform and Locale"] = lambda: api(drop=("Platform", "Locale"))
    token = os.getenv("VINTED_TEST_TOKEN", "").strip()
    if token:  # an account token (temporary): does a logged-in user see listings earlier than a guest
        variants["K logged-in account"] = lambda: api(extra_headers={"Authorization": f"Bearer {token}"})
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
        names = [n for n in variants if n != "D website page" or rnd % 2 == 0]
        await asyncio.gather(*(one(n, first, t0) for n in names))
        first = False
        rnd += 1
        await asyncio.sleep(max(0.0, poll - (time.time() - t_round)))

    # listing age from the pages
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
        ages["photo time from the old API"] = real
    return build_report(seen, baseline, errors, ages, sorted(set(labels)), duration, t_start=t0)
