"""Інтерфейс користувача: меню, пошуки, фільтри, тариф, налаштування."""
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

from client import to_api_params
from ctx import ctx
from filters import parse_words
from ui import (
    admin_stats_text, BTN_HELP, BTN_LIST, BTN_NEW, BTN_SETTINGS, BTN_TARIFF,
    esc, filters_menu_kb, fmt_ago, fmt_date, main_menu_kb,
    search_card_kb, search_card_text,
)
from vinted import InvalidVintedUrl, parse_search_url

log = logging.getLogger(__name__)
router = Router()

URL_RE = re.compile(r"https?://\S+")
MAX_NAME = 40
MAX_STORED = 30          # скільки пошуків (разом із призупиненими) можна зберігати
MAX_WORDS_LEN = 200
REQUEST_COOLDOWN = 3600  # запит на зміну тарифу не частіше, ніж раз на годину

_last_tariff_request: dict[int, float] = {}

WELCOME = (
    "👋 Я стежу за новими оголошеннями на Vinted і одразу пишу, коли з'являється щось за твоїми фільтрами.\n\n"
    "Натисни <b>➕ Новий пошук</b>, щоб почати."
)

HOW_TO_ADD = (
    "➕ <b>Як додати пошук</b>\n\n"
    "1. Відкрий Vinted і виставити фільтри (категорія, бренд, розмір, ціна...).\n"
    "2. Скопіюй посилання зі сторінки з результатами.\n"
    "3. Надішли його мені сюди, а потім дай пошуку назву: вона буде в кожному сповіщенні."
)

HELP = (
    "❓ <b>Допомога</b>\n\n"
    "<b>➕ Новий пошук</b>: надішли ссилку Vinted із фільтрами й дай назву.\n"
    "<b>📋 Мої пошуки</b>: пауза, перейменування, додаткові фільтри (слова, ціна), видалення.\n"
    "<b>💳 Тариф</b>: ліміт пошуків і швидкість перевірки.\n"
    "<b>⚙️ Налаштування</b>: тихі години (вночі сповіщення без звуку).\n\n"
    "Під кожним сповіщенням є кнопка паузи цього пошуку.\n"
    "/status: стан перевірок · /cancel: скасувати введення · /id: твій Telegram ID"
)

FIELD_INFO = {
    "inc": ("include_words", "➕ Надішли слова через кому. Оголошення пройде, якщо в назві або бренді є хоча б одне з них.\nПриклад: <code>куртка, jacket</code>\n«-» щоб очистити."),
    "exc": ("exclude_words", "➖ Надішли слова через кому. Оголошення з будь-яким із них буде пропущено.\nПриклад: <code>kopia, replica</code>\n«-» щоб очистити."),
    "pmin": ("price_min", "💰 Надішли мінімальну ціну числом (наприклад <code>50</code>). «-» щоб очистити."),
    "pmax": ("price_max", "💰 Надішли максимальну ціну числом (наприклад <code>150</code>). «-» щоб очистити."),
}


class AddSearch(StatesGroup):
    name = State()


class Rename(StatesGroup):
    name = State()


class EditField(StatesGroup):
    value = State()


# ---------- допоміжне ----------
async def safe_edit(message: Message, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e).lower():
            raise


async def send_card(message: Message, uid: int, sid: int) -> None:
    s = await ctx.db.get_search(sid, uid)
    if s is None:
        await message.answer("Пошук не знайдено.")
        return
    await message.answer(search_card_text(s), reply_markup=search_card_kb(s))


async def edit_card(message: Message, uid: int, sid: int) -> None:
    s = await ctx.db.get_search(sid, uid)
    if s is None:
        await safe_edit(message, "Пошук не знайдено.")
        return
    await safe_edit(message, search_card_text(s), search_card_kb(s))


async def validate_name(uid: int, text: str, own_name: str | None = None) -> str | None:
    """Повертає текст помилки або None, якщо назва підходить."""
    if text.startswith("/"):
        return "Спершу заверши введення назви або натисни /cancel."
    if URL_RE.search(text):
        return "Це схоже на ссилку. Напиши коротку назву, наприклад «Nike куртки до 150»."
    if not 1 <= len(text) <= MAX_NAME:
        return f"Назва має бути від 1 до {MAX_NAME} символів."
    taken = {n.casefold() for n in await ctx.db.search_names(uid)}
    if own_name:
        taken.discard(own_name.casefold())
    if text.casefold() in taken:
        return "Пошук із такою назвою вже є. Придумай іншу."
    return None


