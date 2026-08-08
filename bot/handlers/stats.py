from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..db.database import session_scope
from ..db.models import Account, Publication
from ..keyboards.common import back_btn
from ..screens import SCREENS, screen
from ..services import stats as stats_service
from ..utils import esc, fmt_dt
from .common import show

router = Router(name="stats")


@screen("stats_main")
async def render_stats(message, user_id: int) -> None:
    builder = InlineKeyboardBuilder()
    builder.button(text="👤 Сводка по аккаунтам", callback_data="st:accounts")
    builder.button(text="🧪 A/B-тесты", callback_data="st:ab")
    builder.button(text="🗞 Ежедневный дайджест", callback_data="st:daily")
    builder.button(text="🗞 Еженедельный дайджест", callback_data="st:weekly")
    builder.button(text="🕒 Метрики публикаций", callback_data="st:pubs")
    builder.add(back_btn("menu"))
    builder.adjust(1)
    await show(message, "📊 <b>Статистика</b>\n\nВыберите отчёт:", builder.as_markup())


def _go(target: str):
    async def handler(callback: CallbackQuery) -> None:
        render = SCREENS.get(target)
        if render is not None:
            await render(callback.message, callback.from_user.id)
        await callback.answer()

    return handler


router.callback_query(F.data == "st:main")(_go("stats_main"))


@router.callback_query(F.data == "st:accounts")
async def cb_accounts(callback: CallbackQuery) -> None:
    async with session_scope() as session:
        text = await stats_service.accounts_summary(session, callback.from_user.id)
    builder = InlineKeyboardBuilder()
    builder.add(back_btn("stats_main"))
    await show(callback.message, text, builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "st:ab")
async def cb_ab(callback: CallbackQuery) -> None:
    async with session_scope() as session:
        text = await stats_service.ab_results(session, callback.from_user.id)
    builder = InlineKeyboardBuilder()
    builder.add(back_btn("stats_main"))
    await show(callback.message, text, builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "st:daily")
async def cb_daily(callback: CallbackQuery) -> None:
    async with session_scope() as session:
        text = await stats_service.digest(session, callback.from_user.id, 24)
    builder = InlineKeyboardBuilder()
    builder.add(back_btn("stats_main"))
    await show(callback.message, text, builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "st:weekly")
async def cb_weekly(callback: CallbackQuery) -> None:
    async with session_scope() as session:
        text = await stats_service.digest(session, callback.from_user.id, 24 * 7)
    builder = InlineKeyboardBuilder()
    builder.add(back_btn("stats_main"))
    await show(callback.message, text, builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "st:pubs")
async def cb_pubs(callback: CallbackQuery) -> None:
    async with session_scope() as session:
        pubs = list(
            (
                await session.execute(
                    Publication.__table__.select()
                    .where(Publication.status == "published")
                    .order_by(Publication.id.desc())
                    .limit(15)
                )
            ).mappings().all()
        )
        acc_names = {
            row["id"]: row["username"]
            for row in (await session.execute(Account.__table__.select())).mappings()
        }
    lines = ["🕒 <b>Публикации и их метрики</b>", "", "Выберите публикацию, чтобы увидеть историю сбора метрик:", ""]
    builder = InlineKeyboardBuilder()
    if not pubs:
        lines.append("Публикаций ещё не было.")
    for pub in pubs:
        username = acc_names.get(pub["account_id"], "?")
        lines.append(f"• @{esc(username)} — {fmt_dt(pub['published_at'])} — 👁 {pub['views']}")
        builder.button(text=f"@{username} {fmt_dt(pub['published_at'])}"[:48], callback_data=f"st:pub:{pub['id']}")
    builder.add(back_btn("stats_main"))
    builder.adjust(1)
    await show(callback.message, "\n".join(lines), builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("st:pub:"))
async def cb_pub(callback: CallbackQuery) -> None:
    pub_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        text = await stats_service.publication_history(session, pub_id)
    builder = InlineKeyboardBuilder()
    builder.button(text="⬅️ К списку", callback_data="st:pubs")
    await show(callback.message, text, builder.as_markup())
    await callback.answer()
