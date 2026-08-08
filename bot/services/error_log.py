"""Журнал ошибок: кто/что/когда, с привязкой к аккаунту и видео."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.database import session_scope
from ..db.models import ErrorLog


async def log_error(
    user_id: int | None,
    error_type: str,
    message: str,
    *,
    account_id: int | None = None,
    video_id: int | None = None,
    critical: bool = False,
    context: str = "",
) -> None:
    """Запись ошибки. Не должна ломать основной поток."""
    try:
        async with session_scope() as session:
            session.add(
                ErrorLog(
                    user_id=user_id,
                    error_type=error_type,
                    message=str(message)[:2000],
                    account_id=account_id,
                    video_id=video_id,
                    critical=critical,
                    context=context[:500],
                )
            )
    except Exception:
        pass


async def recent(
    session: AsyncSession,
    user_id: int | None = None,
    limit: int = 20,
    error_type: str | None = None,
) -> list[ErrorLog]:
    query = select(ErrorLog).order_by(ErrorLog.id.desc()).limit(limit)
    if error_type:
        query = query.where(ErrorLog.error_type == error_type)
    if user_id is not None:
        query = query.where(ErrorLog.user_id == user_id)
    return list((await session.execute(query)).scalars())
