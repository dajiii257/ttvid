from __future__ import annotations

import json
import random
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import Account, AccountEvent, Cycle, CycleAccount, CycleItem, CycleTemplate, UserSettings, VideoAsset
from ..tiktok.base import TikTokProvider
from . import publishing, safety
from . import error_log

STOP_STATUSES = {"limited", "shadow", "banned"}


def variants_from_json(value: str) -> list[str]:
    try:
        data = json.loads(value or "[]")
        return [str(x).strip() for x in data if str(x).strip()]
    except (json.JSONDecodeError, TypeError):
        return []


def compute_next_due(cycle: Cycle, st: UserSettings, base: datetime, *, recovery: bool | None = None) -> datetime:
    """Следующее время публикации с учётом окон, интервала и разброса.

    recovery=None — определить по связям цикла (только для загруженных объектов).
    """
    interval = cycle.interval_hours
    if recovery is None:
        recovery = any((a.account.recovery_mode if a.account else False) for a in cycle.accounts)
    if recovery:
        interval *= 2  # режим восстановления: реже и безопаснее
    if cycle.times_of_day:
        picked = safety.pick_next_times(cycle.times_of_day, base, cycle.jitter_minutes)
        if picked:
            return picked
    return safety.apply_jitter(base + timedelta(hours=interval), cycle.jitter_minutes)


async def create_cycle(
    session: AsyncSession,
    user_id: int,
    *,
    name: str,
    account_ids: list[int],
    video_ids: list[int],
    description_variants: list[str],
    hashtag_variants: list[str],
    interval_hours: float,
    jitter_minutes: int,
    target_count: int = 0,
    rotation: str = "sequential",
    sound: str = "",
    times_of_day: str = "",
    health_threshold: int = 35,
) -> Cycle:
    st = await session.get(UserSettings, user_id) or UserSettings(user_id=user_id)
    cycle = Cycle(
        user_id=user_id,
        name=name,
        status="active",
        rotation=rotation,
        interval_hours=max(interval_hours, st.min_interval_hours),
        jitter_minutes=jitter_minutes,
        target_count=target_count,
        health_threshold=health_threshold,
        rotate_descriptions=len(description_variants) > 1,
        rotate_hashtags=len(hashtag_variants) > 1,
        description_variants=json.dumps(description_variants, ensure_ascii=False),
        hashtag_variants=json.dumps(hashtag_variants, ensure_ascii=False),
        sound=sound,
        times_of_day=times_of_day,
        next_due_at=None,
    )
    session.add(cycle)
    await session.flush()
    for acc_id in account_ids:
        session.add(CycleAccount(cycle_id=cycle.id, account_id=acc_id))
    for video_id in video_ids:
        session.add(CycleItem(cycle_id=cycle.id, video_id=video_id))
    # режим восстановления определяем явным запросом: связи нового объекта ещё не загружены
    recovery = False
    if account_ids:
        modes = await session.execute(
            select(Account.recovery_mode).where(Account.id.in_(account_ids))
        )
        recovery = any(modes.scalars())
    cycle.next_due_at = compute_next_due(cycle, st, datetime.now(), recovery=recovery)
    await session.flush()
    return cycle


def pick_item(cycle: Cycle) -> CycleItem | None:
    """Выбор видео по правилу ротации (исключая временно приостановленные)."""
    items = [i for i in cycle.items if not i.paused]
    if not items:
        return None
    if cycle.rotation == "random":
        return random.choice(items)
    if cycle.rotation == "no_repeat":
        unused = [i for i in items if i.uses == 0]
        if not unused:
            for i in items:  # круг заново — контроль разнообразия пройден
                i.uses = 0
            unused = items
        return unused[0]
    # sequential
    return items[cycle.cursor % len(items)]


