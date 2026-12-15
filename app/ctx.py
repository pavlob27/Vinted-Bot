"""Shared context: objects created at startup and used across modules."""
import logging

from i18n import DEFAULT_LANG

log = logging.getLogger(__name__)


class Ctx:
    bot = None
    db = None
    monitor = None
    tz = None
    admin_ids: set[int] = set()
    langs: dict[int, str] = {}   # user_id -> language code (cache; the source of truth is the database)

    def lang(self, user_id: int) -> str:
        """Interface language of a user (used where the handler has no `lang` argument, e.g. in the monitor)."""
        return self.langs.get(user_id) or DEFAULT_LANG

    async def tell(self, user_id: int, text: str, reply_markup=None) -> bool:
        try:
            await self.bot.send_message(user_id, text, reply_markup=reply_markup)
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("Could not write to %s: %s", user_id, e)
            return False

    async def notify_admins(self, make) -> None:
        """make(lang) -> (text, reply_markup): every admin gets the message in their own language."""
        for admin_id in self.admin_ids:
            text, markup = make(self.lang(admin_id))
            await self.tell(admin_id, text, markup)


ctx = Ctx()
