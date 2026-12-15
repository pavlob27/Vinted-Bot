"""Admin panel: requests, users, plans, registration, broadcast, statistics."""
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
from i18n import t
from ui import BTN_ADMIN, MENU_TEXTS, admin_stats_text, esc, fmt_ago, fmt_date, main_menu_kb, person_label
from user_handlers import safe_edit
from vinted import InvalidVintedUrl, parse_search_url

log = logging.getLogger(__name__)

PAGE = 8
DURATIONS = (30, 90, 365, 0)  # days; 0 = no expiry
STATUS_ICON = {"active": "✅", "pending": "⏳", "blocked": "🚫"}
REG_MODES = ("approval", "open", "closed")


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


async def _guard_text_input(message: Message, state: FSMContext, lang: str) -> bool:
    """True if the message is not an input (a menu button or a command): the state is cancelled."""
    text = (message.text or "").strip()
    if text in MENU_TEXTS:
        await state.clear()
        await message.answer(t(lang, "a_cancelled_again"))
        return True
    if text.startswith("/"):
        if text.split()[0] == "/cancel":
            await state.clear()
            await message.answer(t(lang, "cancelled"))
        else:
            await message.answer(t(lang, "finish_input_first"))
        return True
    return False


# ---------- menu ----------
async def menu_content(lang: str) -> tuple[str, InlineKeyboardMarkup]:
    pending = await ctx.db.count_accounts("pending")
    return t(lang, "a_title"), markup(
        [btn(t(lang, "a_btn_requests", n=pending), "a:req"), btn(t(lang, "a_btn_users"), "a:usr:0")],
        [btn(t(lang, "a_btn_plans"), "a:tl"), btn(t(lang, "a_btn_registration"), "a:reg")],
        [btn(t(lang, "a_btn_broadcast"), "a:bc"), btn(t(lang, "a_btn_stats"), "a:stat")],
        [btn(t(lang, "a_btn_live"), "a:live:0"), btn(t(lang, "a_btn_backup"), "a:bk")],
    )


@router.message(Command("admin"))
@router.message(F.text.in_(BTN_ADMIN))
async def cmd_admin(message: Message, state: FSMContext, lang: str) -> None:
    await state.clear()
    text, kb = await menu_content(lang)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "a:menu")
