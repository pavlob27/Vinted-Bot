"""Shared UI pieces: menu buttons, search cards, formatting."""
import html
import os
from datetime import datetime
from urllib.parse import quote

from aiogram.types import ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from client import to_api_params
from ctx import ctx
from i18n import t, variants

# Main-menu buttons: texts differ per language, so handlers match on the set of all variants
BTN_NEW = variants("btn_new")
BTN_LIST = variants("btn_list")
BTN_TARIFF = variants("btn_tariff")
BTN_SETTINGS = variants("btn_settings")
BTN_HELP = variants("btn_help")
BTN_ADMIN = variants("btn_admin")
MENU_TEXTS = BTN_NEW | BTN_LIST | BTN_TARIFF | BTN_SETTINGS | BTN_HELP | BTN_ADMIN


def esc(value) -> str:
    return html.escape(str(value))


def main_menu_kb(is_admin: bool, lang: str) -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardBuilder()
    for key in ("btn_new", "btn_list", "btn_tariff", "btn_settings", "btn_help"):
        kb.button(text=t(lang, key))
    if is_admin:
        kb.button(text=t(lang, "btn_admin"))
        kb.adjust(2, 2, 2)
    else:
        kb.adjust(2, 2, 1)
    return kb.as_markup(resize_keyboard=True)


def fmt_ago(seconds: float, lang: str) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return t(lang, "ago_s", n=seconds)
    if seconds < 3600:
        return t(lang, "ago_m", n=seconds // 60)
    if seconds < 86400:
        return t(lang, "ago_h", n=seconds // 3600)
    return t(lang, "ago_d", n=seconds // 86400)


def fmt_date(ts: int) -> str:
    return datetime.fromtimestamp(ts, ctx.tz).strftime("%d.%m.%Y")


def person_label(acc) -> str:
    """Name for lists: full name, @username or ID."""
    name = acc["full_name"] or (f"@{acc['username']}" if acc["username"] else "") or str(acc["user_id"])
    return name


def open_url(s) -> str:
    """Link of a search that is safe for a Telegram button (brackets in the query are encoded)."""
    params = s["params"]
    if params.startswith("/"):
        return f"https://www.{s['domain']}" + quote(params, safe="/?&=%,:+")
    return s["url"]


def mode_name(params: str, lang: str) -> str:
    return t(lang, "mode_fast" if to_api_params(params) is not None else "mode_page")


# ---------- search card ----------
def search_card_text(s, lang: str) -> str:
    mode = t(lang, "card_mode_fast" if to_api_params(s["params"]) is not None else "card_mode_page")
    state = "" if s["active"] else "  " + t(lang, "card_paused")
    lines = [f"🔖 <b>{esc(s['name'])}</b>{state}", f"🌐 {esc(s['domain'])} · {mode}"]
    if s["include_words"]:
        lines.append(t(lang, "card_words", v=esc(s["include_words"])))
    if s["exclude_words"]:
        lines.append(t(lang, "card_exclude", v=esc(s["exclude_words"])))
    pmin, pmax = s["price_min"], s["price_max"]
    if pmin is not None or pmax is not None:
        a = f"{pmin:g}" if pmin is not None else "…"
        b = f"{pmax:g}" if pmax is not None else "…"
        lines.append(t(lang, "card_price", a=a, b=b))
    return "\n".join(lines)


def search_card_kb(s, lang: str):
    sid = s["id"]
    kb = InlineKeyboardBuilder()
    if s["active"]:
        kb.button(text=t(lang, "kb_pause"), callback_data=f"sp:{sid}:l")
    else:
        kb.button(text=t(lang, "kb_resume"), callback_data=f"sr:{sid}:l")
    kb.button(text=t(lang, "kb_rename"), callback_data=f"rn:{sid}")
    kb.button(text=t(lang, "kb_filters"), callback_data=f"sf:{sid}")
    kb.button(text=t(lang, "kb_open"), url=open_url(s))
    kb.button(text=t(lang, "kb_delete"), callback_data=f"dl:{sid}")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def filters_menu_kb(sid: int, lang: str):
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "fm_inc"), callback_data=f"fi:{sid}:inc")
    kb.button(text=t(lang, "fm_exc"), callback_data=f"fi:{sid}:exc")
    kb.button(text=t(lang, "fm_pmin"), callback_data=f"fi:{sid}:pmin")
    kb.button(text=t(lang, "fm_pmax"), callback_data=f"fi:{sid}:pmax")
    kb.button(text=t(lang, "fm_reset"), callback_data=f"fx:{sid}")
    kb.button(text=t(lang, "back"), callback_data=f"sb:{sid}")
    kb.adjust(1, 1, 2, 1, 1)
    return kb.as_markup()


async def admin_stats_text(lang: str) -> str:
    """Admin statistics: the same in the panel and in /status."""
    g = ctx.monitor.global_stats()
    tot = await ctx.db.totals()
    sp = ctx.monitor.speed_stats()
    unit = t(lang, "unit_s")

    def sec(v):
        return f"{v:.2f} {unit}" if v is not None else "—"

    lines = [
        t(lang, "st_title"),
        t(lang, "st_up", up=fmt_ago(g["uptime"], lang), interval=g["interval"]),
        t(lang, "st_users", users=tot["users"], pending=tot["pending"], blocked=tot["blocked"]),
        t(lang, "st_searches", n=tot["searches"], unique=tot["unique_searches"]),
        t(lang, "st_sent", sent=g["sent"], queue=g["queue"], dropped=g["dropped"]),
        t(lang, "st_errors", errors=g["errors"], rl=g["rate_limit_hits"]),
        t(lang, "st_db", n=tot["seen"]),
        "",
        t(lang, "st_speed_title"),
        t(lang, "st_rate", v=sp["rate"]),
        t(lang, "st_latency", v=sec(sp["avg_latency"])),
        t(lang, "st_period", fast=sec(sp["min_period"]), avg=sec(sp["avg_period"])),
    ]
    d = ctx.monitor.delay_stats()
    if d["n"]:
        lines.append("")
        lines.append(t(lang, "st_delay_title", n=d["n"]))
        if d["age_avg"] is not None:
            lines.append(t(lang, "st_delay_age", avg=d["age_avg"], max=d["age_max"]))
        lines.append(t(lang, "st_delay_bot", avg=d["bot_avg"], max=d["bot_max"]))
    tr = ctx.monitor.client.traffic_stats()
    budget = float(os.getenv("TRAFFIC_BUDGET_GB", "0") or 0)
    tline = t(lang, "st_traffic", rate=tr["rate_kb"], day=tr["day_gb"], month=tr["month_gb"])
    if budget:
        tline += t(lang, "st_budget", budget=budget) + (
            t(lang, "st_over") if tr["month_gb"] > budget else " ✅")
    lines.append(tline + t(lang, "st_since_start", mb=tr["total_mb"]))
    if tr["total_mb"] > 0:
        lines.append(t(lang, "st_html", mb=tr["html_mb"], pct=100 * tr["html_mb"] / tr["total_mb"]))
    lines.append(t(lang, "st_deep", sec=ctx.monitor.deep_interval()))
    pool = ctx.monitor.client.pool_summary(lang)
    if pool:
        lines.append(pool)
    return "\n".join(lines)
