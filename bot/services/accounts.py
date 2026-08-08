from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import Account, AccountEvent, CycleAccount, Publication, QueueItem
from ..tiktok.base import TikTokProvider
from . import health


async def refresh_account(session: AsyncSession, provider: TikTokProvider, account: Account) -> list[str]:
    """Обновление данных аккаунта: профиль, ограничения, здоровье.

    Возвращает список сообщений о новых событиях (предупреждения и т.п.).
    """
    notes: list[str] = []

    profile = await provider.fetch_profile(account.username)
    # профиль только дополняет известные данные: пустые значения не затирают накопленные
    if profile.followers:
        account.followers = profile.followers
    if profile.region and profile.region != "—":
        account.region = profile.region
    if profile.total_videos:
        account.total_videos = max(account.total_videos, profile.total_videos)
    if profile.avg_views:
        account.avg_views = profile.avg_views
    if profile.avg_engagement:
        account.avg_engagement = profile.avg_engagement
    if profile.last_publish_at and (account.last_publish_at is None or profile.last_publish_at > account.last_publish_at):
        account.last_publish_at = profile.last_publish_at

    restriction = await provider.check_restrictions(account.username)
    if restriction.status != "ok":
        # фиксируем, только если статус ухудшился
        if account.status == "active" or restriction.status in ("limited", "shadow", "banned"):
            account.status = restriction.status
            session.add(
                AccountEvent(
                    account_id=account.id,
                    kind="restriction" if restriction.status in ("limited", "shadow", "banned") else "warning",
                    text=restriction.message or f"Статус: {restriction.status}",
                )
            )
            notes.append(restriction.message or f"Обнаружены ограничения: {restriction.status}")
    else:
        # статус нормализовался
        if account.status in ("warning", "limited", "verification"):
            account.status = "active"
            for event in (
                await session.execute(
                    select(AccountEvent).where(
                        AccountEvent.account_id == account.id, AccountEvent.resolved == False  # noqa: E712
                    )
                )
            ).scalars():
                event.resolved = True
            notes.append("Ограничения сняты, аккаунт снова активен")

    await health.recalc_account(session, account)
    return notes


async def delete_account(session: AsyncSession, account_id: int) -> None:
    """Удаляет аккаунт и все связанные данные."""
    account = await session.get(Account, account_id)
    if account is None:
        return

    pub_ids = (
        await session.execute(select(Publication.id).where(Publication.account_id == account_id))
    ).scalars().all()
    if pub_ids:
        from ..db.models import MetricPoint

        await session.execute(MetricPoint.__table__.delete().where(MetricPoint.publication_id.in_(pub_ids)))
        await session.execute(Publication.__table__.delete().where(Publication.id.in_(pub_ids)))

    await session.execute(QueueItem.__table__.delete().where(QueueItem.account_id == account_id))
    await session.execute(CycleAccount.__table__.delete().where(CycleAccount.account_id == account_id))
    await session.execute(AccountEvent.__table__.delete().where(AccountEvent.account_id == account_id))
    from ..db.models import HealthRecord

    await session.execute(HealthRecord.__table__.delete().where(HealthRecord.account_id == account_id))
    await session.delete(account)


def set_recovery_mode(session: AsyncSession, account: Account, enabled: bool) -> None:
    account.recovery_mode = enabled
    session.add(
        AccountEvent(
            account_id=account.id,
            kind="recovery",
            text="Режим восстановления включён" if enabled else "Режим восстановления выключен",
        )
    )


async def last_publications(session: AsyncSession, account_id: int, limit: int = 5) -> list[Publication]:
    return list(
        (
            await session.execute(
                select(Publication)
                .where(Publication.account_id == account_id, Publication.status == "published")
                .order_by(Publication.id.desc())
                .limit(limit)
            )
        ).scalars()
    )


def account_avg_views(pubs: list[Publication]) -> float:
    published = [p.views for p in pubs if p.views]
    return sum(published) / len(published) if published else 0.0


def account_avg_engagement(pubs: list[Publication]) -> float:
    values = [
        (p.likes + p.comments + p.shares) / p.views * 100
        for p in pubs
        if p.views
    ]
    return sum(values) / len(values) if values else 0.0


def format_history_line(pub: Publication) -> str:
    when = pub.published_at.strftime("%d.%m %H:%M") if pub.published_at else "—"
    return f"• {when} — 👁 {pub.views} ❤️ {pub.likes} 💬 {pub.comments}"
