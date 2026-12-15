"""Access control: requests, blocking, closed registration."""
import logging

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from ctx import ctx
from i18n import detect_lang, t

log = logging.getLogger(__name__)


class AccessMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = event.from_user
        if user is None or user.is_bot:
            return None

        uid = user.id
        is_admin = uid in ctx.admin_ids
        guess = detect_lang(user.language_code)
        acc = await ctx.db.get_account(uid)

        if acc is None:
            if is_admin:
                await ctx.db.ensure_admin(uid)
            else:
                mode = await ctx.db.get_setting("registration", "approval")
                if mode == "closed":
                    await self._deny(event, t(guess, "access_closed"))
                    return None
                status = "active" if mode == "open" else "pending"
                await ctx.db.create_account(uid, user.username, user.full_name, status, lang=guess)
                ctx.langs[uid] = guess
                if status == "pending":
                    await self._announce_request(user)
            acc = await ctx.db.get_account(uid)
        elif (acc["username"] or "") != (user.username or "") or (acc["full_name"] or "") != (user.full_name or ""):
            await ctx.db.update_profile(uid, user.username, user.full_name)

        # Language: chosen by the user, otherwise guessed from the Telegram client language (and remembered)
        lang = acc["lang"] or ctx.langs.get(uid, "")
        if not lang:
            lang = guess
            await ctx.db.set_lang(uid, lang)
        ctx.langs[uid] = lang

        if acc["status"] == "pending":
            await self._deny(event, t(lang, "access_pending"))
            return None
        if acc["status"] == "blocked":
            await self._deny(event, t(lang, "access_blocked"))
            return None

        data["acc"] = acc
        data["is_admin"] = is_admin
        data["lang"] = lang
        return await handler(event, data)

    async def _deny(self, event, text: str) -> None:
        try:
            if isinstance(event, CallbackQuery):
                await event.answer(text, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(text)
        except Exception:
            log.exception("Could not reply to a user without access")

    async def _announce_request(self, user) -> None:
        from ui import esc  # local import to avoid a circular import

        name = user.full_name or "—"
        tag = f" (@{user.username})" if user.username else ""

        def make(lang: str):
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=t(lang, "btn_accept"), callback_data=f"a:ap:{user.id}"),
                InlineKeyboardButton(text=t(lang, "btn_reject"), callback_data=f"a:rj:{user.id}"),
            ]])
            return t(lang, "req_new", name=esc(name), tag=esc(tag), uid=user.id), kb

        await ctx.notify_admins(make)
