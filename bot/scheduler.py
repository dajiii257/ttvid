from __future__ import annotations

import logging
from datetime import datetime

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from .config import settings
from .db.database import session_scope
from .db.models import Account, Cycle, Publication, UserSettings
from .services import cycles as cycles_service
from .services import error_log
from .services import health as health_service
from .services import metrics as metrics_service
from .services import notifier, publishing, queue as queue_service, stats as stats_service
from .tiktok.factory import get_provider
from .utils import esc

logger = logging.getLogger(__name__)

scheduler = AsyncIOScheduler()
_bot: Bot | None = None
provider = get_provider()


# ------------------------------------------------------------------ задачи

async def _send_notes(notes: list[tuple[int, str, str]]) -> None:
    if _bot is None:
        return
    for user_id, kind, text in notes:
        await notifier.notify(_bot, user_id, kind, text)


async def _publish_scheduled() -> list[tuple[int, str, str]]:
    """Ручные публикации, запланированные на конкретное время."""
    notes: list[tuple[int, str, str]] = []
    now = datetime.now()
    async with session_scope() as session:
        pubs = (
            await session.execute(
                select(Publication).where(Publication.status == "scheduled", Publication.scheduled_at <= now)
            )
        ).scalars().all()
        for pub in pubs:
            account = pub.account
            video = pub.video
            if account is None or video is None:
                pub.status = "failed"
                continue
            st = await session.get(UserSettings, account.user_id) or UserSettings(user_id=account.user_id)
            try:
                result = await provider.publish_video(
                    account.username,
                    video.source,
                    {
                        "description": pub.description,
                        "hashtags": pub.hashtags,
                        "sound": pub.sound,
                        "allow_comments": pub.allow_comments,
                        "allow_duet": pub.allow_duet,
                        "allow_stitch": pub.allow_stitch,
                    },
                )
                pub.status = "published"
                pub.published_at = datetime.now()
                pub.external_id = result.external_id
                publishing.schedule_metric_points(session, pub, st.offsets())
                account.last_publish_at = pub.published_at
                account.total_videos += 1
                video.times_used += 1
                notes.append((account.user_id, "success", f"✅ Отложенная публикация вышла на @{esc(account.username)}"))
            except Exception as exc:
                pub.status = "failed"
                notes.append((account.user_id, "errors", f"❌ Отложенная публикация на @{esc(account.username)} не удалась: {exc}"))
                await error_log.log_error(
                    account.user_id, "publish", str(exc),
                    account_id=account.id, video_id=video.id if video else None,
                    context="отложенная публикация",
                )
    return notes


async def cycles_tick() -> None:
    """Главный тик: отложенные публикации, очередь и активные циклы."""
    try:
        notes = await _publish_scheduled()

        async with session_scope() as session:
            notes.extend(await queue_service.process_due(session, provider))

        now = datetime.now()
        async with session_scope() as session:
            due_cycles = (
                await session.execute(
                    select(Cycle).where(Cycle.status == "active", Cycle.next_due_at <= now)
                )
            ).scalars().all()
            for cycle in due_cycles:
                notes.extend(await cycles_service.process_cycle(session, provider, cycle))

        await _send_notes(notes)
    except Exception:
        logger.exception("cycles_tick failed")


async def metrics_tick() -> None:
    """Сбор первичных метрик через заданные промежутки."""
    try:
        async with session_scope() as session:
            notes = await metrics_service.collect_due(session, provider)
        await _send_notes(notes)
    except Exception:
        logger.exception("metrics_tick failed")


async def health_tick() -> None:
    """Пересчёт здоровья аккаунтов и контроль режима восстановления."""
    if _bot is None:
        return
    try:
        async with session_scope() as session:
            accounts = (await session.execute(select(Account))).scalars().all()
            for account in accounts:
                old, new, _ = await health_service.recalc_account(session, account)
                delta = new - old
                if abs(delta) >= 10:
                    await notifier.notify(
                        _bot,
                        account.user_id,
                        "health",
                        f"💚 Здоровье @{esc(account.username)} изменилось: {old} → {new}",
                    )
                if new < 40 and not account.recovery_mode:
                    await notifier.notify(
                        _bot,
                        account.user_id,
                        "health",
                        f"⚠️ Здоровье @{esc(account.username)} опустилось до {new}/100. "
                        f"Рекомендуем включить режим восстановления в карточке аккаунта.",
                    )
    except Exception:
        logger.exception("health_tick failed")


async def _digest(hours: int) -> None:
    if _bot is None:
        return
    for user_id in settings.admin_ids:
        try:
            async with session_scope() as session:
                text = await stats_service.digest(session, user_id, hours)
            await notifier.notify(_bot, user_id, "reports", text)
        except Exception:
            logger.exception("digest failed for %s", user_id)


async def daily_digest() -> None:
    await _digest(24)


async def weekly_digest() -> None:
    await _digest(24 * 7)


# ------------------------------------------------------------------- запуск

def start_scheduler(bot: Bot) -> None:
    global _bot
    _bot = bot

    scheduler.add_job(cycles_tick, "interval", minutes=1, id="cycles_tick", max_instances=1, coalesce=True)
    scheduler.add_job(metrics_tick, "interval", minutes=15, id="metrics_tick", max_instances=1, coalesce=True)
    scheduler.add_job(health_tick, "interval", hours=6, id="health_tick", max_instances=1, coalesce=True)
    scheduler.add_job(daily_digest, "cron", hour=9, minute=0, id="daily_digest")
    scheduler.add_job(weekly_digest, "cron", day_of_week="mon", hour=9, minute=5, id="weekly_digest")
    scheduler.start()
    logger.info("Scheduler started")