# ---------- старт, меню, скасування ----------
@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message, state: FSMContext, is_admin: bool) -> None:
    await state.clear()
    await message.answer(WELCOME, reply_markup=main_menu_kb(is_admin))


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, is_admin: bool) -> None:
    await state.clear()
    await message.answer("Скасовано.", reply_markup=main_menu_kb(is_admin))


@router.message(Command("help"))
@router.message(F.text == BTN_HELP)
async def cmd_help(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(HELP)


@router.message(Command("id"))
async def cmd_id(message: Message) -> None:
    await message.answer(f"Твій Telegram ID: <code>{message.from_user.id}</code>")


@router.message(F.text == BTN_NEW)
async def btn_new(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(HOW_TO_ADD)


@router.message(Command("list"))
@router.message(F.text == BTN_LIST)
async def show_list(message: Message, state: FSMContext) -> None:
    await state.clear()
    searches = await ctx.db.list_searches(message.from_user.id)
    if not searches:
        await message.answer("У тебе ще немає пошуків. Натисни «➕ Новий пошук».")
        return
    for s in searches:
        await message.answer(search_card_text(s), reply_markup=search_card_kb(s))


# ---------- тариф ----------
@router.message(F.text == BTN_TARIFF)
async def btn_tariff(message: Message, state: FSMContext, acc) -> None:
    await state.clear()
    uid = message.from_user.id
    active = await ctx.db.count_active(uid)
    until = acc["tariff_until"]
    term = f"до {fmt_date(until)}" if (until and acc["tariff"] == acc["t_name"]) else "безстроково"

    lines = [
        f"💳 <b>Твій тариф: {esc(acc['t_title'])}</b> ({term})",
        f"Активних пошуків: {active} з {acc['t_max']}",
        f"Перевірка кожні {acc['t_interval']:g} с",
        "",
        "<b>Доступні тарифи</b>",
    ]
    for t in await ctx.db.list_tariffs():
        lines.append(f"• {esc(t['title'])}: до {t['max_searches']} пошуків, перевірка кожні {t['interval_sec']:g} с")

    kb = InlineKeyboardBuilder()
    kb.button(text="📩 Запит на зміну тарифу", callback_data="rq:tariff")
    await message.answer("\n".join(lines), reply_markup=kb.as_markup())


@router.callback_query(F.data == "rq:tariff")
async def cb_request_tariff(call: CallbackQuery, acc) -> None:
    uid = call.from_user.id
    now = time.time()
    if now - _last_tariff_request.get(uid, 0.0) < REQUEST_COOLDOWN:
        await call.answer("Запит уже надіслано, зачекай відповіді адміністратора.", show_alert=True)
        return
    _last_tariff_request[uid] = now

    kb = InlineKeyboardBuilder()
    kb.button(text="👤 Відкрити картку", callback_data=f"a:u:{uid}")
    name = call.from_user.full_name or str(uid)
    tag = f" (@{call.from_user.username})" if call.from_user.username else ""
    await ctx.notify_admins(
        f"📩 <b>Запит на зміну тарифу</b>\n{esc(name)}{esc(tag)} · ID <code>{uid}</code>\n"
        f"Поточний тариф: {esc(acc['t_title'])}",
        kb.as_markup(),
    )
    await call.answer("✅ Запит надіслано адміністратору", show_alert=True)


# ---------- налаштування: тихі години ----------
def settings_text(acc) -> str:
    start, end = acc["quiet_from"], acc["quiet_to"]
    quiet = "вимкнено" if start is None or end is None or start == end else f"{start:02d}:00–{end:02d}:00"
    return (
        "⚙️ <b>Налаштування</b>\n\n"
        f"🌙 Тихі години: <b>{quiet}</b>\n"
        f"Часовий пояс: {esc(ctx.tz)}\n"
        "У цей час сповіщення приходять без звуку."
    )


def settings_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="22:00–08:00", callback_data="qh:22:8")
    kb.button(text="23:00–07:00", callback_data="qh:23:7")
    kb.button(text="00:00–09:00", callback_data="qh:0:9")
    kb.button(text="Вимкнути", callback_data="qh:off")
    kb.adjust(2, 2)
    return kb.as_markup()


@router.message(F.text == BTN_SETTINGS)
async def btn_settings(message: Message, state: FSMContext, acc) -> None:
    await state.clear()
    await message.answer(settings_text(acc), reply_markup=settings_kb())


@router.callback_query(F.data.startswith("qh:"))
async def cb_quiet(call: CallbackQuery) -> None:
    parts = call.data.split(":")
    uid = call.from_user.id
    if parts[1] == "off":
        await ctx.db.set_quiet(uid, None, None)
    else:
        await ctx.db.set_quiet(uid, int(parts[1]), int(parts[2]))
    acc = await ctx.db.get_account(uid)
    await safe_edit(call.message, settings_text(acc), settings_kb())
    await call.answer("Збережено")


# ---------- додавання пошуку ----------
@router.message(StateFilter(None), F.text.regexp(URL_RE))
async def on_link(message: Message, state: FSMContext, acc) -> None:
    uid = message.from_user.id
    url = URL_RE.search(message.text).group(0)
    try:
        domain, params = parse_search_url(url)
    except InvalidVintedUrl as e:
        await message.answer(f"❌ {e}")
        return

    existing = await ctx.db.find_search(uid, domain, params)
    if existing:
        await message.answer(f"Такий пошук уже є: «{esc(existing['name'])}».")
        return
    if await ctx.db.count_active(uid) >= acc["t_max"]:
        await message.answer(
            f"Ліміт активних пошуків за тарифом «{esc(acc['t_title'])}»: {acc['t_max']}.\n"
            "Постав якийсь на паузу, видали його або подивись «💳 Тариф»."
        )
        return
    if await ctx.db.count_all(uid) >= MAX_STORED:
        await message.answer(f"Можна зберігати не більше {MAX_STORED} пошуків. Видали зайві.")
        return

    await state.set_state(AddSearch.name)
    await state.update_data(url=url, domain=domain, params=params)
    await message.answer(
        "✍️ <b>Як назвати цей пошук?</b>\n"
        "Назва буде в кожному сповіщенні, наприклад «Nike куртки до 150».\n"
        "/cancel: скасувати"
    )


@router.message(AddSearch.name, F.text)
async def add_name(message: Message, state: FSMContext, acc) -> None:
    uid = message.from_user.id
    name = message.text.strip()
    error = await validate_name(uid, name)
    if error:
        await message.answer(f"❌ {error}")
        return

    data = await state.get_data()
    await state.clear()

    # Ліміт міг змінитися, поки юзер вигадував назву
    if await ctx.db.count_active(uid) >= acc["t_max"]:
        await message.answer("Ліміт активних пошуків вичерпано. Постав інший на паузу й спробуй ще раз.")
        return

    sid = await ctx.db.add_search(uid, data["url"], data["domain"], data["params"], name)
    if sid is None:
        await message.answer("Такий пошук уже є.")
        return

    wait = await message.answer("⏳ Зберігаю поточні оголошення, щоб не слати старе...")
    try:
        await ctx.monitor.seed(data["domain"], data["params"])
    except Exception:
        log.exception("Не вдалося зробити початковий знімок пошуку")
    try:
        await wait.delete()
    except TelegramBadRequest:
        pass

    await message.answer(
        f"✅ Пошук «{esc(name)}» додано. Напишу, щойно з'явиться нове оголошення.\n"
        "Додаткові фільтри (слова, ціна) можна налаштувати в картці нижче."
    )
    await send_card(message, uid, sid)


@router.message(Rename.name, F.text)
async def rename_name(message: Message, state: FSMContext) -> None:
    uid = message.from_user.id
    data = await state.get_data()
    sid = data["sid"]
    s = await ctx.db.get_search(sid, uid)
    if s is None:
        await state.clear()
        await message.answer("Пошук не знайдено.")
        return
    name = message.text.strip()
    error = await validate_name(uid, name, own_name=s["name"])
    if error:
        await message.answer(f"❌ {error}")
        return
    await ctx.db.rename_search(sid, uid, name)
    await state.clear()
    await send_card(message, uid, sid)


# ---------- додаткові фільтри ----------
@router.message(EditField.value, F.text)
async def edit_field_value(message: Message, state: FSMContext) -> None:
    uid = message.from_user.id
    data = await state.get_data()
    sid, field = data["sid"], data["field"]
    column = FIELD_INFO[field][0]
    text = message.text.strip()

    if text.startswith("/"):
        await message.answer("Спершу заверши введення або натисни /cancel.")
        return

    clear = text in ("-", "—")
    if field in ("inc", "exc"):
        value = "" if clear else ", ".join(parse_words(text))
        if len(value) > MAX_WORDS_LEN:
            await message.answer(f"❌ Занадто довго (максимум {MAX_WORDS_LEN} символів).")
            return
    else:
        if clear:
            value = None
        else:
            try:
                value = float(text.replace(",", ".").replace(" ", ""))
            except ValueError:
                await message.answer("❌ Надішли число, наприклад 150, або «-» щоб очистити.")
                return
            if value < 0:
                await message.answer("❌ Ціна не може бути від'ємною.")
                return

    await ctx.db.set_filter(sid, uid, column, value)
    await state.clear()
    await message.answer("✅ Збережено.")
    await send_card(message, uid, sid)


@router.callback_query(F.data.startswith("sf:"))
async def cb_filters_menu(call: CallbackQuery) -> None:
    sid = int(call.data.split(":")[1])
    s = await ctx.db.get_search(sid, call.from_user.id)
    if s is None:
        await call.answer("Пошук не знайдено", show_alert=True)
        return
    text = (
        f"{search_card_text(s)}\n\n"
        "🔎 <b>Додаткові фільтри</b> працюють поверх ссилки: бот сам відсіює оголошення, "
        "які не підходять."
    )
    await safe_edit(call.message, text, filters_menu_kb(sid))
    await call.answer()


@router.callback_query(F.data.startswith("fi:"))
async def cb_field_prompt(call: CallbackQuery, state: FSMContext) -> None:
    _, sid, field = call.data.split(":")
    sid = int(sid)
    if field not in FIELD_INFO or await ctx.db.get_search(sid, call.from_user.id) is None:
        await call.answer("Пошук не знайдено", show_alert=True)
        return
    await state.set_state(EditField.value)
    await state.update_data(sid=sid, field=field)
    await call.message.answer(f"{FIELD_INFO[field][1]}\n\n/cancel: скасувати")
    await call.answer()


@router.callback_query(F.data.startswith("fx:"))
async def cb_clear_filters(call: CallbackQuery) -> None:
    sid = int(call.data.split(":")[1])
    if not await ctx.db.clear_filters(sid, call.from_user.id):
        await call.answer("Пошук не знайдено", show_alert=True)
        return
    await edit_card(call.message, call.from_user.id, sid)
    await call.answer("Фільтри скинуто")


@router.callback_query(F.data.startswith("sb:"))
async def cb_back(call: CallbackQuery) -> None:
    await edit_card(call.message, call.from_user.id, int(call.data.split(":")[1]))
    await call.answer()


# ---------- пауза / запуск / назва / видалення ----------
@router.callback_query(F.data.startswith("sp:"))
async def cb_pause(call: CallbackQuery) -> None:
    parts = call.data.split(":")
    sid, from_list = int(parts[1]), len(parts) > 2
    uid = call.from_user.id
    if not await ctx.db.set_active(sid, uid, False):
        await call.answer("Пошук не знайдено", show_alert=True)
        return
    await call.answer("⏸ Пошук призупинено")
    if from_list:
        await edit_card(call.message, uid, sid)
    else:
        # кнопка під сповіщенням: прибираємо «Пауза», лишаємо ссилку на оголошення
        markup = call.message.reply_markup
        if markup and markup.inline_keyboard:
            try:
                await call.message.edit_reply_markup(
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[markup.inline_keyboard[0]])
                )
            except TelegramBadRequest:
                pass


