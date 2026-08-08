from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import Combo, MetricPoint, Publication
from ..tiktok.base import TikTokProvider

DEVIATION_FACTOR = 0.5  # просадка ниже 50% среднего — заметное отклонение


async def _account_average(session: AsyncSession, account_id: int, exclude_pub_id: int) -> float:
    """Средние просмотры последних публикаций аккаунта (кроме текущей)."""
    values = (
        await session.execute(
            select(Publication.views).where(
                Publication.account_id == account_id,
                Publication.status == "published",
                Publication.id != exclude_pub_id,
                Publication.views > 0,
            )
        )
    ).scalars().all()
    return sum(values) / len(values) if values else 0.0


async def _update_combo(session: AsyncSession, publication: Publication, good: bool) -> None:
    if not publication.hashtags:
        return
    account = publication.account
    if account is None:
        return
    combos = (
        await session.execute(select(Combo).where(Combo.user_id == account.user_id))
    ).scalars()
    for combo in combos:
        if combo.hashtags and combo.hashtags.strip() == publication.hashtags.strip():
            combo.uses += 1
            if good:
                combo.wins += 1


async def collect_due(session: AsyncSession, provider: TikTokProvider) -> list[tuple[int, str, str]]:
    """Сбор наступивших снимков метрик. Возвращает (user_id, вид, текст) уведомления."""
    notes: list[tuple[int, str, str]] = []
    now = datetime.now()
    points = (
        await session.execute(
            select(MetricPoint)
            .where(MetricPoint.collected == False, MetricPoint.due_at <= now)  # noqa: E712
            .limit(20)
        )
    ).scalars().all()

    for point in points:
        publication = await session.get(Publication, point.publication_id)
        if publication is None or publication.status != "published":
            point.collected = True
            continue
        age_hours = (now - (publication.published_at or now)).total_seconds() / 3600
        metrics = await provider.fetch_video_metrics(publication.external_id, age_hours)

        point.collected = True
        point.views, point.likes, point.comments, point.shares = (
            metrics.views, metrics.likes, metrics.comments, metrics.shares,
        )
        publication.views, publication.likes, publication.comments, publication.shares = (
            metrics.views, metrics.likes, metrics.comments, metrics.shares,
        )

        account = publication.account
        if account is None:
            continue

        if point.offset_hours >= 24:
            average = await _account_average(session, account.id, publication.id)
            if average > 0:
                if metrics.views < average * DEVIATION_FACTOR:
                    notes.append(
                        (
                            account.user_id,
                            "reports",
                            f"📉 Видео на @{account.username} просело: {metrics.views} просмотров "
                            f"при среднем {int(average)} (T+{point.offset_hours}ч)",
                        )
                    )
                    await _update_combo(session, publication, good=False)
                elif metrics.views > average * 1.5:
                    notes.append(
                        (
                            account.user_id,
                            "reports",
                            f"🚀 Видео на @{account.username} идёт лучше среднего: {metrics.views} "
                            f"просмотров против {int(average)} (T+{point.offset_hours}ч)",
                        )
                    )
                    await _update_combo(session, publication, good=True)
    return notes
