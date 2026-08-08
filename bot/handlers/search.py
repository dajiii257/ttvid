"""Глобальный поиск по всем разделам: аккаунты, циклы, шаблоны, хештеги, связки."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..db.database import session_scope
from ..db.models import Account, Combo, Cycle, DescriptionTemplate, HashtagSet
from ..fsm.states import GlobalSearch
from ..keyboards.common import back_btn
from ..utils import esc
from .common import show

router = Router(name="search")

CYCLE_STATUS = {
    "active": "🟢 активен",
    "paused": "⏸ на паузе",
    "finished": "🏁 завершён",
    "stopped": "⏹ остановлен",
}


SEARCH_PROMPT = (
    "🔍 <b>Глобальный поиск</b>\n\n"
    "Отправьте текст для поиска — бот ищет по аккаунтам (ник, заметки, теги, группы), "
    "циклам, шаблонам описаний, наборам хештегов и связкам."
)


@router.callback_query(F.data == "go:search")
async def go_search(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(GlobalSearch.text)
    builder = InlineKeyboardBuilder()
    builder.add(back_btn("menu"))
    await show(callback.message, SEARCH_PROMPT, builder.as_markup())
    await callback.answer()


@router.message(GlobalSearch.text)
async def global_search(message: Message, state: FSMContext) -> None:
    query = (message.text or "").strip().lower()
    if len(query) < 2:
        await message.answer("Введите хотя бы два символа для поиска.")
        return

    found_accounts: list[tuple[str, int]] = []
    found_cycles: list[tuple[str, str, int]] = []
    other_lines: list[str] = []

    async with session_scope() as session:
        uid = message.from_user.id
        accounts = list((await session.execute(
            Account.__table__.select().where(Account.user_id == uid))).mappings().all())
        for acc in accounts:
            haystack = " ".join([
                acc["username"] or "", acc["note"] or "", acc["tags"] or "", acc["group_name"] or "",
            ]).lower()
            if query in haystack:
                found_accounts.append((acc["username"], acc["id"]))

        cycles = list((await session.execute(
            Cycle.__table__.select().where(Cycle.user_id == uid))).mappings().all())
        for cycle in cycles:
            if query in (cycle["name"] or "").lower():
                found_cycles.append((cycle["name"], cycle["status"], cycle["id"]))

        templates = list((await session.execute(
            DescriptionTemplate.__table__.select().where(DescriptionTemplate.user_id == uid))).mappings().all())
        for tpl in templates:
            if query in f"{tpl['name']} {tpl['text']}".lower():
                other_lines.append(f"📝 Шаблон: {esc(tpl['name'])}")

        sets = list((await session.execute(
            HashtagSet.__table__.select().where(HashtagSet.user_id == uid))).mappings().all())
        for tag_set in sets:
            if query in f"{tag_set['name']} {tag_set['hashtags']}".lower():
                other_lines.append(f"#️⃣ Набор хештегов: {esc(tag_set['name'])}")

        combos = list((await session.execute(
            Combo.__table__.select().where(Combo.user_id == uid))).mappings().all())
        for combo in combos:
            if query in f"{combo['name']} {combo['description']} {combo['hashtags']}".lower():
                other_lines.append(f"⭐ Связка: {esc(combo['name'])}")

    await state.clear()

    if not found_accounts and not found_cycles and not other_lines:
        builder = InlineKeyboardBuilder()
        builder.button(text="🔍 Новый поиск", callback_data="go:search")
        builder.add(back_btn("menu"))
        builder.adjust(1)
        await show(message, f"По запросу «{esc(query[:60])}» ничего не найдено.", builder.as_markup())
        return

    lines = [f"🔍 <b>Результаты поиска</b> — «{esc(query[:60])}»", ""]
    builder = InlineKeyboardBuilder()
    if found_accounts:
        lines.append("👤 Аккаунты:")
        for username, acc_id in found_accounts:
            lines.append(f"• @{esc(username)}")
            builder.button(text=f"@{username}"[:50], callback_data=f"acc:view:{acc_id}")
        lines.append("")
    if found_cycles:
        lines.append("🔁 Циклы:")
        for name, status, cycle_id in found_cycles:
            lines.append(f"• {esc(name)} — {CYCLE_STATUS.get(status, status)}")
            builder.button(text=f"🔁 {name[:44]}", callback_data=f"auto:view:{cycle_id}")
        lines.append("")
    if other_lines:
        lines.append("📂 Шаблоны и наборы:")
        lines.extend(other_lines)
    builder.button(text="🔍 Новый поиск", callback_data="go:search")
    builder.add(back_btn("menu"))
    builder.adjust(2)
    await show(message, "\n".join(lines), builder.as_markup())
