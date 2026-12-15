"""User interface: menu, searches, filters, plan, settings."""
import logging
import re
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ctx import ctx
from filters import parse_words
from i18n import LANGS, t
from ui import (
    admin_stats_text, BTN_HELP, BTN_LIST, BTN_NEW, BTN_SETTINGS, BTN_TARIFF,
    esc, filters_menu_kb, fmt_ago, fmt_date, main_menu_kb, mode_name,
    search_card_kb, search_card_text,
)
from vinted import InvalidVintedUrl, parse_search_url

log = logging.getLogger(__name__)
router = Router()

URL_RE = re.compile(r"https?://\S+")
MAX_NAME = 40
MAX_STORED = 30          # how many searches (including paused ones) a user may keep
MAX_WORDS_LEN = 200
REQUEST_COOLDOWN = 3600  # a plan-change request at most once per hour

_last_tariff_request: dict[int, float] = {}

# filter field -> (database column, i18n key of the prompt)
FIELD_INFO = {
    "inc": ("include_words", "field_inc"),
    "exc": ("exclude_words", "field_exc"),
    "pmin": ("price_min", "field_pmin"),
    "pmax": ("price_max", "field_pmax"),
}


class AddSearch(StatesGroup):
    name = State()


class Rename(StatesGroup):
    name = State()


class EditField(StatesGroup):
    value = State()


# ---------- helpers ----------
async def safe_edit(message: Message, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e).lower():
            raise


async def send_card(message: Message, uid: int, sid: int, lang: str) -> None:
    s = await ctx.db.get_search(sid, uid)
    if s is None:
        await message.answer(t(lang, "search_not_found"))
        return
    await message.answer(search_card_text(s, lang), reply_markup=search_card_kb(s, lang))


async def edit_card(message: Message, uid: int, sid: int, lang: str) -> None:
    s = await ctx.db.get_search(sid, uid)
    if s is None:
        await safe_edit(message, t(lang, "search_not_found"))
        return
    await safe_edit(message, search_card_text(s, lang), search_card_kb(s, lang))


async def validate_name(uid: int, text: str, lang: str, own_name: str | None = None) -> str | None:
    """Returns an error text, or None if the name is fine."""
    if text.startswith("/"):
        return t(lang, "name_finish_first")
    if URL_RE.search(text):
        return t(lang, "name_looks_like_url")
    if not 1 <= len(text) <= MAX_NAME:
        return t(lang, "name_length", max=MAX_NAME)
    taken = {n.casefold() for n in await ctx.db.search_names(uid)}
    if own_name:
        taken.discard(own_name.casefold())
    if text.casefold() in taken:
        return t(lang, "name_taken")
    return None


# ---------- start, menu, cancel ----------
@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message, state: FSMContext, is_admin: bool, lang: str) -> None:
    await state.clear()
    await message.answer(t(lang, "welcome"), reply_markup=main_menu_kb(is_admin, lang))


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, is_admin: bool, lang: str) -> None:
    await state.clear()
    await message.answer(t(lang, "cancelled"), reply_markup=main_menu_kb(is_admin, lang))


@router.message(Command("help"))
@router.message(F.text.in_(BTN_HELP))
async def cmd_help(message: Message, state: FSMContext, lang: str) -> None:
    await state.clear()
    await message.answer(t(lang, "help"))


@router.message(Command("id"))
async def cmd_id(message: Message, lang: str) -> None:
    await message.answer(t(lang, "your_id", id=message.from_user.id))


@router.message(F.text.in_(BTN_NEW))
async def btn_new(message: Message, state: FSMContext, lang: str) -> None:
    await state.clear()
    await message.answer(t(lang, "how_to_add"))


@router.message(Command("list"))
@router.message(F.text.in_(BTN_LIST))
async def show_list(message: Message, state: FSMContext, lang: str) -> None:
    await state.clear()
    searches = await ctx.db.list_searches(message.from_user.id)
    if not searches:
        await message.answer(t(lang, "list_empty"))
        return
    for s in searches:
        await message.answer(search_card_text(s, lang), reply_markup=search_card_kb(s, lang))


