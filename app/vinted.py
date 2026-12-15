import re
from urllib.parse import urlparse

HOST_RE = re.compile(r"^(?:www\.)?(vinted\.[a-z]{2,3}(?:\.[a-z]{2})?)$", re.I)


class InvalidVintedUrl(ValueError):
    """The link cannot be used. `key` is an i18n key of the explanation shown to the user."""

    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


def parse_search_url(url: str) -> tuple[str, str]:
    """Returns (domain, "path?query") or raises InvalidVintedUrl."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise InvalidVintedUrl("url_not_link")

    match = HOST_RE.match(parsed.netloc.lower())
    if not match:
        raise InvalidVintedUrl("url_not_vinted")

    if "/catalog" not in parsed.path:
        raise InvalidVintedUrl("url_no_catalog")

    if not parsed.query:
        raise InvalidVintedUrl("url_no_filters")

    return match.group(1).lower(), f"{parsed.path}?{parsed.query}"
