"""Спільні елементи інтерфейсу: кнопки меню, картки пошуків, форматування."""
import html
import os
from datetime import datetime
from urllib.parse import quote

from aiogram.types import ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from client import to_api_params
from ctx import ctx

BTN_NEW = "➕ Новий пошук"
BTN_LIST = "📋 Мої пошуки"
BTN_TARIFF = "💳 Тариф"
BTN_SETTINGS = "⚙️ Налаштування"
BTN_HELP = "❓ Допомога"
BTN_ADMIN = "🛠 Адмін-панель"
MENU_TEXTS = {BTN_NEW, BTN_LIST, BTN_TARIFF, BTN_SETTINGS, BTN_HELP, BTN_ADMIN}


def esc(value) -> str:
    return html.escape(str(value))


def main_menu_kb(is_admin: bool) -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardBuilder()
    for text in (BTN_NEW, BTN_LIST, BTN_TARIFF, BTN_SETTINGS, BTN_HELP):
        kb.button(text=text)
    if is_admin:
        kb.button(text=BTN_ADMIN)
        kb.adjust(2, 2, 2)
    else:
        kb.adjust(2, 2, 1)
    return kb.as_markup(resize_keyboard=True)


def fmt_ago(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} с"
    if seconds < 3600:
        return f"{seconds // 60} хв"
    if seconds < 86400:
        return f"{seconds // 3600} год"
    return f"{seconds // 86400} дн"


def fmt_date(ts: int) -> str:
    return datetime.fromtimestamp(ts, ctx.tz).strftime("%d.%m.%Y")


def person_label(acc) -> str:
    """Ім'я для списків: ім'я, @username або ID."""
    name = acc["full_name"] or (f"@{acc['username']}" if acc["username"] else "") or str(acc["user_id"])
    return name


def open_url(s) -> str:
    """Безпечна для кнопки Telegram версія ссилки пошуку (дужки в запиті кодуються)."""
    params = s["params"]
    if params.startswith("/"):
        return f"https://www.{s['domain']}" + quote(params, safe="/?&=%,:+")
    return s["url"]


# ---------- картка пошуку ----------
def search_card_text(s) -> str:
    mode = "⚡ швидкий" if to_api_params(s["params"]) is not None else "🐢 через сторінку"
    state = "" if s["active"] else "  ⏸ <i>на паузі</i>"
    lines = [f"🔖 <b>{esc(s['name'])}</b>{state}", f"🌐 {esc(s['domain'])} · {mode}"]
    if s["include_words"]:
        lines.append(f"➕ Слова: {esc(s['include_words'])}")
    if s["exclude_words"]:
        lines.append(f"➖ Виключити: {esc(s['exclude_words'])}")
    pmin, pmax = s["price_min"], s["price_max"]
    if pmin is not None or pmax is not None:
        a = f"{pmin:g}" if pmin is not None else "…"
        b = f"{pmax:g}" if pmax is not None else "…"
        lines.append(f"💰 Ціна: {a} – {b}")
    return "\n".join(lines)


def search_card_kb(s):
    sid = s["id"]
    kb = InlineKeyboardBuilder()
    if s["active"]:
        kb.button(text="⏸ Пауза", callback_data=f"sp:{sid}:l")
    else:
        kb.button(text="▶️ Увімкнути", callback_data=f"sr:{sid}:l")
    kb.button(text="✏️ Назва", callback_data=f"rn:{sid}")
    kb.button(text="🔎 Фільтри", callback_data=f"sf:{sid}")
    kb.button(text="🔗 Відкрити пошук", url=open_url(s))
    kb.button(text="🗑 Видалити", callback_data=f"dl:{sid}")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def filters_menu_kb(sid: int):
    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Слова, що мають бути", callback_data=f"fi:{sid}:inc")
    kb.button(text="➖ Слова-виключення", callback_data=f"fi:{sid}:exc")
    kb.button(text="💰 Ціна від", callback_data=f"fi:{sid}:pmin")
    kb.button(text="💰 Ціна до", callback_data=f"fi:{sid}:pmax")
    kb.button(text="🧹 Скинути додаткові фільтри", callback_data=f"fx:{sid}")
    kb.button(text="⬅️ Назад", callback_data=f"sb:{sid}")
    kb.adjust(1, 1, 2, 1, 1)
    return kb.as_markup()


async def admin_stats_text() -> str:
    """Статистика для адміна: та сама в панелі й у /status."""
    g = ctx.monitor.global_stats()
    t = await ctx.db.totals()
    sp = ctx.monitor.speed_stats()

    def sec(v):
        return f"{v:.2f} с" if v is not None else "—"

    lines = [
        "📊 <b>Статистика</b>",
        f"Працює: {fmt_ago(g['uptime'])} · крок перевірки: {g['interval']:g} с",
        f"Користувачів: {t['users']} · заявок: {t['pending']} · заблоковано: {t['blocked']}",
        f"Активних пошуків: {t['searches']} (унікальних: {t['unique_searches']})",
        f"Надіслано: {g['sent']} · у черзі: {g['queue']} · пропущено: {g['dropped']}",
        f"Помилок: {g['errors']} · 429: {g['rate_limit_hits']}",
        f"Записів у базі: {t['seen']}",
        "",
        "⚡ <b>Реальна швидкість</b> (за 30 с)",
        f"Перевірок на секунду: {sp['rate']:.1f}",
        f"Час однієї перевірки: {sec(sp['avg_latency'])}",
        f"Інтервал найшвидшого пошуку: {sec(sp['min_period'])} · середній: {sec(sp['avg_period'])}",
    ]
    d = ctx.monitor.delay_stats()
    if d["n"]:
        lines.append("")
        lines.append(f"🕒 <b>Затримка сповіщень</b> (останні {d['n']})")
        if d["age_avg"] is not None:
            lines.append(
                f"На Vinted уже було при знаходженні: у середньому {d['age_avg']:.0f} с, максимум {d['age_max']:.0f} с"
            )
        lines.append(f"У боті (черга + Telegram): у середньому {d['bot_avg']:.1f} с, максимум {d['bot_max']:.1f} с")
    tr = ctx.monitor.client.traffic_stats()
    budget = float(os.getenv("TRAFFIC_BUDGET_GB", "0") or 0)
    tline = (
        f"📦 Трафік: {tr['rate_kb']:.0f} КБ/с · за добу ≈ {tr['day_gb']:.1f} ГБ · "
        f"за 30 днів ≈ {tr['month_gb']:.0f} ГБ"
    )
    if budget:
        tline += f" (ліміт {budget:g} ГБ)" + (" ⚠️ БІЛЬШЕ ЛІМІТУ" if tr["month_gb"] > budget else " ✅")
    lines.append(tline + f" · від старту: {tr['total_mb']:.0f} МБ")
    if tr["total_mb"] > 0:
        lines.append(f"З них режим «сторінка»: {tr['html_mb']:.0f} МБ ({100 * tr['html_mb'] / tr['total_mb']:.0f}%)")
    lines.append(f"🔎 Глибока перевірка кожного пошуку: раз на {ctx.monitor.deep_interval():.1f} с (підібрано під ліміт трафіку)")
    pool = ctx.monitor.client.pool_summary()
    if pool:
        lines.append(pool)
    return "\n".join(lines)
