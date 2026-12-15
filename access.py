"""Контроль доступу: заявки, блокування, закрита реєстрація."""
import logging

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from ctx import ctx

log = logging.getLogger(__name__)

TEXT_PENDING = "⏳ Заявку надіслано адміністратору. Я напишу, щойно доступ відкриють."
TEXT_BLOCKED = "🚫 Доступ закрито. Якщо це помилка, зверніться до адміністратора."
TEXT_CLOSED = "🔒 Реєстрація тимчасово закрита."


class AccessMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = event.from_user
        if user is None or user.is_bot:
            return None

        uid = user.id
        is_admin = uid in ctx.admin_ids
        acc = await ctx.db.get_account(uid)

        if acc is None:
            if is_admin:
                await ctx.db.ensure_admin(uid)
            else:
                mode = await ctx.db.get_setting("registration", "approval")
                if mode == "closed":
                    await self._deny(event, TEXT_CLOSED)
                    return None
                status = "active" if mode == "open" else "pending"
                await ctx.db.create_account(uid, user.username, user.full_name, status)
                if status == "pending":
                    await self._announce_request(user)
            acc = await ctx.db.get_account(uid)
        elif (acc["username"] or "") != (user.username or "") or (acc["full_name"] or "") != (user.full_name or ""):
            await ctx.db.update_profile(uid, user.username, user.full_name)

        if acc["status"] == "pending":
            await self._deny(event, TEXT_PENDING)
            return None
        if acc["status"] == "blocked":
            await self._deny(event, TEXT_BLOCKED)
            return None

        data["acc"] = acc
        data["is_admin"] = is_admin
        return await handler(event, data)

    async def _deny(self, event, text: str) -> None:
        try:
            if isinstance(event, CallbackQuery):
                await event.answer(text, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(text)
        except Exception:
            log.exception("Не вдалося відповісти користувачу без доступу")

    async def _announce_request(self, user) -> None:
        name = user.full_name or "—"
        tag = f" (@{user.username})" if user.username else ""
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Прийняти", callback_data=f"a:ap:{user.id}"),
            InlineKeyboardButton(text="❌ Відхилити", callback_data=f"a:rj:{user.id}"),
        ]])
        from ui import esc  # локальний імпорт, щоб не було циклу
        await ctx.notify_admins(
            f"📥 <b>Нова заявка на доступ</b>\n{esc(name)}{esc(tag)}\nID: <code>{user.id}</code>",
            kb,
        )
