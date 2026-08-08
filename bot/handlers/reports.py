"""Отчёты и журналы: операционные логи и аналитика прямо в боте."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..db.database import session_scope
from ..keyboards.common import back_btn
from ..screens import screen
from ..services import reports
from .common import show

router = Router(name="reports")

# журналы и сводки с выбором периода: kind -> (заголовок, функция)
PERIOD_REPORTS = {
    "pub": ("📜 Журнал публикаций", reports.publications_journal),
    "err": ("🚨 Журнал ошибок", reports.errors_journal),
    "esum": ("🧾 Сводка ошибок по типам", reports.errors_summary),
    "health": ("💚 Журнал Health Score", reports.health_journal),
    "prot": ("🛡 Журнал защитных механизмов", reports.protection_journal),
}

# аналитика без выбора периода
FULL_REPORTS = {
    "cyc": ("🏆 Эффективность циклов", reports.cycle_efficiency),
    "combo": ("⭐ Рабочие связки", reports.combos_report),
    "time": ("🕒 Время публикаций", reports.time_report),
    "restrict": ("🚨 Ограничения и подозрительная активность", reports.restrictions_report),
}


# ------------------------------------------------------------------ главный экран

@screen("rep_main")
async def render_reports(message, user_id: int) -> None:
    builder = InlineKeyboardBuilder()
    builder.button(text="📜 Журнал публикаций", callback_data="rep:sel:pub")
    builder.button(text="🚨 Журнал ошибок", callback_data="rep:sel:err")
    builder.button(text="🧾 Сводка ошибок", callback_data="rep:sel:esum")
    builder.button(text="💚 Журнал Health Score", callback_data="rep:sel:health")
    builder.button(text="🛡 Защитные механизмы", callback_data="rep:sel:prot")
    builder.button(text="🕘 История действий", callback_data="rep:act")
    builder.button(text="🏆 Эффективность циклов", callback_data="rep:full:cyc")
    builder.button(text="⭐ Рабочие связки", callback_data="rep:full:combo")
    builder.button(text="🕒 Время публикаций", callback_data="rep:full:time")
    builder.button(text="🚨 Ограничения", callback_data="rep:full:restrict")
    builder.add(back_btn("menu"))
    builder.adjust(2)
    await show(
        message,
        "📚 <b>Отчёты и журналы</b>\n\n"
        "Журналы доступны за выбранный период, аналитика считается по всем данным. "
        "Из любого отчёта проблемный аккаунт или цикл можно найти через «🔍 Поиск».",
        builder.as_markup(),
    )


# ------------------------------------------------------------------ выбор периода

async def render_period_picker(message, kind: str) -> None:
    label = PERIOD_REPORTS[kind][0]
    builder = InlineKeyboardBuilder()
    for hours, name in reports.PERIODS.items():
        builder.button(text=name, callback_data=f"rep:{kind}:{hours}")
    builder.add(back_btn("rep_main"))
    builder.adjust(4)
    await show(message, f"{label}\n\nВыберите период:", builder.as_markup())


async def render_report(message, user_id: int, kind: str, hours: int) -> None:
    _, func = PERIOD_REPORTS[kind]
    async with session_scope() as session:
        text = await func(session, user_id, hours)
    builder = InlineKeyboardBuilder()
    builder.button(text="🕒 Сменить период", callback_data=f"rep:sel:{kind}")
    builder.add(back_btn("rep_main"))
    builder.adjust(1)
    await show(message, text, builder.as_markup())


# ------------------------------------------------------------------ обработчики

@router.callback_query(F.data.startswith("rep:"))
async def cb_report(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")

    # выбор периода: rep:sel:{kind}
    if len(parts) == 3 and parts[1] == "sel" and parts[2] in PERIOD_REPORTS:
        await render_period_picker(callback.message, parts[2])
        await callback.answer()
        return

    # история действий без периода: rep:act
    if len(parts) == 2 and parts[1] == "act":
        async with session_scope() as session:
            text = await reports.actions_journal(session, callback.from_user.id)
        builder = InlineKeyboardBuilder()
        builder.button(text="🔁 Повторить последнюю публикацию", callback_data="upl:repeat")
        builder.add(back_btn("rep_main"))
        builder.adjust(1)
        await show(callback.message, text, builder.as_markup())
        await callback.answer()
        return

    # журналы за период: rep:{kind}:{hours}
    if len(parts) == 3 and parts[1] in PERIOD_REPORTS and parts[2].isdigit():
        await render_report(callback.message, callback.from_user.id, parts[1], int(parts[2]))
        await callback.answer()
        return

    # аналитика: rep:full:{kind}
    if len(parts) == 3 and parts[1] == "full" and parts[2] in FULL_REPORTS:
        _, func = FULL_REPORTS[parts[2]]
        async with session_scope() as session:
            text = await func(session, callback.from_user.id)
        builder = InlineKeyboardBuilder()
        builder.add(back_btn("rep_main"))
        await show(callback.message, text, builder.as_markup())
        await callback.answer()
        return

    await callback.answer()