async def cb_menu(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    text, kb = await menu_content(lang)
    await safe_edit(call.message, text, kb)
    await call.answer()


# ---------- requests ----------
@router.callback_query(F.data == "a:req")
async def cb_requests(call: CallbackQuery, lang: str) -> None:
    accs = await ctx.db.list_accounts("pending", 0, 10)
    back = [btn(t(lang, "a_btn_menu"), "a:menu")]
    if not accs:
        await safe_edit(call.message, t(lang, "a_no_requests"), markup(back))
        await call.answer()
        return
    lines = [t(lang, "a_requests_title")]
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
async def cb_approve(call: CallbackQuery, lang: str) -> None:
    uid = int(call.data.split(":")[2])
    if await ctx.db.get_account(uid) is None:
        await call.answer(t(lang, "a_user_not_found"), show_alert=True)
        return
    await ctx.db.set_status(uid, "active")
    acc = await ctx.db.get_account(uid)
    ulang = ctx.lang(uid)
    await ctx.tell(
        uid,
        t(ulang, "access_granted", title=esc(acc["t_title"]), max=acc["t_max"], sec=acc["t_interval"]),
        main_menu_kb(False, ulang),
    )
    await safe_edit(call.message, t(lang, "a_accepted", name=esc(person_label(acc))),
                    markup([btn(t(lang, "a_btn_card"), f"a:u:{uid}"), btn(t(lang, "a_btn_back_requests"), "a:req")]))
    await call.answer(t(lang, "a_accepted_alert"))


@router.callback_query(F.data.regexp(r"^a:rj:\d+$"))
async def cb_reject(call: CallbackQuery, lang: str) -> None:
    uid = int(call.data.split(":")[2])
    acc = await ctx.db.get_account(uid)
    if acc is None:
        await call.answer(t(lang, "a_user_not_found"), show_alert=True)
        return
    await ctx.db.set_status(uid, "blocked")
    await ctx.tell(uid, t(ctx.lang(uid), "request_rejected"))
    await safe_edit(call.message, t(lang, "a_rejected", name=esc(person_label(acc))),
                    markup([btn(t(lang, "a_btn_card"), f"a:u:{uid}"), btn(t(lang, "a_btn_back_requests"), "a:req")]))
    await call.answer(t(lang, "a_rejected_alert"))


# ---------- users ----------
@router.callback_query(F.data.regexp(r"^a:usr:\d+$"))
async def cb_users(call: CallbackQuery, lang: str) -> None:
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
    rows += [nav, [btn(t(lang, "a_btn_menu"), "a:menu")]]
    await safe_edit(call.message, t(lang, "a_users_title", total=total), markup(*rows))
    await call.answer()


async def user_card(uid: int, lang: str):
    acc = await ctx.db.get_account(uid)
    if acc is None:
        return None
    active = await ctx.db.count_active(uid)
    total = await ctx.db.count_all(uid)
    until = acc["tariff_until"]
    if acc["tariff"] != acc["t_name"]:
        tariff = t(lang, "a_plan_expired", title=esc(acc["t_title"]))
    elif until:
        tariff = t(lang, "a_plan_until", title=esc(acc["t_title"]), date=fmt_date(until))
    else:
        tariff = t(lang, "a_plan_forever", title=esc(acc["t_title"]))
    tag = f" (@{esc(acc['username'])})" if acc["username"] else ""
    text = t(
        lang, "a_user_card",
        name=esc(person_label(acc)), tag=tag, uid=uid,
        icon=STATUS_ICON.get(acc["status"], ""), status=t(lang, f"status_{acc['status']}"),
        plan=tariff, active=active, max=acc["t_max"], total=total, created=fmt_date(acc["created_at"]),
    )
    rows = []
    if uid not in ctx.admin_ids:
        if acc["status"] == "active":
            rows.append([btn(t(lang, "a_btn_ban"), f"a:ban:{uid}")])
        else:
            rows.append([btn(t(lang, "a_btn_activate"), f"a:act:{uid}")])
        rows.append([btn(t(lang, "a_btn_change_plan"), f"a:tar:{uid}")])
        rows.append([btn(t(lang, "a_btn_plus_days", n=30), f"a:ext:{uid}:30"),
                     btn(t(lang, "a_btn_plus_days", n=90), f"a:ext:{uid}:90")])
    rows.append([btn(t(lang, "a_btn_write"), f"a:msg:{uid}")])
    rows.append([btn(t(lang, "a_btn_to_list"), "a:usr:0")])
    return text, markup(*rows)


async def show_user_card(call: CallbackQuery, uid: int, lang: str) -> None:
    card = await user_card(uid, lang)
    if card is None:
        await call.answer(t(lang, "a_user_not_found"), show_alert=True)
        return
    await safe_edit(call.message, card[0], card[1])


@router.callback_query(F.data.regexp(r"^a:u:\d+$"))
async def cb_user(call: CallbackQuery, lang: str) -> None:
    await show_user_card(call, int(call.data.split(":")[2]), lang)
    await call.answer()


@router.callback_query(F.data.regexp(r"^a:(ban|act):\d+$"))
async def cb_status(call: CallbackQuery, lang: str) -> None:
    _, action, uid = call.data.split(":")
    uid = int(uid)
    if uid in ctx.admin_ids:
        await call.answer(t(lang, "a_cannot_change_admin"), show_alert=True)
        return
    if await ctx.db.get_account(uid) is None:
        await call.answer(t(lang, "a_user_not_found"), show_alert=True)
        return
    ulang = ctx.lang(uid)
    if action == "ban":
        await ctx.db.set_status(uid, "blocked")
        await ctx.tell(uid, t(ulang, "access_closed_now"))
        await call.answer(t(lang, "a_banned_alert"))
    else:
        await ctx.db.set_status(uid, "active")
        await ctx.tell(uid, t(ulang, "access_reopened"), main_menu_kb(False, ulang))
        await call.answer(t(lang, "a_activated_alert"))
    await show_user_card(call, uid, lang)


# ---------- assigning a plan ----------
@router.callback_query(F.data.regexp(r"^a:tar:\d+$"))
async def cb_choose_tariff(call: CallbackQuery, lang: str) -> None:
    uid = int(call.data.split(":")[2])
    rows = [
        [btn(t(lang, "a_plan_button", title=tf["title"], max=tf["max_searches"], sec=tf["interval_sec"]),
             f"a:st:{uid}:{tf['name']}")]
        for tf in await ctx.db.list_tariffs()
    ]
    rows.append([btn(t(lang, "back"), f"a:u:{uid}")])
    await safe_edit(call.message, t(lang, "a_choose_plan"), markup(*rows))
    await call.answer()


async def apply_tariff(uid: int, name: str, days: int) -> None:
    now = int(time.time())
    until = None if (days == 0 or name == "free") else now + days * 86400
    await ctx.db.set_tariff(uid, name, until)
    paused = await ctx.db.enforce_limit(uid)
    tf = await ctx.db.get_tariff(name)
    ulang = ctx.lang(uid)
    text = t(ulang, "plan_changed", title=esc(tf["title"]))
    text += t(ulang, "plan_changed_until", date=fmt_date(until)) if until else ""
    text += "\n" + t(ulang, "plan_changed_limits", max=tf["max_searches"], sec=tf["interval_sec"])
    if paused:
        text += "\n" + t(ulang, "plan_changed_paused", n=paused)
    await ctx.tell(uid, text)


@router.callback_query(F.data.regexp(r"^a:st:\d+:\w+$"))
async def cb_tariff_chosen(call: CallbackQuery, lang: str) -> None:
    _, _, uid, name = call.data.split(":")
    uid = int(uid)
    if name == "admin" or await ctx.db.get_tariff(name) is None:
        await call.answer(t(lang, "a_no_such_plan"), show_alert=True)
        return
    if name == "free":
        await apply_tariff(uid, "free", 0)
        await call.answer(t(lang, "a_plan_changed_alert"))
        await show_user_card(call, uid, lang)
        return
    rows = [[btn(t(lang, "a_days", n=d) if d else t(lang, "a_forever"), f"a:du:{uid}:{name}:{d}")] for d in DURATIONS]
    rows.append([btn(t(lang, "back"), f"a:tar:{uid}")])
    await safe_edit(call.message, t(lang, "a_choose_term"), markup(*rows))
    await call.answer()


@router.callback_query(F.data.regexp(r"^a:du:\d+:\w+:\d+$"))
async def cb_tariff_duration(call: CallbackQuery, lang: str) -> None:
    _, _, uid, name, days = call.data.split(":")
    uid, days = int(uid), int(days)
    if name == "admin" or days not in DURATIONS or await ctx.db.get_tariff(name) is None:
        await call.answer(t(lang, "a_bad_data"), show_alert=True)
        return
    await apply_tariff(uid, name, days)
    await call.answer(t(lang, "a_plan_changed_alert"))
    await show_user_card(call, uid, lang)


@router.callback_query(F.data.regexp(r"^a:ext:\d+:\d+$"))
async def cb_extend(call: CallbackQuery, lang: str) -> None:
    _, _, uid, days = call.data.split(":")
    uid, days = int(uid), int(days)
    acc = await ctx.db.get_account(uid)
    if acc is None:
        await call.answer(t(lang, "a_user_not_found"), show_alert=True)
        return
    name = acc["t_name"]
    if name in ("free", "admin"):
        await call.answer(t(lang, "a_pick_paid_first"), show_alert=True)
        return
    if acc["tariff_until"] is None:
        await call.answer(t(lang, "a_already_forever"), show_alert=True)
        return
    new_until = max(int(time.time()), acc["tariff_until"]) + days * 86400
    await ctx.db.set_tariff(uid, name, new_until)
    await ctx.tell(uid, t(ctx.lang(uid), "plan_extended", title=esc(acc["t_title"]), date=fmt_date(new_until)))
    await call.answer(t(lang, "a_extended_alert", date=fmt_date(new_until)))
    await show_user_card(call, uid, lang)


# ---------- message to a user ----------
@router.callback_query(F.data.regexp(r"^a:msg:\d+$"))
async def cb_msg_prompt(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    uid = int(call.data.split(":")[2])
    acc = await ctx.db.get_account(uid)
    if acc is None:
        await call.answer(t(lang, "a_user_not_found"), show_alert=True)
        return
    await state.set_state(AdminStates.user_msg)
    await state.update_data(uid=uid)
    await call.message.answer(t(lang, "a_write_prompt", name=esc(person_label(acc))))
    await call.answer()


@router.message(AdminStates.user_msg, F.text)
async def send_user_msg(message: Message, state: FSMContext, lang: str) -> None:
    if await _guard_text_input(message, state, lang):
        return
    uid = (await state.get_data())["uid"]
    await state.clear()
    ok = await ctx.tell(uid, t(ctx.lang(uid), "admin_message", text=esc(message.text)))
    await message.answer(t(lang, "a_sent" if ok else "a_send_failed"))


# ---------- plans ----------
async def tariff_card(name: str, lang: str):
    tf = await ctx.db.get_tariff(name)
    if tf is None:
        return None
    text = t(lang, "a_plan_card", title=esc(tf["title"]), name=esc(name), max=tf["max_searches"],
             sec=tf["interval_sec"])
    return text, markup(
        [btn(t(lang, "a_btn_limit"), f"a:tv:{name}:max"), btn(t(lang, "a_btn_interval"), f"a:tv:{name}:int")],
        [btn(t(lang, "kb_rename"), f"a:tv:{name}:title")],
        [btn(t(lang, "a_btn_plans_back"), "a:tl")],
    )


@router.callback_query(F.data == "a:tl")
async def cb_tariffs(call: CallbackQuery, lang: str) -> None:
    rows = [
        [btn(t(lang, "a_plan_button", title=tf["title"], max=tf["max_searches"], sec=tf["interval_sec"]),
             f"a:te:{tf['name']}")]
        for tf in await ctx.db.list_tariffs(include_admin=True)
    ]
    rows.append([btn(t(lang, "a_btn_menu"), "a:menu")])
    await safe_edit(call.message, t(lang, "a_plans_title"), markup(*rows))
    await call.answer()


@router.callback_query(F.data.regexp(r"^a:te:\w+$"))
async def cb_tariff_card(call: CallbackQuery, lang: str) -> None:
    card = await tariff_card(call.data.split(":")[2], lang)
    if card is None:
        await call.answer(t(lang, "a_plan_not_found"), show_alert=True)
        return
    await safe_edit(call.message, card[0], card[1])
    await call.answer()


# plan field -> (database column, i18n key of the prompt)
TARIFF_FIELDS = {
    "max": ("max_searches", "a_prompt_limit"),
    "int": ("interval_sec", "a_prompt_interval"),
    "title": ("title", "a_prompt_title"),
}


@router.callback_query(F.data.regexp(r"^a:tv:\w+:\w+$"))
async def cb_tariff_value_prompt(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    _, _, name, field = call.data.split(":")
    if field not in TARIFF_FIELDS or await ctx.db.get_tariff(name) is None:
        await call.answer(t(lang, "a_bad_data"), show_alert=True)
        return
    await state.set_state(AdminStates.tariff_value)
    await state.update_data(name=name, field=field)
    await call.message.answer(f"{t(lang, TARIFF_FIELDS[field][1])}\n{t(lang, 'cancel_hint')}")
    await call.answer()


@router.message(AdminStates.tariff_value, F.text)
async def tariff_value(message: Message, state: FSMContext, lang: str) -> None:
    if await _guard_text_input(message, state, lang):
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
        await message.answer(t(lang, "a_bad_value"))
        return

    await ctx.db.update_tariff(name, column, value)
    await state.clear()
    note = ""
    if field == "max":
        paused = await ctx.db.enforce_limit_for_tariff(name)
        if paused:
            note = "\n" + t(lang, "a_paused_over_limit", n=paused)
    await message.answer(t(lang, "saved_ok") + note)
    card = await tariff_card(name, lang)
    await message.answer(card[0], reply_markup=card[1])


# ---------- registration ----------
async def reg_content(lang: str) -> tuple[str, InlineKeyboardMarkup]:
    mode = await ctx.db.get_setting("registration", "approval")
    rows = [[btn(("✅ " if m == mode else "") + t(lang, f"reg_{m}"), f"a:rm:{m}")] for m in REG_MODES]
    rows.append([btn(t(lang, "a_btn_menu"), "a:menu")])
    return t(lang, "a_reg_title"), markup(*rows)


@router.callback_query(F.data == "a:reg")
async def cb_reg(call: CallbackQuery, lang: str) -> None:
    text, kb = await reg_content(lang)
    await safe_edit(call.message, text, kb)
    await call.answer()


@router.callback_query(F.data.regexp(r"^a:rm:\w+$"))
async def cb_reg_mode(call: CallbackQuery, lang: str) -> None:
    mode = call.data.split(":")[2]
    if mode not in REG_MODES:
        await call.answer(t(lang, "a_unknown_mode"), show_alert=True)
        return
    await ctx.db.set_setting("registration", mode)
    text, kb = await reg_content(lang)
    await safe_edit(call.message, text, kb)
    await call.answer(t(lang, "saved"))


# ---------- broadcast ----------
@router.callback_query(F.data == "a:bc")
async def cb_broadcast(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(AdminStates.broadcast_text)
    await call.message.answer(t(lang, "a_broadcast_prompt"))
    await call.answer()


@router.message(AdminStates.broadcast_text, F.text)
async def broadcast_text(message: Message, state: FSMContext, lang: str) -> None:
    if await _guard_text_input(message, state, lang):
        return
    await state.update_data(text=message.text)
    await state.set_state(AdminStates.broadcast_confirm)
    count = await ctx.db.count_accounts("active")
    await message.answer(
        t(lang, "a_broadcast_preview", n=count, text=esc(message.text)),
        reply_markup=markup([btn(t(lang, "a_btn_send_all"), "a:bcok"), btn(t(lang, "btn_cancel"), "a:menu")]),
    )


@router.callback_query(F.data == "a:bcok")
async def cb_broadcast_send(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    text = (await state.get_data()).get("text")
    await state.clear()
    if not text:
        await call.answer(t(lang, "a_broadcast_lost"), show_alert=True)
        return
    await call.answer(t(lang, "a_sending_alert"))
    await safe_edit(call.message, t(lang, "a_sending"))
    ids = await ctx.db.account_ids("active")
    ok = 0
    for uid in ids:
        if await ctx.tell(uid, f"📣 {esc(text)}"):
            ok += 1
        await asyncio.sleep(0.06)
    await call.message.answer(t(lang, "a_broadcast_done", ok=ok, total=len(ids)))


# ---------- statistics ----------
@router.callback_query(F.data == "a:stat")
async def cb_stats(call: CallbackQuery, lang: str) -> None:
    text = await admin_stats_text(lang)
    await safe_edit(call.message, text,
                    markup([btn(t(lang, "a_btn_refresh"), "a:stat"), btn(t(lang, "a_btn_menu"), "a:menu")]))
    await call.answer()


# ---------- live state of all users ----------
LIVE_PAGE = 5          # users per page
LIVE_MAX_SEARCHES = 8  # how many searches of one user to show


def _search_line(row, now: float, lang: str) -> str:
    name = esc(row["sname"])
    if not row["active"]:
        return f"  ⏸ {name}"
    st = ctx.monitor.status_of(row["domain"], row["params"])
    if st.fail_since is not None:
        return f"  ⚠️ {name}: {esc(st.last_error[:40])} ({fmt_ago(now - st.fail_since, lang)})"
    if st.last_ok is None:
        return f"  ⏳ {name}: " + t(lang, "status_not_checked_short")
    speed = t(lang, "live_every", sec=st.period) if st.period else ""
    slow = t(lang, "live_page_mode") if to_api_params(row["params"]) is None else ""
    return f"  ✅ {name}: " + t(lang, "live_ago", ago=fmt_ago(now - st.last_ok, lang)) + speed + slow


@router.callback_query(F.data.regexp(r"^a:live:\d+$"))
async def cb_live(call: CallbackQuery, lang: str) -> None:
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

    lines = [t(lang, "live_title", n=len(ids))]
    for uid in ids[page * LIVE_PAGE:(page + 1) * LIVE_PAGE]:
        u = users[uid]
        acc = u["acc"]
        searches = u["searches"]
        active = sum(1 for s in searches if s["active"])
        lines.append("\n" + t(lang, "live_user", name=esc(person_label(acc)), plan=esc(acc["t_title"]),
                              sec=acc["t_interval"], active=active))
        if not searches:
            lines.append("  " + t(lang, "live_no_searches"))
        for s in searches[:LIVE_MAX_SEARCHES]:
            lines.append(_search_line(s, now, lang))
        if len(searches) > LIVE_MAX_SEARCHES:
            lines.append(t(lang, "live_more", n=len(searches) - LIVE_MAX_SEARCHES))

    text = "\n".join(lines)
    if len(text) > 3900:
        text = text[:3900] + "\n…"
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"a:live:{page - 1}"))
    nav.append(btn(f"{page + 1}/{pages} 🔄", f"a:live:{page}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"a:live:{page + 1}"))
    await safe_edit(call.message, text, markup(nav, [btn(t(lang, "a_btn_menu"), "a:menu")]))
    await call.answer()


# ---------- latency test ----------
_lagtest_busy = False


async def _do_lagtest(chat_id: int, domain: str, target: str, lang: str) -> None:
    global _lagtest_busy
    try:
        text = await lagtest.run(ctx.monitor.client, domain, target)
    except Exception as e:  # noqa: BLE001
        log.exception("lagtest")
        text = t(lang, "lagtest_failed", err=esc(f"{type(e).__name__}: {str(e)[:150]}"))
    finally:
        _lagtest_busy = False
    log.info("lagtest report:\n%s", text)  # a copy in the log: if Telegram refuses the message, it can be taken from here
    chunks, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > 3800:  # Telegram limit is 4096 characters
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    chunks.append(cur)
    for chunk in chunks:
        try:
            await ctx.bot.send_message(chat_id, chunk)
        except Exception:  # noqa: BLE001
            log.exception("lagtest: could not send a part of the report")
            try:
                await ctx.bot.send_message(chat_id, chunk, parse_mode=None)
            except Exception:  # noqa: BLE001
                pass


@router.message(Command("lagtest"))
async def cmd_lagtest(message: Message, lang: str) -> None:
    global _lagtest_busy
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(t(lang, "lagtest_usage"))
        return
    try:
        domain, target = parse_search_url(parts[1])
    except InvalidVintedUrl as e:
        await message.answer(t(lang, "lagtest_bad_link", err=esc(t(lang, e.key))))
        return
    if _lagtest_busy:
        await message.answer(t(lang, "lagtest_busy"))
        return
    _lagtest_busy = True
    await message.answer(t(lang, "lagtest_started"))
    asyncio.create_task(_do_lagtest(message.chat.id, domain, target, lang))


# ---------- backup ----------
@router.callback_query(F.data == "a:bk")
async def cb_backup(call: CallbackQuery, lang: str) -> None:
    await call.answer(t(lang, "a_backup_creating"))
    try:
        await ctx.monitor.backup_now(send_to=[call.from_user.id])
    except Exception:
        log.exception("Could not create a backup")
        await call.message.answer(t(lang, "a_backup_failed"))
