"""Why does Vinted answer 403 through a proxy?

For the first proxies it shows: which IP address it is (country, provider), what Vinted answers (code, headers,
beginning of the page) and whether the block depends on the way of requesting (HTTP/2 or HTTP/1.1, another browser).
Logins and passwords are not printed.

Run (inside Docker, see docs/DEPLOY.md):
    python probe_403.py proxies.txt [how many proxies = 4] [domain = vinted.pl]"""
import asyncio
import re
import sys

sys.path.insert(0, "/app")

import httpx  # noqa: E402

from client import load_proxies, _mask  # noqa: E402

UA_CHROME = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/124.0.0.0 Safari/537.36")
UA_SAFARI = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1")
KEEP = ("server", "cf-ray", "cf-mitigated", "x-datadome", "x-datadome-cid", "retry-after", "content-type",
        "location")


def snippet(text: str, n: int = 220) -> str:
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:n]


async def one(proxy: str, domain: str) -> None:
    print(f"\n=== {_mask(proxy)}")
    try:
        async with httpx.AsyncClient(proxy=proxy, timeout=15, headers={"User-Agent": UA_CHROME}) as c:
            r = await c.get("https://ipinfo.io/json")
            j = r.json() if r.status_code == 200 else {}
            print(f"  IP address: {j.get('ip')} · country {j.get('country')} · city {j.get('city')} · "
                  f"provider {j.get('org')}" if j else f"  ipinfo: HTTP {r.status_code}")
    except Exception as e:  # noqa: BLE001
        print("  ipinfo: error", type(e).__name__)

    variants = [
        ("HTTP/2, Chrome", True, UA_CHROME),
        ("HTTP/1.1, Chrome", False, UA_CHROME),
        ("HTTP/2, Safari iPhone", True, UA_SAFARI),
    ]
    for name, h2, ua in variants:
        try:
            async with httpx.AsyncClient(proxy=proxy, http2=h2, timeout=15, follow_redirects=True,
                                         headers={"User-Agent": ua, "Accept-Language": "pl-PL,pl;q=0.9",
                                                  "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}) as c:
                r = await c.get(f"https://www.{domain}/")
            hdr = {k: v for k, v in r.headers.items() if k.lower() in KEEP}
            print(f"  {name}: HTTP {r.status_code}, {len(r.content)} bytes")
            if r.status_code != 200:
                print("     headers:", hdr)
                print("     beginning of the response:", snippet(r.text))
        except Exception as e:  # noqa: BLE001
            print(f"  {name}: error {type(e).__name__}")


async def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        return
    proxies = load_proxies(sys.argv[1])
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    domain = sys.argv[3] if len(sys.argv) > 3 else "vinted.pl"
    for p in proxies[:n]:
        await one(p, domain)
    print("\nDirect request from the server for comparison (no proxy):")
    try:
        async with httpx.AsyncClient(http2=True, timeout=15, follow_redirects=True,
                                     headers={"User-Agent": UA_CHROME, "Accept-Language": "pl-PL,pl;q=0.9"}) as c:
            r = await c.get(f"https://www.{domain}/")
        print(f"  HTTP {r.status_code}")
    except Exception as e:  # noqa: BLE001
        print("  error", type(e).__name__)
    print("\nCopy the whole output above.")


asyncio.run(main())