@router.callback_query(F.data.startswith("sr:"))
async def cb_resume(call: CallbackQuery, acc) -> None:
    sid = int(call.data.split(":")[1])
    uid = call.from_user.id
    s = await ctx.db.get_search(sid, uid)
    if s is None:
        await call.answer("Пошук не знайдено", show_alert=True)
        return
    if await ctx.db.count_active(uid) >= acc["t_max"]:
        await call.answer(
            f"Ліміт активних пошуків ({acc['t_max']}) за тарифом «{acc['t_title']}». "
            "Постав інший на паузу або подивись «💳 Тариф».",
            show_alert=True,
        )
        return
    await ctx.db.set_active(sid, uid, True)
    await edit_card(call.message, uid, sid)
    await call.answer("▶️ Увімкнено")


@router.callback_query(F.data.startswith("rn:"))
async def cb_rename(call: CallbackQuery, state: FSMContext) -> None:
    sid = int(call.data.split(":")[1])
    s = await ctx.db.get_search(sid, call.from_user.id)
    if s is None:
        await call.answer("Пошук не знайдено", show_alert=True)
        return
    await state.set_state(Rename.name)
    await state.update_data(sid=sid)
    await call.message.answer(f"✏️ Нова назва для «{esc(s['name'])}»? До {MAX_NAME} символів.\n/cancel: скасувати")
    await call.answer()