async def process_cycle(
    session: AsyncSession, provider: TikTokProvider, cycle: Cycle
) -> list[tuple[str, str]]:
    """Один шаг активного цикла. Возвращает уведомления (вид, текст)."""
    notes: list[tuple[str, str]] = []
    st = await session.get(UserSettings, cycle.user_id)
    if st is None:
        return notes
    now = datetime.now()

    # --- условия автоматической остановки
    if cycle.target_count and cycle.published_count >= cycle.target_count:
        cycle.status = "finished"
        notes.append(("cycles", f"🏁 Цикл «{cycle.name}» завершён: достигнут лимит {cycle.target_count} публикаций"))
        return notes

    accounts = [ca.account for ca in cycle.accounts if ca.account is not None]
    bad = [a for a in accounts if a.health < cycle.health_threshold]
    if bad and len(bad) == len(accounts):
        cycle.status = "paused"
        names = ", ".join(f"@{a.username}" for a in bad)
        for acc in bad:
            session.add(AccountEvent(
                account_id=acc.id, kind="auto_pause",
                text=f"Автопауза цикла «{cycle.name}»: здоровье {acc.health} ниже порога {cycle.health_threshold}",
            ))
        notes.append(("health", f"⏸ Цикл «{cycle.name}» приостановлен: здоровье {names} ниже порога {cycle.health_threshold}"))
        return notes
    restricted = [a for a in accounts if a.status in STOP_STATUSES]
    usable = [a for a in accounts if a.status not in STOP_STATUSES and a.status != "banned"]
    if not usable:
        cycle.status = "paused"
        for acc in restricted:
            session.add(AccountEvent(
                account_id=acc.id, kind="auto_pause",
                text=f"Автопауза цикла «{cycle.name}»: аккаунт под ограничениями ({acc.status})",
            ))
        notes.append(("restrictions", f"⏸ Цикл «{cycle.name}» приостановлен: все аккаунты под ограничениями"))
        return notes

    item = pick_item(cycle)
    if item is None or item.video is None:
        if cycle.items:
            # все видео временно исключены — не завершаем цикл, просто ждём
            cycle.next_due_at = now + timedelta(hours=6)
            notes.append(("cycles", f"ℹ️ Цикл «{cycle.name}»: все видео приостановлены, попытка через 6 часов"))
            return notes
        cycle.status = "finished"
        notes.append(("cycles", f"🏁 Цикл «{cycle.name}» завершён: видео закончились"))
        return notes

    account = usable[cycle.account_index % len(usable)]
    cycle.account_index += 1

    ok, reason = await safety.can_publish(session, account, st)
    if not ok:
        # откладываем попытку
        cycle.next_due_at = now + timedelta(hours=2)
        notes.append(("cycles", f"ℹ️ Цикл «{cycle.name}»: пропуск @{account.username} ({reason})"))
        return notes

    # --- выбор вариантов оформления (A/B и ротация)
    desc_variants = variants_from_json(cycle.description_variants)
    tag_variants = variants_from_json(cycle.hashtag_variants)
    desc = desc_variants[cycle.published_count % len(desc_variants)] if desc_variants else ""
    tags = tag_variants[cycle.published_count % len(tag_variants)] if tag_variants else ""
    ab_variant = (cycle.published_count % len(desc_variants) + 1) if desc_variants else 0
    desc = publishing.render_template(desc)

    try:
        await publishing.execute_publish(
            session,
            provider,
            account,
            item.video,
            st,
            description=desc,
            hashtags=tags,
            sound=cycle.sound,
            cycle_id=cycle.id,
            ab_variant=ab_variant,
        )
    except Exception as exc:
        cycle.next_due_at = now + timedelta(hours=1)
        notes.append(("errors", f"❌ Ошибка публикации в цикле «{cycle.name}»: {exc}"))
        await error_log.log_error(
            cycle.user_id, "cycle", str(exc),
            account_id=account.id, video_id=item.video_id, context=f"цикл «{cycle.name}»",
        )
        return notes

    item.uses += 1
    cycle.cursor += 1
    cycle.published_count += 1
    cycle.next_due_at = compute_next_due(cycle, st, now)
    notes.append(
        (
            "cycles",
            f"🔁 Цикл «{cycle.name}»: опубликовано видео #{cycle.published_count} "
            f"на @{account.username}" + (f" (вариант описания {ab_variant})" if ab_variant else ""),
        )
    )
    return notes


