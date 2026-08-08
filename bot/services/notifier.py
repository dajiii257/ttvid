from __future__ import annotations

import logging

from aiogram import Bot

from ..db.database import session_scope
from ..db.models import UserSettings

logger = logging.getLogger(__name__)

# вид события -> поле настроек
TOGGLES = {
    "success": "notify_success",
    "errors": "notify_errors",
    "health": "notify_health",
    "restrictions": "notify_restrictions",
    "cycles": "notify_cycles",
    "reports": "notify_reports",
}

TOGGLE_LABELS = {
    "success": "✅ Успешные публикации",
    "errors": "❗ Ошибки",
    "health": "💚 Изменения здоровья",
    "restrictions": "🚨 Признаки ограничений",
    "cycles": "🔁 События циклов",
    "reports": "📊 Отчёты и дайджесты",
}

# Уровень подробности: какие категории вообще проходят
LEVEL_KINDS = {
    "critical": {"errors"},
    "brief": {"errors", "success", "restrictions"},
    "detailed": None,  # пропускаем всё, решают переключатели
}

LEVEL_LABELS = {
    "brief": "🔕 Краткие",
    "detailed": "🔔 Подробные",
    "critical": "🚨 Только критические",
}


async def notify(bot: Bot, user_id: int, kind: str, text: str) -> None:
    """Отправка уведомления с учётом уровня подробности и переключателей."""
    try:
        async with session_scope() as session:
            st = await session.get(UserSettings, user_id)
            if st is not None:
                allowed = LEVEL_KINDS.get(st.notify_level)
                if allowed is not None and kind not in allowed:
                    return
                field = TOGGLES.get(kind)
                if field and not getattr(st, field):
                    return
    except Exception:
        pass
    try:
        await bot.send_message(user_id, text, disable_web_page_preview=True)
    except Exception as exc:  # пользователь мог заблоки бота
        logger.warning("notify failed for %s: %s", user_id, exc)