@router.callback_query(F.data.startswith("dl:"))
async def cb_delete_ask(call: CallbackQuery) -> None:
    sid = int(call.data.split(":")[1])
    s = await ctx.db.get_search(sid, call.from_user.id)
    if s is None:
        await call.answer("Пошук не знайдено", show_alert=True)
        return
    kb = InlineKeyboardBuilder()
    kb.button(text="🗑 Так, видалити", callback_data=f"dy:{sid}")
    kb.button(text="Скасувати", callback_data=f"sb:{sid}")
    kb.adjust(2)
    await safe_edit(call.message, f"Видалити пошук «{esc(s['name'])}»?", kb.as_markup())
    await call.answer()


@router.callback_query(F.data.startswith("dy:"))
async def cb_delete_confirm(call: CallbackQuery) -> None:
    sid = int(call.data.split(":")[1])
    removed = await ctx.db.remove_search(sid, call.from_user.id)
    await safe_edit(call.message, "🗑 Пошук видалено." if removed else "Пошук уже видалено.")
    await call.answer()


# ---------- стан ----------
@router.message(Command("status"))
async def cmd_status(message: Message, state: FSMContext, acc, is_admin: bool) -> None:
    await state.clear()
    uid = message.from_user.id
    searches = await ctx.db.list_searches(uid)
    active = sum(1 for s in searches if s["active"])

    lines = [
        "📊 <b>Стан</b>",
        f"Тариф: {esc(acc['t_title'])} · перевірка кожні {acc['t_interval']:g} с",
        f"Активних пошуків: {active} з {acc['t_max']}",
    ]
    now = time.time()
    for s in searches:
        lines.append(f"\n🔖 <b>{esc(s['name'])}</b>")
        if not s["active"]:
            lines.append("⏸ на паузі")
            continue
        st = ctx.monitor.status_of(s["domain"], s["params"])
        mode = "швидкий" if to_api_params(s["params"]) is not None else "через сторінку"
        if st.fail_since is not None:
            state_text = f"⚠️ помилка: {esc(st.last_error[:80])} (вже {fmt_ago(now - st.fail_since)})"
        elif st.last_ok is None:
            state_text = "⏳ ще не перевірявся"
        else:
            state_text = f"✅ перевірено {fmt_ago(now - st.last_ok)} тому"
        lines.append(f"{state_text} · режим: {mode}")

    if is_admin:
        lines.append("\n" + await admin_stats_text())
    await message.answer("\n".join(lines))


# ---------- усе інше (останній обробник у цьому роутері) ----------
@router.message(StateFilter(None))
async def fallback(message: Message) -> None:
    await message.answer("Не зрозумів. Надішли ссилку Vinted або скористайся меню нижче.")
