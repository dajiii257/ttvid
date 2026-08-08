from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from ..config import settings
from ..db.database import session_scope
from ..db.helpers import ensure_user
from ..keyboards.common import main_menu_kb
from ..screens import SCREENS
from ..services import action_log
from ..texts import ru

router = Router(name="common")


class AccessMiddleware(BaseMiddleware):
    """Доступ только для администраторов из ADMIN_USER_IDS."""

    async def __call__(
        self,
        handler: Callable[[Any, dict[str, Any]], Awaitable[Any]],
        event: Message | CallbackQuery,
        data: dict[str, Any],
    ):
        user = data.get("event_from_user")
        if user is None or user.id not in settings.admin_ids:
            if isinstance(event, Message):
                await event.answer("⛔ Доступ запрещён.")
            elif isinstance(event, CallbackQuery):
                await event.answer("⛔ Доступ запрещён", show_alert=True)
            return None
        return await handler(event, data)


async def show(message: Message, text: str, kb=None) -> None:
    """Редактирует сообщение при навигации, при невозможности — отправляет новое."""
    try:
        await message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        try:
            await message.answer(text, reply_markup=kb)
        except TelegramBadRequest:
            pass


@router.message(F.text == "/start")
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    async with session_scope() as session:
        await ensure_user(session, message.from_user)
    await action_log.log(message.from_user.id, "start")
    await message.answer(ru.main_menu_text(), reply_markup=main_menu_kb())


@router.callback_query(F.data == "fsm:cancel")
async def fsm_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await show(callback.message, ru.main_menu_text(), main_menu_kb())
    await callback.answer("Отменено")


@router.callback_query(F.data.startswith("back:"))
async def back(callback: CallbackQuery, state: FSMContext) -> None:
    target = callback.data.split(":", 1)[1]
    render = SCREENS.get(target)
    if render is not None:
        await state.clear()
        await render(callback.message, callback.from_user.id)
    else:
        await show(callback.message, ru.main_menu_text(), main_menu_kb())
    await callback.answer()


@router.message()
async def fallback(message: Message, state: FSMContext) -> None:
    """Необработанные сообщения: подсказка или выход в меню."""
    if await state.get_state() is not None:
        await message.answer("🤔 Не понимаю. Используйте кнопки ниже или нажмите «❌ Отмена».")
        return
    await message.answer("Используйте кнопки меню:", reply_markup=main_menu_kb())
