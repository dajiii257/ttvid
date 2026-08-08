from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import Account, Cycle, HealthRecord, MetricPoint, Publication
from ..utils import esc, fmt_dt, fmt_num, health_color


async def accounts_summary(session: AsyncSession, user_id: int) -> str:
    accounts = list((await session.execute(select(Account).where(Account.user_id == user_id))).scalars())
    if not accounts:
        return "📊 Аккаунтов пока нет."
    lines = ["📊 <b>Сводка по аккаунтам</b>", ""]
    for acc in accounts:
        prev = (
            await session.execute(
                select(HealthRecord)
                .where(HealthRecord.account_id == acc.id)
                .order_by(HealthRecord.id.desc())
                .limit(2)
            )
        ).scalars().all()
        delta = prev[0].score - prev[1].score if len(prev) == 2 else 0
        arrow = "↗️" if delta > 0 else ("↘️" if delta < 0 else "→")
        lines.append(
            f"{health_color(acc.health)} @{esc(acc.username)} — {acc.health}/100 {arrow} ({delta:+d}) | "
            f"👥 {fmt_num(acc.followers)} | 👁 ср. {fmt_num(acc.avg_views)}"
        )
    return "\n".join(lines)


async def ab_results(session: AsyncSession, user_id: int) -> str:
    """Результаты сравнительных тестов вариантов описаний в циклах."""
    rows = (
        await session.execute(
            select(
                Publication.cycle_id,
                Publication.ab_variant,
                func.count(Publication.id),
                func.avg(Publication.views),
            )
            .join(Account, Account.id == Publication.account_id)
            .where(Account.user_id == user_id, Publication.status == "published", Publication.ab_variant > 0)
            .group_by(Publication.cycle_id, Publication.ab_variant)
        )
    ).all()
    if not rows:
        return "🧪 A/B-тестов пока не было. Добавьте несколько вариантов описаний в цикл."
    lines = ["🧪 <b>Результаты A/B-тестов</b>", ""]
    by_cycle: dict[int, list] = {}
    for cycle_id, variant, cnt, avg_views in rows:
        by_cycle.setdefault(cycle_id, []).append((variant, cnt, avg_views or 0))
    for cycle_id, variants in by_cycle.items():
        cycle = await session.get(Cycle, cycle_id)
        name = esc(cycle.name) if cycle else f"#{cycle_id}"
        lines.append(f"🔁 <b>{name}</b>")
        best = max(variants, key=lambda v: v[2])
        for variant, cnt, avg_views in sorted(variants):
            mark = " 🏆" if variant == best[0] else ""
            lines.append(f"   Вариант {variant}: {cnt} публикаций, ср. просмотры {fmt_num(avg_views)}{mark}")
        lines.append("")
    return "\n".join(lines)


async def digest(session: AsyncSession, user_id: int, hours: int) -> str:
    """Дайджест за период: лучшие публикации и просевшие аккаунты."""
    since = datetime.now() - timedelta(hours=hours)
    title = "🗞 <b>Ежедневный дайджест</b>" if hours <= 24 else "🗞 <b>Еженедельный дайджест</b>"
    lines = [title, ""]

    pubs = list(
        (
            await session.execute(
                select(Publication)
                .join(Account, Account.id == Publication.account_id)
                .where(
                    Account.user_id == user_id,
                    Publication.status == "published",
                    Publication.published_at >= since,
                )
                .order_by(Publication.views.desc())
            )
        ).scalars()
    )
    lines.append(f"📤 Публикаций за период: {len(pubs)}")
    if pubs:
        top = pubs[0]
        acc = top.account
        lines.append(
            f"🏆 Лучшая публикация: @{esc(acc.username) if acc else '—'} — "
            f"👁 {fmt_num(top.views)} ❤️ {fmt_num(top.likes)} ({fmt_dt(top.published_at)})"
        )
    lines.append("")

    # просевшие аккаунты: сравниваем здоровье сейчас и в начале периода
    accounts = list((await session.execute(select(Account).where(Account.user_id == user_id))).scalars())
    dropped: list[tuple[Account, int]] = []
    for acc in accounts:
        old = (
            await session.execute(
                select(HealthRecord).where(HealthRecord.account_id == acc.id, HealthRecord.created_at <= since)
                .order_by(HealthRecord.id.desc()).limit(1)
            )
        ).scalar_one_or_none()
        if old and acc.health < old.score - 5:
            dropped.append((acc, acc.health - old.score))
    if dropped:
        lines.append("📉 Просевшие аккаунты:")
        for acc, diff in sorted(dropped, key=lambda x: x[1]):
            lines.append(f"   {health_color(acc.health)} @{esc(acc.username)}: {diff:+d} (сейчас {acc.health}/100)")
    else:
        lines.append("✅ Просевших аккаунтов нет.")
    return "\n".join(lines)


async def cycle_stats(session: AsyncSession, cycle: Cycle) -> str:
    pubs = list(
        (
            await session.execute(
                select(Publication).where(Publication.cycle_id == cycle.id, Publication.status == "published")
            )
        ).scalars()
    )
    lines = [f"📈 <b>Статистика цикла «{esc(cycle.name)}»</b>", ""]
    lines.append(f"📤 Публикаций: {len(pubs)}")
    if pubs:
        views = [p.views for p in pubs]
        likes = sum(p.likes for p in pubs)
        comments = sum(p.comments for p in pubs)
        lines += [
            f"👁 Просмотры: всего {fmt_num(sum(views))}, средние {fmt_num(sum(views) / len(views))}",
            f"❤️ Лайки: {fmt_num(likes)} | 💬 Комментарии: {fmt_num(comments)}",
        ]
        best = max(pubs, key=lambda p: p.views)
        acc = best.account
        lines.append(f"🏆 Лучшее видео: @{esc(acc.username) if acc else '—'} — 👁 {fmt_num(best.views)}")
    return "\n".join(lines)


async def publication_history(session: AsyncSession, publication_id: int) -> str:
    """История собранных метрик после публикации."""
    publication = await session.get(Publication, publication_id)
    if publication is None:
        return "Публикация не найдена."
    points = list(
        (
            await session.execute(
                select(MetricPoint).where(MetricPoint.publication_id == publication_id).order_by(MetricPoint.offset_hours)
            )
        ).scalars()
    )
    acc = publication.account
    lines = [
        f"🕒 <b>История метрик публикации</b>",
        f"Аккаунт: @{esc(acc.username) if acc else '—'}",
        f"Опубликовано: {fmt_dt(publication.published_at)}",
        "",
    ]
    if not points:
        lines.append("Снимки метрик ещё не собирались.")
    for point in points:
        status = "✅" if point.collected else f"⏳ к сбору {fmt_dt(point.due_at)}"
        if point.collected:
            lines.append(
                f"T+{point.offset_hours}ч — 👁 {fmt_num(point.views)} ❤️ {fmt_num(point.likes)} "
                f"💬 {fmt_num(point.comments)} ↗️ {fmt_num(point.shares)} {status}"
            )
        else:
            lines.append(f"T+{point.offset_hours}ч — {status}")
    return "\n".join(lines)
