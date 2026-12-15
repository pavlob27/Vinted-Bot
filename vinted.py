import re
from urllib.parse import urlparse

HOST_RE = re.compile(r"^(?:www\.)?(vinted\.[a-z]{2,3}(?:\.[a-z]{2})?)$", re.I)


class InvalidVintedUrl(ValueError):
    pass


def parse_search_url(url: str) -> tuple[str, str]:
    """Повертає (domain, "path?query") або кидає InvalidVintedUrl."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise InvalidVintedUrl("Це не схоже на посилання.")

    match = HOST_RE.match(parsed.netloc.lower())
    if not match:
        raise InvalidVintedUrl("Це не посилання на Vinted.")

    if "/catalog" not in parsed.path:
        raise InvalidVintedUrl(
            "Відкрий каталог на Vinted, виставити фільтри і скопіюй посилання."
        )

    if not parsed.query:
        raise InvalidVintedUrl("У посиланні немає фільтрів. Додай хоча б один.")

    return match.group(1).lower(), f"{parsed.path}?{parsed.query}"
