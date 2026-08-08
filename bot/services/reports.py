"""Отчёты и журналы: операционные логи и аналитика."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import (
    Account,
    AccountEvent,
    ActionLog,
    Combo,
    Cycle,
    ErrorLog,
    HealthRecord,
    Publication,
)
from ..utils import esc, fmt_dt, fmt_num

PERIODS: dict[int, str] = {24: "24 часа", 168: "7 дней", 720: "30 дней", 0: "всё время"}

ERROR_TYPE_LABELS = {
    "publish": "📤 Публикация",
    "cycle": "🔁 Цикл",
    "queue": "📥 Очередь",
    "auth": "🔐 Авторизация",
    "system": "⚙️ Система",
}

PUB_STATUS_LABELS = {
    "published": "✅ опубликована",
    "scheduled": "⏰ отложена",
    "failed": "❌ ошибка",
    "cancelled": "🚫 отменена",
}

PROTECTION_KINDS = ("auto_pause", "recovery", "freq_down", "restriction", "warning")


def _since(hours: int) -> datetime | None:
    return datetime.now() - timedelta(hours=hours) if hours > 0 else None


async def _account_names(session: AsyncSession, user_id: int) -> dict[int, str]:
    rows = (await session.execute(
        select(Account.id, Account.username).where(Account.user_id == user_id))).all()
    return {row[0]: row[1] for row in rows}


# ------------------------------------------------------------- журналы

async def publications_journal(session: AsyncSession, user_id: int, hours: int, status: str | None = None) -> str:
    since = _since(hours)
    names = await _account_names(session, user_id)
    query = (
        select(Publication)
        .join(Account, Account.id == Publication.account_id)
        .where(Account.user_id == user_id)
        .order_by(Publication.id.desc())
        .limit(30)
    )
    if status:
        query = query.where(Publication.status == status)
    pubs = list((await session.execute(query)).scalars())
    if since:
        pubs = [p for p in pubs if (p.published_at or p.scheduled_at or datetime.now()) >= since]

    lines = [f"📜 <b>Журнал публикаций</b> — {PERIODS.get(hours, hours)}", ""]
    if not pubs:
        lines.append("Записей нет.")
        return "\n".join(lines)
    totals: dict[str, int] = {}
    for pub in pubs:
        totals[pub.status] = totals.get(pub.status, 0) + 1
        when = fmt_dt(pub.published_at or pub.scheduled_at)
        lines.append(
            f"• {when} — @{esc(names.get(pub.account_id, '?'))} — "
            f"{PUB_STATUS_LABELS.get(pub.status, pub.status)}"
            + (f" — 👁 {fmt_num(pub.views)}" if pub.status == "published" else "")
        )
    summary = ", ".join(f"{PUB_STATUS_LABELS.get(k, k)}: {v}" for k, v in sorted(totals.items()))
    lines.insert(2, f"Итого: {summary}\n")
    return "\n".join(lines)


async def errors_journal(session: AsyncSession, user_id: int, hours: int, error_type: str | None = None) -> str:
    since = _since(hours)
    names = await _account_names(session, user_id)
    query = select(ErrorLog).where(ErrorLog.user_id == user_id).order_by(ErrorLog.id.desc()).limit(30)
    if error_type:
        query = query.where(ErrorLog.error_type == error_type)
    errors = list((await session.execute(query)).scalars())
    if since:
        errors = [e for e in errors if e.occurred_at >= since]

    lines = [f"🚨 <b>Журнал ошибок</b> — {PERIODS.get(hours, hours)}", ""]
    if not errors:
        lines.append("Ошибок не зафиксировано. 🎉")
        return "\n".join(lines)
    for err in errors:
        critical = "‼️ " if err.critical else ""
        account = f" — @{esc(names.get(err.account_id, '?'))}" if err.account_id else ""
        video = f" — видео #{err.video_id}" if err.video_id else ""
        kind = ERROR_TYPE_LABELS.get(err.error_type, err.error_type)
        lines.append(f"• {critical}{fmt_dt(err.occurred_at)} — {kind}{account}{video}: {esc(err.message[:160])}")
    return "\n".join(lines)


async def actions_journal(session: AsyncSession, user_id: int, limit: int = 20) -> str:
    entries = list((await session.execute(
        select(ActionLog).where(ActionLog.user_id == user_id).order_by(ActionLog.id.desc()).limit(limit)
    )).scalars())
    lines = ["🕘 <b>История последних действий</b>", ""]
    if not entries:
        lines.append("Действий пока не зафиксировано.")
        return "\n".join(lines)
    for entry in entries:
        details = f" — {esc(entry.details[:120])}" if entry.details else ""
        lines.append(f"• {fmt_dt(entry.created_at)} — {esc(entry.action)}{details}")
    return "\n".join(lines)


async def health_journal(session: AsyncSession, user_id: int, hours: int) -> str:
    since = _since(hours)
    names = await _account_names(session, user_id)
    query = (
        select(HealthRecord, Account.username)
        .join(Account, Account.id == HealthRecord.account_id)
        .where(Account.user_id == user_id)
        .order_by(HealthRecord.id.desc())
        .limit(40)
    )
    records = list((await session.execute(query)).all())
    if since:
        records = [r for r in records if r[0].created_at >= since]

    lines = [f"💚 <b>Журнал изменений Health Score</b> — {PERIODS.get(hours, hours)}", ""]
    if not records:
        lines.append("Изменений не зафиксировано.")
        return "\n".join(lines)
    prev_by_acc: dict[int, int] = {}
    for record, username in records:
        delta_text = ""
        previous = prev_by_acc.get(record.account_id)
        if previous is not None and previous != record.score:
            delta_text = f" ({record.score - previous:+d})"
        prev_by_acc[record.account_id] = record.score
        reason = f" — {esc(record.reason[:140])}" if record.reason else ""
        lines.append(f"• {fmt_dt(record.created_at)} — @{esc(username)}: {record.score}/100{delta_text}{reason}")
    return "\n".join(lines)


async def protection_journal(session: AsyncSession, user_id: int, hours: int) -> str:
    since = _since(hours)
    names = await _account_names(session, user_id)
    query = (
        select(AccountEvent)
        .join(Account, Account.id == AccountEvent.account_id)
        .where(Account.user_id == user_id, AccountEvent.kind.in_(list(PROTECTION_KINDS)))
        .order_by(AccountEvent.id.desc())
        .limit(30)
    )
    events = list((await session.execute(query)).scalars())
    if since:
        events = [e for e in events if e.created_at >= since]

    lines = [f"🛡 <b>Журнал защитных механизмов</b> — {PERIODS.get(hours, hours)}", "",
             "Автопаузы, режимы восстановления, предупреждения и ограничения:", ""]
    if not events:
        lines.append("Срабатываний не было.")
        return "\n".join(lines)
    for event in events:
        mark = "" if event.resolved else " (активно)"
        lines.append(f"• {fmt_dt(event.created_at)} — @{esc(names.get(event.account_id, '?'))} — {esc(event.text[:160])}{mark}")
    return "\n".join(lines)


# ------------------------------------------------------------- аналитика

async def cycle_efficiency(session: AsyncSession, user_id: int) -> str:
    cycles = list((await session.execute(select(Cycle).where(Cycle.user_id == user_id))).scalars())
    lines = ["🏆 <b>Эффективность циклов</b>", "", "Сортировка по средним просмотрам:", ""]
    stats: list[tuple[float, str]] = []
    for cycle in cycles:
        pubs = list((await session.execute(
            select(Publication).where(Publication.cycle_id == cycle.id, Publication.status == "published")
        )).scalars())
        if not pubs:
            stats.append((0.0, f"• {esc(cycle.name)}: публикаций ещё не было"))
            continue
        avg_views = sum(p.views for p in pubs) / len(pubs)
        engagement = sum(p.likes + p.comments + p.shares for p in pubs)
        stats.append((
            avg_views,
            f"• {esc(cycle.name)} — {len(pubs)} публикаций, ср. просмотры {fmt_num(avg_views)}, "
            f"взаимодействий {fmt_num(engagement)}",
        ))
    for _, line in sorted(stats, key=lambda x: x[0], reverse=True):
        lines.append(line)
    if not cycles:
        lines.append("Циклов пока нет.")
    return "\n".join(lines)


async def combos_report(session: AsyncSession, user_id: int) -> str:
    combos = list((await session.execute(
        select(Combo).where(Combo.user_id == user_id).order_by(Combo.wins.desc(), Combo.uses.desc())
    )).scalars())
    lines = ["⭐ <b>Отчёт по рабочим связкам</b>", "", "Описание + хештеги, ранжировано по победам в A/B:", ""]
    if not combos:
        lines.append("Связок пока нет.")
        return "\n".join(lines)
    for index, combo in enumerate(combos[:10], start=1):
        medal = "🥇" if index == 1 and combo.wins else f"{index}."
        mark = " ✅ рабочая" if combo.marked_working else ""
        win_rate = f", побед {combo.wins}" if combo.uses else ""
        lines.append(f"{medal} {esc(combo.name)} — использований {combo.uses}{win_rate}{mark}")
    return "\n".join(lines)


async def time_report(session: AsyncSession, user_id: int) -> str:
    pubs = list((await session.execute(
        select(Publication)
        .join(Account, Account.id == Publication.account_id)
        .where(Account.user_id == user_id, Publication.status == "published", Publication.views > 0)
    )).scalars())
    lines = ["🕒 <b>Отчёт по времени публикаций</b>", "", "Средние просмотры по часам выхода:", ""]
    if not pubs:
        lines.append("Данных пока недостаточно.")
        return "\n".join(lines)
    buckets: dict[int, list[int]] = {}
    for pub in pubs:
        if pub.published_at:
            buckets.setdefault(pub.published_at.hour, []).append(pub.views)
    ranked = sorted(buckets.items(), key=lambda kv: sum(kv[1]) / len(kv[1]), reverse=True)
    for hour, views in ranked[:8]:
        avg = sum(views) / len(views)
        fire = " 🔥" if hour == ranked[0][0] else ""
        lines.append(f"• {hour:02d}:00 — {len(views)} публикаций, ср. просмотры {fmt_num(avg)}{fire}")
    lines.append("\n💡 Публикуйте в верхние окна — там охват выше.")
    return "\n".join(lines)


async def errors_summary(session: AsyncSession, user_id: int, hours: int) -> str:
    since = _since(hours)
    query = select(ErrorLog.error_type, func.count(ErrorLog.id)).where(ErrorLog.user_id == user_id)
    if since:
        query = query.where(ErrorLog.occurred_at >= since)
    rows = list((await session.execute(query.group_by(ErrorLog.error_type))).all())
    lines = [f"🧾 <b>Сводка ошибок</b> — {PERIODS.get(hours, hours)}", ""]
    if not rows:
        lines.append("Ошибок за период не было. 🎉")
        return "\n".join(lines)
    total = sum(r[1] for r in rows)
    lines.append(f"Всего ошибок: {total}\n")
    for error_type, count in sorted(rows, key=lambda r: r[1], reverse=True):
        lines.append(f"• {ERROR_TYPE_LABELS.get(error_type, error_type)}: {count}")
    critical = await session.scalar(
        select(func.count(ErrorLog.id)).where(
            ErrorLog.user_id == user_id, ErrorLog.critical == True,  # noqa: E712
            *( [ErrorLog.occurred_at >= since] if since else [] )
        )
    )
    if critical:
        lines.append(f"\n‼️ Критических: {critical}")
    return "\n".join(lines)


async def restrictions_report(session: AsyncSession, user_id: int) -> str:
    accounts = list((await session.execute(
        select(Account).where(Account.user_id == user_id))).scalars())
    lines = ["🚨 <b>Ограничения и подозрительная активность</b>", ""]
    problem = [a for a in accounts if a.status != "active"]
    if not problem:
        lines.append("Все аккаунты активны, признаков ограничений нет.")
        return "\n".join(lines)
    for acc in problem:
        lines.append(f"• @{esc(acc.username)} — статус: {acc.status}, здоровье {acc.health}/100")
        active = list((await session.execute(
            select(AccountEvent).where(
                AccountEvent.account_id == acc.id,
                AccountEvent.resolved == False,  # noqa: E712
            ).order_by(AccountEvent.id.desc()).limit(2)
        )).scalars())
        for event in active:
            lines.append(f"   ↳ {esc(event.text[:140])}")
    return "\n".join(lines)
