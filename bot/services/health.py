from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import Account, AccountEvent, HealthRecord, Publication
from ..utils import clamp

# веса составляющих показателя здоровья
WEIGHTS = {"quality": 0.35, "activity": 0.25, "frequency": 0.20, "restrictions": 0.20}

WEAK_STATUSES = {"warning", "limited", "shadow", "banned"}

COMPONENT_LABELS = {
    "activity": "активность",
    "frequency": "частота публикаций",
    "quality": "качество видео",
    "restrictions": "ограничения",
}


async def compute_components(session: AsyncSession, account: Account) -> dict[str, int]:
    """Расчёт составляющих здоровья аккаунта (каждая 0-100)."""
    now = datetime.now()

    # --- активность: свежесть публикаций и вовлечённость
    days_alive = max((now - account.added_at).days, 1)
    if account.last_publish_at:
        idle_days = max((now - account.last_publish_at).days, 0)
        activity = clamp(100 - idle_days * 8 + min(account.followers / 5000, 15))
    else:
        activity = clamp(70 - days_alive * 2)

    # --- частота публикаций: темп за 7 дней относительно безопасного лимита
    week_ago = now - timedelta(days=7)
    recent = await session.scalar(
        select(func.count(Publication.id)).where(
            Publication.account_id == account.id,
            Publication.status == "published",
            Publication.published_at >= week_ago,
        )
    )
    recent = recent or 0
    safe_weekly = 3 * 7 * 0.8  # ориентир безопасного темпа
    frequency = clamp(min(recent / max(safe_weekly, 1), 1.2) * 85)
    if recent == 0 and account.total_videos > 0:
        frequency = 45

    # --- качество последних видео: вовлечённость и просмотры
    engagement = account.avg_engagement or 0.0
    views_factor = min((account.avg_views or 0) / 50_000, 1.0)
    quality = clamp(engagement * 8 + views_factor * 35 + (20 if recent > 0 else 5))

    # --- признаки ограничений: штраф за активные события и статус
    active_events = await session.scalar(
        select(func.count(AccountEvent.id)).where(
            AccountEvent.account_id == account.id,
            AccountEvent.resolved == False,  # noqa: E712
            AccountEvent.kind.in_(["warning", "restriction"]),
        )
    )
    active_events = active_events or 0
    restrictions = clamp(100 - active_events * 25)
    if account.status in WEAK_STATUSES:
        restrictions = clamp(restrictions - 30)
    if account.status == "banned":
        restrictions = 0

    return {
        "activity": activity,
        "frequency": frequency,
        "quality": quality,
        "restrictions": restrictions,
    }


def score_from_components(components: dict[str, int]) -> int:
    total = sum(components[key] * weight for key, weight in WEIGHTS.items())
    return clamp(total)


def _build_reason(old_record: HealthRecord | None, new_score: int, components: dict[str, int]) -> str:
    """Пояснение, почему изменился Health Score."""
    if old_record is None:
        return "Первичный расчёт после добавления аккаунта"
    old_components = {
        "activity": old_record.c_activity,
        "frequency": old_record.c_frequency,
        "quality": old_record.c_quality,
        "restrictions": old_record.c_restrictions,
    }
    changes = [
        f"{COMPONENT_LABELS[key]} {components[key] - old:+d}"
        for key, old in old_components.items()
        if abs(components[key] - old) >= 5
    ]
    if not changes:
        return "" if new_score == old_record.score else "Незначительные колебания компонентов"
    direction = "рост" if new_score > old_record.score else ("снижение" if new_score < old_record.score else "изменение")
    return f"{direction.capitalize()} за счёт: {', '.join(changes)}"


async def recalc_account(session: AsyncSession, account: Account) -> tuple[int, int, dict[str, int]]:
    """Пересчёт здоровья: возвращает (старое, новое, компоненты) и пишет историю с причиной."""
    old = account.health
    previous = (
        await session.execute(
            select(HealthRecord)
            .where(HealthRecord.account_id == account.id)
            .order_by(HealthRecord.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    components = await compute_components(session, account)
    new = score_from_components(components)
    account.health = new
    session.add(
        HealthRecord(
            account_id=account.id,
            score=new,
            c_activity=components["activity"],
            c_frequency=components["frequency"],
            c_quality=components["quality"],
            c_restrictions=components["restrictions"],
            reason=_build_reason(previous, new, components),
        )
    )
    return old, new, components


async def last_components(session: AsyncSession, account_id: int) -> dict[str, int] | None:
    record = (
        await session.execute(
            select(HealthRecord)
            .where(HealthRecord.account_id == account_id)
            .order_by(HealthRecord.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if record is None:
        return None
    return {
        "activity": record.c_activity,
        "frequency": record.c_frequency,
        "quality": record.c_quality,
        "restrictions": record.c_restrictions,
    }


def active_warnings_count_query(account_id: int):
    return select(func.count(AccountEvent.id)).where(
        AccountEvent.account_id == account_id,
        AccountEvent.resolved == False,  # noqa: E712
        AccountEvent.kind.in_(["warning", "restriction"]),
    )
