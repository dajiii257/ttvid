from __future__ import annotations

import random
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import (
    Account,
    Combo,
    HashtagSet,
    MetricPoint,
    Publication,
    UserSettings,
    VideoAsset,
)
from ..tiktok.base import TikTokProvider

DEFAULT_HASHTAGS = "#рек #recommendations #fyp #viral"

DESC_HOOKS = [
    "Смотри до конца — дальше самое интересное 🔥",
    "Такое нельзя пропустить 👀",
    "Мало кто знает этот приём…",
]


def video_analysis(duration: int) -> str:
    """Анализ видео перед публикацией: подсказки по хронометражу и структуре."""
    lines = ["🔍 <b>Анализ видео перед публикацией</b>", ""]
    if duration <= 0:
        lines.append("⏱ Длительность не определена.")
    else:
        lines.append(f"⏱ Длительность: {duration} сек.")
        if duration < 7:
            lines.append("⚠️ Очень короткое видео — алгоритм может не успеть его «понять».")
        elif duration <= 15:
            lines.append("✅ Хороший хронометраж для высокого досмотра.")
        elif duration <= 34:
            lines.append("👌 Оптимальный диапазон 15-34 сек. для рекомендаций.")
        else:
            lines.append("💡 Видео длиннее 35 сек.: удерживайте внимание сменами кадров каждые 2-3 сек.")
    lines += [
        "",
        "🎯 <b>Рекомендации для попадания в рекомендации:</b>",
        "• Сильное начало: зацеп в первые 1-2 секунды решает всё",
        "• Структура: крючок → развитие → неожиданный финал или вопрос",
        "• Субтитры повышают досмотр до 15%",
        "• Петля: конец, который плавно возвращается к началу, даёт повторные просмотры",
    ]
    return "\n".join(lines)


def generate_description_variants(base: str) -> list[str]:
    """Генерация нескольких вариантов описания на основе текста."""
    base = (base or "").strip()
    if not base:
        base = "Новое видео уже здесь"
    variants = [
        base,
        f"{base} 👇 Как вам?",
        f"{random.choice(DESC_HOOKS)}\n\n{base}",
    ]
    return variants


def render_template(text: str, variables: dict[str, str] | None = None) -> str:
    """Подстановка переменных вида {переменная} в шаблон описания."""
    result = text or ""
    for key, value in (variables or {}).items():
        result = result.replace("{" + key + "}", value)
    # подставляем дату по умолчанию
    result = result.replace("{date}", datetime.now().strftime("%d.%m"))
    result = result.replace("{day}", datetime.now().strftime("%A").lower())
    return result


async def suggest_hashtag_sets(session: AsyncSession, user_id: int) -> list[HashtagSet]:
    """Умный подбор: сначала наборы из рабочих связок, затем обычные."""
    combos = list(
        (
            await session.execute(
                select(Combo).where(Combo.user_id == user_id).order_by(Combo.wins.desc(), Combo.uses.desc())
            )
        ).scalars()
    )
    sets = list((await session.execute(select(HashtagSet).where(HashtagSet.user_id == user_id))).scalars())
    result: list[HashtagSet] = []
    for combo in combos:
        if combo.marked_working or combo.wins > 0:
            result.append(HashtagSet(id=-combo.id, name=f"⭐ Связка: {combo.name}", hashtags=combo.hashtags))
    result.extend(sets)
    return result


def schedule_metric_points(session: AsyncSession, publication: Publication, offsets: list[int]) -> None:
    """Планирование сбора метрик через заданные промежутки времени."""
    base = publication.published_at or datetime.now()
    for offset in offsets:
        session.add(
            MetricPoint(
                publication_id=publication.id,
                offset_hours=offset,
                due_at=base + timedelta(hours=offset),
            )
        )


async def execute_publish(
    session: AsyncSession,
    provider: TikTokProvider,
    account: Account,
    video: VideoAsset,
    st: UserSettings,
    *,
    description: str = "",
    hashtags: str = "",
    sound: str = "",
    cycle_id: int | None = None,
    queue_id: int | None = None,
    ab_variant: int = 0,
    allow_comments: bool = True,
    allow_duet: bool = True,
    allow_stitch: bool = True,
) -> Publication:
    """Выполняет публикацию через провайдер и фиксирует все данные."""
    params = {
        "description": description,
        "hashtags": hashtags,
        "sound": sound,
        "allow_comments": allow_comments,
        "allow_duet": allow_duet,
        "allow_stitch": allow_stitch,
        "recovery_mode": account.recovery_mode,
    }
    result = await provider.publish_video(account.username, video.source, params)

    publication = Publication(
        account_id=account.id,
        video_id=video.id,
        cycle_id=cycle_id,
        queue_id=queue_id,
        description=description,
        hashtags=hashtags,
        sound=sound,
        ab_variant=ab_variant,
        status="published",
        published_at=datetime.now(),
        external_id=result.external_id,
        allow_comments=allow_comments,
        allow_duet=allow_duet,
        allow_stitch=allow_stitch,
    )
    session.add(publication)
    await session.flush()

    # первичные метрики через заданные промежутки
    schedule_metric_points(session, publication, st.offsets())

    # обновляем счётчики
    account.last_publish_at = publication.published_at
    account.total_videos += 1
    video.times_used += 1

    return publication