# ---------- plan ----------
@router.message(F.text.in_(BTN_TARIFF))
async def btn_tariff(message: Message, state: FSMContext, acc, lang: str) -> None:
    await state.clear()
    uid = message.from_user.id
    active = await ctx.db.count_active(uid)
    until = acc["tariff_until"]
    if until and acc["tariff"] == acc["t_name"]:
        term = t(lang, "term_until", date=fmt_date(until))
    else:
        term = t(lang, "term_forever")

    lines = [
        t(lang, "tariff_title", title=esc(acc["t_title"]), term=term),
        t(lang, "tariff_active", active=active, max=acc["t_max"]),
        t(lang, "tariff_interval", sec=acc["t_interval"]),
        "",
        t(lang, "tariff_available"),
    ]
    for tf in await ctx.db.list_tariffs():
        lines.append(t(lang, "tariff_line", title=esc(tf["title"]), max=tf["max_searches"], sec=tf["interval_sec"]))

    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_tariff_request"), callback_data="rq:tariff")
    await message.answer("\n".join(lines), reply_markup=kb.as_markup())


@router.callback_query(F.data == "rq:tariff")
async def cb_request_tariff(call: CallbackQuery, acc, lang: str) -> None:
    uid = call.from_user.id
    now = time.time()
    if now - _last_tariff_request.get(uid, 0.0) < REQUEST_COOLDOWN:
        await call.answer(t(lang, "tariff_request_wait"), show_alert=True)
        return
    _last_tariff_request[uid] = now

    name = call.from_user.full_name or str(uid)
    tag = f" (@{call.from_user.username})" if call.from_user.username else ""

    def make(admin_lang: str):
        kb = InlineKeyboardBuilder()
        kb.button(text=t(admin_lang, "btn_open_card"), callback_data=f"a:u:{uid}")
        text = t(admin_lang, "tariff_request_admin", name=esc(name), tag=esc(tag), uid=uid, plan=esc(acc["t_title"]))
        return text, kb.as_markup()

    await ctx.notify_admins(make)
    await call.answer(t(lang, "tariff_request_sent"), show_alert=True)


# ---------- settings: quiet hours, language ----------
def settings_text(acc, lang: str) -> str:
    start, end = acc["quiet_from"], acc["quiet_to"]
    if start is None or end is None or start == end:
        quiet = t(lang, "quiet_off")
    else:
        quiet = f"{start:02d}:00–{end:02d}:00"
    return t(lang, "settings", quiet=quiet, tz=esc(ctx.tz), language=LANGS[lang])


def settings_kb(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="22:00–08:00", callback_data="qh:22:8")
    kb.button(text="23:00–07:00", callback_data="qh:23:7")
    kb.button(text="00:00–09:00", callback_data="qh:0:9")
    kb.button(text=t(lang, "quiet_turn_off"), callback_data="qh:off")
    kb.button(text=t(lang, "btn_language"), callback_data="lg:menu")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


@router.message(F.text.in_(BTN_SETTINGS))
async def btn_settings(message: Message, state: FSMContext, acc, lang: str) -> None:
    await state.clear()
    await message.answer(settings_text(acc, lang), reply_markup=settings_kb(lang))


@router.callback_query(F.data.startswith("qh:"))
async def cb_quiet(call: CallbackQuery, lang: str) -> None:
    parts = call.data.split(":")
    uid = call.from_user.id
    if parts[1] == "off":
        await ctx.db.set_quiet(uid, None, None)
    else:
        await ctx.db.set_quiet(uid, int(parts[1]), int(parts[2]))
    acc = await ctx.db.get_account(uid)
    await safe_edit(call.message, settings_text(acc, lang), settings_kb(lang))
    await call.answer(t(lang, "saved"))


