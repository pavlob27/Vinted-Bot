"""Адмін-панель: заявки, користувачі, тарифи, реєстрація, розсилка, статистика."""
import asyncio
import logging
import time

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import lagtest
from client import to_api_params
from ctx import ctx
from ui import BTN_ADMIN, MENU_TEXTS, admin_stats_text, esc, fmt_ago, fmt_date, main_menu_kb, person_label
from user_handlers import safe_edit
from vinted import InvalidVintedUrl, parse_search_url

log = logging.getLogger(__name__)

PAGE = 8
DURATIONS = (30, 90, 365, 0)  # днів; 0 = безстроково
STATUS_ICON = {"active": "✅", "pending": "⏳", "blocked": "🚫"}
STATUS_NAME = {"active": "активний", "pending": "очікує схвалення", "blocked": "заблокований"}
REG_MODES = {
    "approval": "📥 За заявками (ти приймаєш вручну)",
    "open": "🔓 Відкрита (доступ одразу, тариф «Безкоштовний»)",
    "closed": "🔒 Закрита (нових не пускаємо)",
}


class IsAdmin(BaseFilter):
    async def __call__(self, event) -> bool:
        return bool(event.from_user) and event.from_user.id in ctx.admin_ids


router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


class AdminStates(StatesGroup):
    tariff_value = State()
    broadcast_text = State()
    broadcast_confirm = State()
    user_msg = State()


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def markup(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


async def _guard_text_input(message: Message, state: FSMContext) -> bool:
    """True, якщо повідомлення не є введенням (меню/команда): стан скасовано."""
    text = (message.text or "").strip()
    if text in MENU_TEXTS:
        await state.clear()
        await message.answer("Скасовано. Натисни кнопку ще раз.")
        return True
    if text.startswith("/"):
        if text.split()[0] == "/cancel":
            await state.clear()
            await message.answer("Скасовано.")
        else:
            await message.answer("Спершу заверши введення або натисни /cancel.")
        return True
    return False


# ---------- меню ----------
async def menu_content() -> tuple[str, InlineKeyboardMarkup]:
    pending = await ctx.db.count_accounts("pending")
    return "🛠 <b>Адмін-панель</b>", markup(
        [btn(f"📥 Заявки ({pending})", "a:req"), btn("👥 Користувачі", "a:usr:0")],
        [btn("💳 Тарифи", "a:tl"), btn("🔐 Реєстрація", "a:reg")],
        [btn("📣 Розсилка", "a:bc"), btn("📊 Статистика", "a:stat")],
        [btn("📡 Стан користувачів", "a:live:0"), btn("💾 Резервна копія", "a:bk")],
    )


@router.message(Command("admin"))
@router.message(F.text == BTN_ADMIN)
async def cmd_admin(message: Message, state: FSMContext) -> None:
    await state.clear()
    text, kb = await menu_content()
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "a:menu")
async def cb_menu(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    text, kb = await menu_content()
    await safe_edit(call.message, text, kb)
    await call.answer()


# ---------- заявки ----------
@router.callback_query(F.data == "a:req")
async def cb_requests(call: CallbackQuery) -> None:
    accs = await ctx.db.list_accounts("pending", 0, 10)
    back = [btn("🏠 Меню", "a:menu")]
    if not accs:
        await safe_edit(call.message, "📥 Нових заявок немає.", markup(back))
        await call.answer()
        return
    lines = ["📥 <b>Заявки на доступ</b>"]
    rows = []
    for a in accs:
        lines.append(f"• {esc(person_label(a))} · <code>{a['user_id']}</code>")
        rows.append([
            btn(f"✅ {person_label(a)[:14]}", f"a:ap:{a['user_id']}"),
            btn("❌", f"a:rj:{a['user_id']}"),
            btn("👤", f"a:u:{a['user_id']}"),
        ])
    rows.append(back)
    await safe_edit(call.message, "\n".join(lines), markup(*rows))
    await call.answer()


@router.callback_query(F.data.regexp(r"^a:ap:\d+$"))
async def cb_approve(call: CallbackQuery) -> None:
    uid = int(call.data.split(":")[2])
    if await ctx.db.get_account(uid) is None:
        await call.answer("Користувача не знайдено", show_alert=True)
        return
    await ctx.db.set_status(uid, "active")
    acc = await ctx.db.get_account(uid)
    await ctx.tell(
        uid,
        "✅ <b>Доступ відкрито!</b>\n"
        f"Тариф: {esc(acc['t_title'])} · до {acc['t_max']} пошуків, перевірка кожні {acc['t_interval']:g} с.\n\n"
        "Натисни «➕ Новий пошук», щоб почати.",
        main_menu_kb(False),
    )
    await safe_edit(call.message, f"✅ {esc(person_label(acc))} прийнято.",
                    markup([btn("👤 Картка", f"a:u:{uid}"), btn("📥 Заявки", "a:req")]))
    await call.answer("Прийнято")


@router.callback_query(F.data.regexp(r"^a:rj:\d+$"))
async def cb_reject(call: CallbackQuery) -> None:
    uid = int(call.data.split(":")[2])
    acc = await ctx.db.get_account(uid)
    if acc is None:
        await call.answer("Користувача не знайдено", show_alert=True)
        return
    await ctx.db.set_status(uid, "blocked")
    await ctx.tell(uid, "На жаль, заявку відхилено.")
    await safe_edit(call.message, f"❌ {esc(person_label(acc))} відхилено.",
                    markup([btn("👤 Картка", f"a:u:{uid}"), btn("📥 Заявки", "a:req")]))
    await call.answer("Відхилено")


# ---------- користувачі ----------
@router.callback_query(F.data.regexp(r"^a:usr:\d+$"))
async def cb_users(call: CallbackQuery) -> None:
    total = await ctx.db.count_accounts(None)
    pages = max(1, -(-total // PAGE))
    page = min(max(int(call.data.split(":")[2]), 0), pages - 1)
    accs = await ctx.db.list_accounts(None, page * PAGE, PAGE)

    rows = [
        [btn(f"{STATUS_ICON.get(a['status'], '•')} {person_label(a)[:22]} · {a['t_title']}", f"a:u:{a['user_id']}")]
        for a in accs
    ]
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"a:usr:{page - 1}"))
    nav.append(btn(f"{page + 1}/{pages}", f"a:usr:{page}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"a:usr:{page + 1}"))
    rows += [nav, [btn("🏠 Меню", "a:menu")]]
    await safe_edit(call.message, f"👥 <b>Користувачі</b> ({total})", markup(*rows))
    await call.answer()


async def user_card(uid: int):
    acc = await ctx.db.get_account(uid)
    if acc is None:
        return None
    active = await ctx.db.count_active(uid)
    total = await ctx.db.count_all(uid)
    until = acc["tariff_until"]
    if acc["tariff"] != acc["t_name"]:
        tariff = f"{esc(acc['t_title'])} (термін попереднього тарифу вийшов)"
    elif until:
        tariff = f"{esc(acc['t_title'])} до {fmt_date(until)}"
    else:
        tariff = f"{esc(acc['t_title'])}, безстроково"
    tag = f" (@{esc(acc['username'])})" if acc["username"] else ""
    text = (
        f"👤 <b>{esc(person_label(acc))}</b>{tag}\n"
        f"ID: <code>{uid}</code>\n"
        f"Статус: {STATUS_ICON.get(acc['status'], '')} {STATUS_NAME.get(acc['status'], acc['status'])}\n"
        f"Тариф: {tariff}\n"
        f"Пошуків: активних {active} з {acc['t_max']} (усього {total})\n"
        f"Реєстрація: {fmt_date(acc['created_at'])}"
    )
    rows = []
    if uid not in ctx.admin_ids:
        if acc["status"] == "active":
            rows.append([btn("🚫 Заблокувати", f"a:ban:{uid}")])
        else:
            rows.append([btn("✅ Активувати", f"a:act:{uid}")])
        rows.append([btn("💳 Змінити тариф", f"a:tar:{uid}")])
        rows.append([btn("➕ 30 днів", f"a:ext:{uid}:30"), btn("➕ 90 днів", f"a:ext:{uid}:90")])
    rows.append([btn("✉️ Написати", f"a:msg:{uid}")])
    rows.append([btn("⬅️ До списку", "a:usr:0")])
    return text, markup(*rows)


async def show_user_card(call: CallbackQuery, uid: int) -> None:
    card = await user_card(uid)
    if card is None:
        await call.answer("Користувача не знайдено", show_alert=True)
        return
    await safe_edit(call.message, card[0], card[1])


@router.callback_query(F.data.regexp(r"^a:u:\d+$"))
async def cb_user(call: CallbackQuery) -> None:
    await show_user_card(call, int(call.data.split(":")[2]))
    await call.answer()


@router.callback_query(F.data.regexp(r"^a:(ban|act):\d+$"))
async def cb_status(call: CallbackQuery) -> None:
    _, action, uid = call.data.split(":")
    uid = int(uid)
    if uid in ctx.admin_ids:
        await call.answer("Адміна змінювати не можна", show_alert=True)
        return
    if await ctx.db.get_account(uid) is None:
        await call.answer("Користувача не знайдено", show_alert=True)
        return
    if action == "ban":
        await ctx.db.set_status(uid, "blocked")
        await ctx.tell(uid, "🚫 Доступ закрито.")
        await call.answer("Заблоковано")
    else:
        await ctx.db.set_status(uid, "active")
        await ctx.tell(uid, "✅ Доступ відкрито.", main_menu_kb(False))
        await call.answer("Активовано")
    await show_user_card(call, uid)


# ---------- видача тарифу ----------
@router.callback_query(F.data.regexp(r"^a:tar:\d+$"))
async def cb_choose_tariff(call: CallbackQuery) -> None:
    uid = int(call.data.split(":")[2])
    rows = [
        [btn(f"{t['title']} · {t['max_searches']} пошуків · {t['interval_sec']:g} с", f"a:st:{uid}:{t['name']}")]
        for t in await ctx.db.list_tariffs()
    ]
    rows.append([btn("⬅️ Назад", f"a:u:{uid}")])
    await safe_edit(call.message, "💳 Обери тариф:", markup(*rows))
    await call.answer()


async def apply_tariff(uid: int, name: str, days: int) -> None:
    now = int(time.time())
    until = None if (days == 0 or name == "free") else now + days * 86400
    await ctx.db.set_tariff(uid, name, until)
    paused = await ctx.db.enforce_limit(uid)
    t = await ctx.db.get_tariff(name)
    text = f"💳 Твій тариф змінено: <b>{esc(t['title'])}</b>"
    text += f" до {fmt_date(until)}" if until else ""
    text += f"\nДо {t['max_searches']} пошуків, перевірка кожні {t['interval_sec']:g} с."
    if paused:
        text += f"\nПризупинено пошуків (понад ліміт): {paused}."
    await ctx.tell(uid, text)


@router.callback_query(F.data.regexp(r"^a:st:\d+:\w+$"))
async def cb_tariff_chosen(call: CallbackQuery) -> None:
    _, _, uid, name = call.data.split(":")
    uid = int(uid)
    if name == "admin" or await ctx.db.get_tariff(name) is None:
        await call.answer("Такого тарифу немає", show_alert=True)
        return
    if name == "free":
        await apply_tariff(uid, "free", 0)
        await call.answer("Тариф змінено")
        await show_user_card(call, uid)
        return
    rows = [[btn(f"{d} днів" if d else "♾ Безстроково", f"a:du:{uid}:{name}:{d}")] for d in DURATIONS]
    rows.append([btn("⬅️ Назад", f"a:tar:{uid}")])
    await safe_edit(call.message, "⏱ На який термін?", markup(*rows))
    await call.answer()


@router.callback_query(F.data.regexp(r"^a:du:\d+:\w+:\d+$"))
async def cb_tariff_duration(call: CallbackQuery) -> None:
    _, _, uid, name, days = call.data.split(":")
    uid, days = int(uid), int(days)
    if name == "admin" or days not in DURATIONS or await ctx.db.get_tariff(name) is None:
        await call.answer("Невірні дані", show_alert=True)
        return
    await apply_tariff(uid, name, days)
    await call.answer("Тариф змінено")
    await show_user_card(call, uid)


@router.callback_query(F.data.regexp(r"^a:ext:\d+:\d+$"))
async def cb_extend(call: CallbackQuery) -> None:
    _, _, uid, days = call.data.split(":")
    uid, days = int(uid), int(days)
    acc = await ctx.db.get_account(uid)
    if acc is None:
        await call.answer("Користувача не знайдено", show_alert=True)
        return
    name = acc["t_name"]
    if name in ("free", "admin"):
        await call.answer("Спочатку вибери платний тариф.", show_alert=True)
        return
    if acc["tariff_until"] is None:
        await call.answer("Тариф уже безстроковий.", show_alert=True)
        return
    new_until = max(int(time.time()), acc["tariff_until"]) + days * 86400
    await ctx.db.set_tariff(uid, name, new_until)
    await ctx.tell(uid, f"✅ Тариф «{esc(acc['t_title'])}» продовжено до {fmt_date(new_until)}.")
    await call.answer(f"Продовжено до {fmt_date(new_until)}")
    await show_user_card(call, uid)


# ---------- повідомлення користувачу ----------
@router.callback_query(F.data.regexp(r"^a:msg:\d+$"))
async def cb_msg_prompt(call: CallbackQuery, state: FSMContext) -> None:
    uid = int(call.data.split(":")[2])
    acc = await ctx.db.get_account(uid)
    if acc is None:
        await call.answer("Користувача не знайдено", show_alert=True)
        return
    await state.set_state(AdminStates.user_msg)
    await state.update_data(uid=uid)
    await call.message.answer(f"✉️ Напиши повідомлення для {esc(person_label(acc))}.\n/cancel: скасувати")
    await call.answer()


@router.message(AdminStates.user_msg, F.text)
async def send_user_msg(message: Message, state: FSMContext) -> None:
    if await _guard_text_input(message, state):
        return
    uid = (await state.get_data())["uid"]
    await state.clear()
    ok = await ctx.tell(uid, f"✉️ <b>Повідомлення від адміністратора</b>\n\n{esc(message.text)}")
    await message.answer("✅ Надіслано." if ok else "❌ Не вдалося надіслати (користувач міг заблокувати бота).")


# ---------- тарифи ----------
async def tariff_card(name: str):
    t = await ctx.db.get_tariff(name)
    if t is None:
        return None
    text = (
        f"💳 <b>{esc(t['title'])}</b> (<code>{esc(name)}</code>)\n"
        f"Ліміт активних пошуків: {t['max_searches']}\n"
        f"Інтервал перевірки: {t['interval_sec']:g} с"
    )
    return text, markup(
        [btn("🔢 Ліміт пошуків", f"a:tv:{name}:max"), btn("⏱ Інтервал", f"a:tv:{name}:int")],
        [btn("✏️ Назва", f"a:tv:{name}:title")],
        [btn("⬅️ Тарифи", "a:tl")],
    )


@router.callback_query(F.data == "a:tl")
async def cb_tariffs(call: CallbackQuery) -> None:
    rows = [
        [btn(f"{t['title']} · {t['max_searches']} пошуків · {t['interval_sec']:g} с", f"a:te:{t['name']}")]
        for t in await ctx.db.list_tariffs(include_admin=True)
    ]
    rows.append([btn("🏠 Меню", "a:menu")])
    await safe_edit(call.message, "💳 <b>Тарифи</b>\nНатисни, щоб змінити ліміт або швидкість.", markup(*rows))
    await call.answer()


@router.callback_query(F.data.regexp(r"^a:te:\w+$"))
async def cb_tariff_card(call: CallbackQuery) -> None:
    card = await tariff_card(call.data.split(":")[2])
    if card is None:
        await call.answer("Тариф не знайдено", show_alert=True)
        return
    await safe_edit(call.message, card[0], card[1])
    await call.answer()


TARIFF_FIELDS = {
    "max": ("max_searches", "🔢 Надішли новий ліміт активних пошуків (ціле число від 1 до 1000)."),
    "int": ("interval_sec", "⏱ Надішли інтервал перевірки в секундах (від 0.1 до 3600). Менше значення = швидше, але більше навантаження."),
    "title": ("title", "✏️ Надішли нову назву тарифу (до 30 символів)."),
}


@router.callback_query(F.data.regexp(r"^a:tv:\w+:\w+$"))
async def cb_tariff_value_prompt(call: CallbackQuery, state: FSMContext) -> None:
    _, _, name, field = call.data.split(":")
    if field not in TARIFF_FIELDS or await ctx.db.get_tariff(name) is None:
        await call.answer("Невірні дані", show_alert=True)
        return
    await state.set_state(AdminStates.tariff_value)
    await state.update_data(name=name, field=field)
    await call.message.answer(f"{TARIFF_FIELDS[field][1]}\n/cancel: скасувати")
    await call.answer()


@router.message(AdminStates.tariff_value, F.text)
async def tariff_value(message: Message, state: FSMContext) -> None:
    if await _guard_text_input(message, state):
        return
    data = await state.get_data()
    name, field = data["name"], data["field"]
    column = TARIFF_FIELDS[field][0]
    text = message.text.strip()

    try:
        if field == "max":
            value = int(text)
            if not 1 <= value <= 1000:
                raise ValueError
        elif field == "int":
            value = float(text.replace(",", "."))
            if not 0.1 <= value <= 3600:
                raise ValueError
        else:
            value = text
            if not 1 <= len(value) <= 30:
                raise ValueError
    except ValueError:
        await message.answer("❌ Невірне значення, спробуй ще раз або /cancel.")
        return

    await ctx.db.update_tariff(name, column, value)
    await state.clear()
    note = ""
    if field == "max":
        paused = await ctx.db.enforce_limit_for_tariff(name)
        if paused:
            note = f"\nПризупинено пошуків понад новий ліміт: {paused}."
    await message.answer(f"✅ Збережено.{note}")
    card = await tariff_card(name)
    await message.answer(card[0], reply_markup=card[1])


# ---------- реєстрація ----------
async def reg_content() -> tuple[str, InlineKeyboardMarkup]:
    mode = await ctx.db.get_setting("registration", "approval")
    rows = [[btn(("✅ " if m == mode else "") + title, f"a:rm:{m}")] for m, title in REG_MODES.items()]
    rows.append([btn("🏠 Меню", "a:menu")])
    return "🔐 <b>Реєстрація нових користувачів</b>\nПоточний режим позначено галочкою.", markup(*rows)


@router.callback_query(F.data == "a:reg")
async def cb_reg(call: CallbackQuery) -> None:
    text, kb = await reg_content()
    await safe_edit(call.message, text, kb)
    await call.answer()


@router.callback_query(F.data.regexp(r"^a:rm:\w+$"))
async def cb_reg_mode(call: CallbackQuery) -> None:
    mode = call.data.split(":")[2]
    if mode not in REG_MODES:
        await call.answer("Невідомий режим", show_alert=True)
        return
    await ctx.db.set_setting("registration", mode)
    text, kb = await reg_content()
    await safe_edit(call.message, text, kb)
    await call.answer("Збережено")


# ---------- розсилка ----------
@router.callback_query(F.data == "a:bc")
async def cb_broadcast(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.broadcast_text)
    await call.message.answer("📣 Надішли текст розсилки для всіх активних користувачів.\n/cancel: скасувати")
    await call.answer()


@router.message(AdminStates.broadcast_text, F.text)
async def broadcast_text(message: Message, state: FSMContext) -> None:
    if await _guard_text_input(message, state):
        return
    await state.update_data(text=message.text)
    await state.set_state(AdminStates.broadcast_confirm)
    count = await ctx.db.count_accounts("active")
    await message.answer(
        f"📣 <b>Попередній перегляд</b> (отримають: {count})\n\n{esc(message.text)}",
        reply_markup=markup([btn("✅ Надіслати всім", "a:bcok"), btn("Скасувати", "a:menu")]),
    )


@router.callback_query(F.data == "a:bcok")
async def cb_broadcast_send(call: CallbackQuery, state: FSMContext) -> None:
    text = (await state.get_data()).get("text")
    await state.clear()
    if not text:
        await call.answer("Текст розсилки втрачено, почни знову", show_alert=True)
        return
    await call.answer("Надсилаю...")
    await safe_edit(call.message, "⏳ Надсилаю розсилку...")
    ids = await ctx.db.account_ids("active")
    ok = 0
    for uid in ids:
        if await ctx.tell(uid, f"📣 {esc(text)}"):
            ok += 1
        await asyncio.sleep(0.06)
    await call.message.answer(f"✅ Розсилку надіслано: {ok} з {len(ids)}.")


# ---------- статистика ----------
@router.callback_query(F.data == "a:stat")
async def cb_stats(call: CallbackQuery) -> None:
    text = await admin_stats_text()
    await safe_edit(call.message, text, markup([btn("🔄 Оновити", "a:stat"), btn("🏠 Меню", "a:menu")]))
    await call.answer()


# ---------- стан усіх користувачів ----------
LIVE_PAGE = 5          # користувачів на сторінці
LIVE_MAX_SEARCHES = 8  # скільки пошуків одного користувача показувати


def _search_line(row, now: float) -> str:
    name = esc(row["sname"])
    if not row["active"]:
        return f"  ⏸ {name}"
    st = ctx.monitor.status_of(row["domain"], row["params"])
    if st.fail_since is not None:
        return f"  ⚠️ {name}: {esc(st.last_error[:40])} ({fmt_ago(now - st.fail_since)})"
    if st.last_ok is None:
        return f"  ⏳ {name}: ще не перевірявся"
    speed = f" · раз на {st.period:.2f} с" if st.period else ""
    slow = " 🐢 сторінка" if to_api_params(row["params"]) is None else ""
    return f"  ✅ {name}: {fmt_ago(now - st.last_ok)} тому{speed}{slow}"


@router.callback_query(F.data.regexp(r"^a:live:\d+$"))
async def cb_live(call: CallbackQuery) -> None:
    page = int(call.data.split(":")[2])
    rows = await ctx.db.overview()
    users: dict[int, dict] = {}
    for r in rows:
        u = users.setdefault(r["user_id"], {"acc": r, "searches": []})
        if r["sname"] is not None:
            u["searches"].append(r)

    ids = list(users)
    pages = max(1, (len(ids) + LIVE_PAGE - 1) // LIVE_PAGE)
    page = min(page, pages - 1)
    now = time.time()

    lines = [f"📡 <b>Стан користувачів</b> ({len(ids)})"]
    for uid in ids[page * LIVE_PAGE:(page + 1) * LIVE_PAGE]:
        u = users[uid]
        acc = u["acc"]
        searches = u["searches"]
        active = sum(1 for s in searches if s["active"])
        lines.append(
            f"\n👤 <b>{esc(person_label(acc))}</b> · {esc(acc['t_title'])} "
            f"({acc['t_interval']:g} с) · пошуків: {active}"
        )
        if not searches:
            lines.append("  немає пошуків")
        for s in searches[:LIVE_MAX_SEARCHES]:
            lines.append(_search_line(s, now))
        if len(searches) > LIVE_MAX_SEARCHES:
            lines.append(f"  …ще {len(searches) - LIVE_MAX_SEARCHES}")

    text = "\n".join(lines)
    if len(text) > 3900:
        text = text[:3900] + "\n…"
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"a:live:{page - 1}"))
    nav.append(btn(f"{page + 1}/{pages} 🔄", f"a:live:{page}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"a:live:{page + 1}"))
    await safe_edit(call.message, text, markup(nav, [btn("🏠 Меню", "a:menu")]))
    await call.answer()


# ---------- тест затримки ----------
_lagtest_busy = False


async def _do_lagtest(chat_id: int, domain: str, target: str) -> None:
    global _lagtest_busy
    try:
        text = await lagtest.run(ctx.monitor.client, domain, target)
    except Exception as e:  # noqa: BLE001
        log.exception("lagtest")
        text = f"Тест не вдався: {esc(type(e).__name__)}: {esc(str(e)[:150])}"
    finally:
        _lagtest_busy = False
    log.info("lagtest звіт:\n%s", text)  # копія в журнал: якщо Telegram не прийме, її можна дістати звідти
    chunks, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > 3800:  # ліміт Telegram 4096 символів
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    chunks.append(cur)
    for chunk in chunks:
        try:
            await ctx.bot.send_message(chat_id, chunk)
        except Exception:  # noqa: BLE001
            log.exception("lagtest: не вдалося надіслати частину звіту")
            try:
                await ctx.bot.send_message(chat_id, chunk, parse_mode=None)
            except Exception:  # noqa: BLE001
                pass


@router.message(Command("lagtest"))
async def cmd_lagtest(message: Message) -> None:
    global _lagtest_busy
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(
            "Надішли команду з ссилкою на пошук Vinted, де нові оголошення з'являються часто "
            "(без кольору й матеріалу):\n/lagtest https://www.vinted.pl/catalog?..."
        )
        return
    try:
        domain, target = parse_search_url(parts[1])
    except InvalidVintedUrl as e:
        await message.answer(f"Ссилка не підійшла: {esc(str(e))}")
        return
    if _lagtest_busy:
        await message.answer("Тест уже йде, дочекайся результату.")
        return
    _lagtest_busy = True
    await message.answer("🧪 Тест іде ≈4,5 хв. Це кілька МБ трафіку. Результат прийде сюди.")
    asyncio.create_task(_do_lagtest(message.chat.id, domain, target))


# ---------- резервна копія ----------
@router.callback_query(F.data == "a:bk")
async def cb_backup(call: CallbackQuery) -> None:
    await call.answer("Створюю копію...")
    try:
        await ctx.monitor.backup_now(send_to=[call.from_user.id])
    except Exception:
        log.exception("Не вдалося створити резервну копію")
        await call.message.answer("❌ Не вдалося створити копію, дивись логи сервера.")
