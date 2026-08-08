from ..db.database import session_scope
from ..db.models import ActionLog


async def log(user_id: int | None, action: str, details: str = "") -> None:
    """Запись значимого действия в журнал."""
    try:
        async with session_scope() as session:
            session.add(ActionLog(user_id=user_id, action=action, details=details))
    except Exception:
        # журнал не должен ломать основной поток
        pass