def language_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for code, title in LANGS.items():
        kb.button(text=title, callback_data=f"lg:{code}")
    kb.adjust(2)
    return kb.as_markup()


@router.message(Command("lang"))
async def cmd_lang(message: Message, state: FSMContext, lang: str) -> None:
    await state.clear()
    await message.answer(t(lang, "lang_prompt"), reply_markup=language_kb())


@router.callback_query(F.data == "lg:menu")
async def cb_lang_menu(call: CallbackQuery, lang: str) -> None:
    await call.message.answer(t(lang, "lang_prompt"), reply_markup=language_kb())
    await call.answer()


@router.callback_query(F.data.regexp(r"^lg:[a-z]{2}$"))
async def cb_lang_set(call: CallbackQuery, is_admin: bool) -> None:
    code = call.data.split(":")[1]
    if code not in LANGS:
        await call.answer()
        return
    uid = call.from_user.id
    await ctx.db.set_lang(uid, code)
    ctx.langs[uid] = code
    await call.answer(t(code, "lang_changed"))
    try:
        await call.message.delete()
    except TelegramBadRequest:
        pass
    # new keyboard texts in the chosen language
    await call.message.answer(t(code, "lang_changed"), reply_markup=main_menu_kb(is_admin, code))


# ---------- adding a search ----------
@router.message(StateFilter(None), F.text.regexp(URL_RE))
async def on_link(message: Message, state: FSMContext, acc, lang: str) -> None:
    uid = message.from_user.id
    url = URL_RE.search(message.text).group(0)
    try:
        domain, params = parse_search_url(url)
    except InvalidVintedUrl as e:
        await message.answer(f"❌ {t(lang, e.key)}")
        return

    existing = await ctx.db.find_search(uid, domain, params)
    if existing:
        await message.answer(t(lang, "search_exists", name=esc(existing["name"])))
        return
    if await ctx.db.count_active(uid) >= acc["t_max"]:
        await message.answer(t(lang, "limit_active", title=esc(acc["t_title"]), max=acc["t_max"]))
        return
    if await ctx.db.count_all(uid) >= MAX_STORED:
        await message.answer(t(lang, "limit_stored", max=MAX_STORED))
        return

    await state.set_state(AddSearch.name)
    await state.update_data(url=url, domain=domain, params=params)
    await message.answer(t(lang, "ask_name"))


@router.message(AddSearch.name, F.text)
async def add_name(message: Message, state: FSMContext, acc, lang: str) -> None:
    uid = message.from_user.id
    name = message.text.strip()
    error = await validate_name(uid, name, lang)
    if error:
        await message.answer(f"❌ {error}")
        return

    data = await state.get_data()
    await state.clear()

    # The limit may have changed while the user was thinking of a name
    if await ctx.db.count_active(uid) >= acc["t_max"]:
        await message.answer(t(lang, "limit_reached"))
        return

    sid = await ctx.db.add_search(uid, data["url"], data["domain"], data["params"], name)
    if sid is None:
        await message.answer(t(lang, "search_exists_short"))
        return

    wait = await message.answer(t(lang, "saving_current"))
    try:
        await ctx.monitor.seed(data["domain"], data["params"])
    except Exception:
        log.exception("Could not take the initial snapshot of the search")
    try:
        await wait.delete()
    except TelegramBadRequest:
        pass

    await message.answer(t(lang, "search_added", name=esc(name)))
    await send_card(message, uid, sid, lang)


@router.message(Rename.name, F.text)
async def rename_name(message: Message, state: FSMContext, lang: str) -> None:
    uid = message.from_user.id
    data = await state.get_data()
    sid = data["sid"]
    s = await ctx.db.get_search(sid, uid)
    if s is None:
        await state.clear()
        await message.answer(t(lang, "search_not_found"))
        return
    name = message.text.strip()
    error = await validate_name(uid, name, lang, own_name=s["name"])
    if error:
        await message.answer(f"❌ {error}")
        return
    await ctx.db.rename_search(sid, uid, name)
    await state.clear()
    await send_card(message, uid, sid, lang)


