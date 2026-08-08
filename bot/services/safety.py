from __future__ import annotations

import random
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import Account, Publication, UserSettings


def apply_jitter(dt: datetime, jitter_minutes: int) -> datetime:
    """Случайный разброс времени в пределах 0..jitter_minutes."""
    if jitter_minutes <= 0:
        return dt
    return dt + timedelta(minutes=random.uniform(0, jitter_minutes))


async def posts_today(session: AsyncSession, account_id: int) -> int:
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return await session.scalar(
        select(func.count(Publication.id)).where(
            Publication.account_id == account_id,
            Publication.published_at >= midnight,
        )
    ) or 0


async def can_publish(session: AsyncSession, account: Account, st: UserSettings) -> tuple[bool, str]:
    """Проверка лимитов безопасной частоты перед публикацией."""
    if account.status == "banned":
        return False, "Аккаунт заблокирован"
    if account.status in ("limited", "shadow"):
        return False, "Аккаунт под ограничениями — публикация отложена"
    if await posts_today(session, account.id) >= st.max_posts_per_day:
        return False, f"Достигнут дневной лимит {st.max_posts_per_day} публикаций"
    last = await session.scalar(
        select(func.max(Publication.published_at)).where(Publication.account_id == account.id)
    )
    if last and datetime.now() - last < timedelta(hours=st.min_interval_hours):
        return False, f"Слишком малый интервал (минимум {st.min_interval_hours:g} ч)"
    return True, ""


def safe_limits_text(st: UserSettings, recovery: bool = False) -> str:
    """Актуальные лимиты безопасной частоты публикаций."""
    per_day = st.max_posts_per_day // 2 if recovery else st.max_posts_per_day
    interval = st.min_interval_hours * 2 if recovery else st.min_interval_hours
    return (
        f"📏 Не более {max(per_day, 1)} публикаций в день\n"
        f"⏳ Интервал не менее {interval:g} часов\n"
        f"🎲 Разброс времени: до {st.jitter_minutes} минут"
    )


def pick_next_times(times_of_day: str, after: datetime, jitter_minutes: int) -> datetime | None:
    """Ближайшее разрешённое время из списка 'HH:MM'."""
    candidates: list[datetime] = []
    for part in times_of_day.split(","):
        part = part.strip()
        if not part or ":" not in part:
            continue
        try:
            hh, mm = part.split(":")
            t = after.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
        except ValueError:
            continue
        if t <= after:
            t += timedelta(days=1)
        candidates.append(t)
    if not candidates:
        return None
    return apply_jitter(min(candidates), jitter_minutes)
