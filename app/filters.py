"""Extra user filters (applied on top of the Vinted link)."""
import re


def parse_words(text: str | None) -> list[str]:
    """'Nike, Air; max' -> ['nike', 'air', 'max']"""
    if not text:
        return []
    parts = re.split(r"[,;\n]+", text.lower())
    return [p.strip() for p in parts if p.strip()]


def passes(
    item: dict,
    include: list[str],
    exclude: list[str],
    price_min: float | None,
    price_max: float | None,
) -> bool:
    haystack = f"{item.get('title', '')} {item.get('brand', '')}".lower()

    if include and not any(w in haystack for w in include):
        return False
    if exclude and any(w in haystack for w in exclude):
        return False

    price = item.get("price_value")
    if price is not None:
        if price_min is not None and price < price_min:
            return False
        if price_max is not None and price > price_max:
            return False
    return True
