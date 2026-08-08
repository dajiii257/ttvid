from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from ..screens import SCREENS, screen
from ..texts import ru
from .common import show

router = Router(name="menu")


@screen("menu")
async def render_main(message, user_id: int) -> None:
    from ..keyboards.common import main_menu_kb

    await show(message, ru.main_menu_text(), main_menu_kb())


def _go(target: str):
    async def handler(callback: CallbackQuery, state: FSMContext) -> None:
        render = SCREENS.get(target)
        if render is not None:
            await state.clear()
            await render(callback.message, callback.from_user.id)
        await callback.answer()

    return handler


router.callback_query(F.data == "go:accounts")(_go("acc_list"))
router.callback_query(F.data == "go:settings")(_go("settings"))
router.callback_query(F.data == "go:auto")(_go("auto_main"))
router.callback_query(F.data == "go:stats")(_go("stats_main"))
router.callback_query(F.data == "go:reports")(_go("rep_main"))
router.callback_query(F.data == "go:help")(_go("help"))


@router.callback_query(F.data == "go:upload")
async def go_upload(callback: CallbackQuery, state: FSMContext) -> None:
    from .upload import render_upload_menu

    await state.clear()
    await render_upload_menu(callback.message, callback.from_user.id)
    await callback.answer()