async def clone_cycle(session: AsyncSession, cycle: Cycle, name: str | None = None) -> Cycle:
    """Быстрое клонирование цикла."""
    clone = Cycle(
        user_id=cycle.user_id,
        name=name or f"{cycle.name} (копия)",
        status="paused",
        rotation=cycle.rotation,
        interval_hours=cycle.interval_hours,
        jitter_minutes=cycle.jitter_minutes,
        times_of_day=cycle.times_of_day,
        target_count=cycle.target_count,
        health_threshold=cycle.health_threshold,
        diversity_mode=cycle.diversity_mode,
        rotate_hashtags=cycle.rotate_hashtags,
        rotate_descriptions=cycle.rotate_descriptions,
        description_variants=cycle.description_variants,
        hashtag_variants=cycle.hashtag_variants,
        sound=cycle.sound,
        next_due_at=None,
    )
    session.add(clone)
    await session.flush()
    for ca in cycle.accounts:
        session.add(CycleAccount(cycle_id=clone.id, account_id=ca.account_id))
    for item in cycle.items:
        session.add(CycleItem(cycle_id=clone.id, video_id=item.video_id, paused=item.paused))
    await session.flush()
    return clone


async def set_active(session: AsyncSession, cycle: Cycle, st: UserSettings, active: bool) -> None:
    cycle.status = "active" if active else "paused"
    if active:
        cycle.next_due_at = compute_next_due(cycle, st, datetime.now())


async def pause_for_account(session: AsyncSession, account_id: int) -> list[str]:
    """Автоматическая пауза активных циклов, где участвует аккаунт с ограничениями."""
    paused: list[str] = []
    links = (
        await session.execute(select(CycleAccount).where(CycleAccount.account_id == account_id))
    ).scalars().all()
    for link in links:
        cycle = await session.get(Cycle, link.cycle_id)
        if cycle is not None and cycle.status == "active":
            cycle.status = "paused"
            paused.append(cycle.name)
            session.add(AccountEvent(
                account_id=account_id, kind="auto_pause",
                text=f"Автопауза цикла «{cycle.name}» из-за предупреждений/ограничений",
            ))
    return paused


# ------------------------------------------------------------- шаблоны циклов

def template_config(cycle: Cycle) -> dict:
    """Снимок структуры цикла для сохранения в шаблон."""
    return {
        "account_ids": [ca.account_id for ca in cycle.accounts],
        "video_ids": [i.video_id for i in cycle.items],
        "description_variants": variants_from_json(cycle.description_variants),
        "hashtag_variants": variants_from_json(cycle.hashtag_variants),
        "interval_hours": cycle.interval_hours,
        "jitter_minutes": cycle.jitter_minutes,
        "times_of_day": cycle.times_of_day,
        "target_count": cycle.target_count,
        "health_threshold": cycle.health_threshold,
        "rotation": cycle.rotation,
        "sound": cycle.sound,
        "diversity_mode": cycle.diversity_mode,
    }


async def save_template(session: AsyncSession, cycle: Cycle, name: str) -> CycleTemplate:
    template = CycleTemplate(
        user_id=cycle.user_id,
        name=name,
        config=json.dumps(template_config(cycle), ensure_ascii=False),
    )
    session.add(template)
    await session.flush()
    return template


async def create_from_template(
    session: AsyncSession, user_id: int, template: CycleTemplate, name: str
) -> Cycle | None:
    """Создание цикла из шаблона. Отсутствующие аккаунты/видео пропускаются."""
    try:
        config = json.loads(template.config or "{}")
    except (json.JSONDecodeError, TypeError):
        return None

    account_ids: list[int] = []
    for acc_id in config.get("account_ids", []):
        if await session.get(Account, acc_id) is not None:
            account_ids.append(acc_id)
    video_ids: list[int] = []
    for video_id in config.get("video_ids", []):
        if await session.get(VideoAsset, video_id) is not None:
            video_ids.append(video_id)
    if not account_ids or not video_ids:
        return None

    return await create_cycle(
        session,
        user_id,
        name=name,
        account_ids=account_ids,
        video_ids=video_ids,
        description_variants=config.get("description_variants", []),
        hashtag_variants=config.get("hashtag_variants", []),
        interval_hours=float(config.get("interval_hours", 12.0)),
        jitter_minutes=int(config.get("jitter_minutes", 20)),
        target_count=int(config.get("target_count", 0)),
        rotation=config.get("rotation", "sequential"),
        sound=config.get("sound", ""),
        times_of_day=config.get("times_of_day", ""),
        health_threshold=int(config.get("health_threshold", 35)),
    )
