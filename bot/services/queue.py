from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import DescriptionTemplate, HashtagSet, QueueItem, UserSettings
from ..tiktok.base import TikTokProvider
from . import publishing, safety
from . import error_log


async def process_due(session: AsyncSession, provider: TikTokProvider) -> list[tuple[int, str, str]]:
    """Выполнение наступивших элементов очереди. Возвращает уведомления."""
    notes: list[tuple[int, str, str]] = []
    now = datetime.now()
    items = (
        await session.execute(
            select(QueueItem).where(
                QueueItem.status == "pending",
                (QueueItem.scheduled_at == None) | (QueueItem.scheduled_at <= now),  # noqa: E711
            )
        )
    ).scalars().all()

    for item in items:
        st = await session.get(UserSettings, item.user_id) or UserSettings(user_id=item.user_id)
        account, video = item.account, item.video
        if account is None or video is None:
            item.status = "failed"
            continue

        ok, reason = await safety.can_publish(session, account, st)
        if not ok:
            # переносим на 2 часа вперёд
            item.scheduled_at = now + timedelta(hours=2)
            notes.append((item.user_id, "cycles", f"ℹ️ Очередь: пропуск @{account.username} ({reason})"))
            continue

        description = ""
        if item.template_id:
            template = await session.get(DescriptionTemplate, item.template_id)
            if template:
                description = publishing.render_template(template.text)
        hashtags = ""
        if item.hashtag_set_id:
            tag_set = await session.get(HashtagSet, item.hashtag_set_id)
            if tag_set:
                hashtags = tag_set.hashtags

        try:
            await publishing.execute_publish(
                session, provider, account, video, st,
                description=description, hashtags=hashtags, queue_id=item.id,
            )
            item.status = "done"
            notes.append((item.user_id, "success", f"📥 Очередь: видео опубликовано на @{account.username}"))
        except Exception as exc:
            item.status = "failed"
            notes.append((item.user_id, "errors", f"❌ Очередь: ошибка публикации на @{account.username}: {exc}"))
            await error_log.log_error(
                item.user_id, "queue", str(exc),
                account_id=account.id, video_id=video.id, context=f"очередь #{item.id}",
            )
    return notes