# ---------- extra filters ----------
@router.message(EditField.value, F.text)
async def edit_field_value(message: Message, state: FSMContext, lang: str) -> None:
    uid = message.from_user.id
    data = await state.get_data()
    sid, field = data["sid"], data["field"]
    column = FIELD_INFO[field][0]
    text = message.text.strip()

    if text.startswith("/"):
        await message.answer(t(lang, "finish_input_first"))
        return

    clear = text in ("-", "—")
    if field in ("inc", "exc"):
        value = "" if clear else ", ".join(parse_words(text))
        if len(value) > MAX_WORDS_LEN:
            await message.answer(t(lang, "too_long", max=MAX_WORDS_LEN))
            return
    else:
        if clear:
            value = None
        else:
            try:
                value = float(text.replace(",", ".").replace(" ", ""))
            except ValueError:
                await message.answer(t(lang, "need_number"))
                return
            if value < 0:
                await message.answer(t(lang, "price_negative"))
                return

    await ctx.db.set_filter(sid, uid, column, value)
    await state.clear()
    await message.answer(t(lang, "saved_ok"))
    await send_card(message, uid, sid, lang)


@router.callback_query(F.data.startswith("sf:"))
async def cb_filters_menu(call: CallbackQuery, lang: str) -> None:
    sid = int(call.data.split(":")[1])
    s = await ctx.db.get_search(sid, call.from_user.id)
    if s is None:
        await call.answer(t(lang, "search_not_found_alert"), show_alert=True)
        return
    text = f"{search_card_text(s, lang)}\n\n{t(lang, 'filters_intro')}"
    await safe_edit(call.message, text, filters_menu_kb(sid, lang))
    await call.answer()


@router.callback_query(F.data.startswith("fi:"))
async def cb_field_prompt(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    _, sid, field = call.data.split(":")
    sid = int(sid)
    if field not in FIELD_INFO or await ctx.db.get_search(sid, call.from_user.id) is None:
        await call.answer(t(lang, "search_not_found_alert"), show_alert=True)
        return
    await state.set_state(EditField.value)
    await state.update_data(sid=sid, field=field)
    await call.message.answer(f"{t(lang, FIELD_INFO[field][1])}\n\n{t(lang, 'cancel_hint')}")
    await call.answer()


@router.callback_query(F.data.startswith("fx:"))
async def cb_clear_filters(call: CallbackQuery, lang: str) -> None:
    sid = int(call.data.split(":")[1])
    if not await ctx.db.clear_filters(sid, call.from_user.id):
        await call.answer(t(lang, "search_not_found_alert"), show_alert=True)
        return
    await edit_card(call.message, call.from_user.id, sid, lang)
    await call.answer(t(lang, "filters_cleared"))


@router.callback_query(F.data.startswith("sb:"))
async def cb_back(call: CallbackQuery, lang: str) -> None:
    await edit_card(call.message, call.from_user.id, int(call.data.split(":")[1]), lang)
    await call.answer()


# ---------- pause / resume / rename / delete ----------
@router.callback_query(F.data.startswith("sp:"))
async def cb_pause(call: CallbackQuery, lang: str) -> None:
    parts = call.data.split(":")
    sid, from_list = int(parts[1]), len(parts) > 2
    uid = call.from_user.id
    if not await ctx.db.set_active(sid, uid, False):
        await call.answer(t(lang, "search_not_found_alert"), show_alert=True)
        return
    await call.answer(t(lang, "search_paused"))
    if from_list:
        await edit_card(call.message, uid, sid, lang)
    else:
        # button under a notification: remove "Pause", keep the link to the listing
        markup = call.message.reply_markup
        if markup and markup.inline_keyboard:
            try:
                await call.message.edit_reply_markup(
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[markup.inline_keyboard[0]])
                )
            except TelegramBadRequest:
                pass


