"""Спільний контекст: об'єкти, які створюються при старті й потрібні в різних модулях."""
import logging

log = logging.getLogger(__name__)


class Ctx:
    bot = None
    db = None
    monitor = None
    tz = None
    admin_ids: set[int] = set()

    async def tell(self, user_id: int, text: str, reply_markup=None) -> bool:
        try:
            await self.bot.send_message(user_id, text, reply_markup=reply_markup)
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("Не вдалося написати %s: %s", user_id, e)
            return False

    async def notify_admins(self, text: str, reply_markup=None) -> None:
        for admin_id in self.admin_ids:
            await self.tell(admin_id, text, reply_markup)


ctx = Ctx()