@router.callback_query(F.data.startswith("sr:"))
async def cb_resume(call: CallbackQuery, acc, lang: str) -> None:
    sid = int(call.data.split(":")[1])
    uid = call.from_user.id
    s = await ctx.db.get_search(sid, uid)
    if s is None:
        await call.answer(t(lang, "search_not_found_alert"), show_alert=True)
        return
    if await ctx.db.count_active(uid) >= acc["t_max"]:
        await call.answer(t(lang, "limit_resume", max=acc["t_max"], title=acc["t_title"]), show_alert=True)
        return
    await ctx.db.set_active(sid, uid, True)
    await edit_card(call.message, uid, sid, lang)
    await call.answer(t(lang, "search_resumed"))


@router.callback_query(F.data.startswith("rn:"))
async def cb_rename(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    sid = int(call.data.split(":")[1])
    s = await ctx.db.get_search(sid, call.from_user.id)
    if s is None:
        await call.answer(t(lang, "search_not_found_alert"), show_alert=True)
        return
    await state.set_state(Rename.name)
    await state.update_data(sid=sid)
    await call.message.answer(t(lang, "ask_rename", name=esc(s["name"]), max=MAX_NAME))
    await call.answer()


@router.callback_query(F.data.startswith("dl:"))
async def cb_delete_ask(call: CallbackQuery, lang: str) -> None:
    sid = int(call.data.split(":")[1])
    s = await ctx.db.get_search(sid, call.from_user.id)
    if s is None:
        await call.answer(t(lang, "search_not_found_alert"), show_alert=True)
        return
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_yes_delete"), callback_data=f"dy:{sid}")
    kb.button(text=t(lang, "btn_cancel"), callback_data=f"sb:{sid}")
    kb.adjust(2)
    await safe_edit(call.message, t(lang, "delete_ask", name=esc(s["name"])), kb.as_markup())
    await call.answer()


@router.callback_query(F.data.startswith("dy:"))
async def cb_delete_confirm(call: CallbackQuery, lang: str) -> None:
    sid = int(call.data.split(":")[1])
    removed = await ctx.db.remove_search(sid, call.from_user.id)
    await safe_edit(call.message, t(lang, "deleted" if removed else "already_deleted"))
    await call.answer()


# ---------- status ----------
@router.message(Command("status"))
async def cmd_status(message: Message, state: FSMContext, acc, is_admin: bool, lang: str) -> None:
    await state.clear()
    uid = message.from_user.id
    searches = await ctx.db.list_searches(uid)
    active = sum(1 for s in searches if s["active"])

    lines = [
        t(lang, "status_title"),
        t(lang, "status_plan", title=esc(acc["t_title"]), sec=acc["t_interval"]),
        t(lang, "tariff_active", active=active, max=acc["t_max"]),
    ]
    now = time.time()
    for s in searches:
        lines.append(f"\n🔖 <b>{esc(s['name'])}</b>")
        if not s["active"]:
            lines.append(t(lang, "status_paused"))
            continue
        st = ctx.monitor.status_of(s["domain"], s["params"])
        mode = mode_name(s["params"], lang)
        if st.fail_since is not None:
            state_text = t(lang, "status_error", err=esc(st.last_error[:80]), ago=fmt_ago(now - st.fail_since, lang))
        elif st.last_ok is None:
            state_text = t(lang, "status_not_checked")
        else:
            state_text = t(lang, "status_checked", ago=fmt_ago(now - st.last_ok, lang))
        lines.append(t(lang, "status_line", state=state_text, mode=mode))

    if is_admin:
        lines.append("\n" + await admin_stats_text(lang))
    await message.answer("\n".join(lines))


# ---------- everything else (the last handler in this router) ----------
@router.message(StateFilter(None))
async def fallback(message: Message, lang: str) -> None:
    await message.answer(t(lang, "fallback"))
