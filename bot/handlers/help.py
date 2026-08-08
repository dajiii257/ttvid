from aiogram import Router
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..keyboards.common import with_back
from ..screens import screen
from ..texts import ru
from .common import show

router = Router(name="help")


@screen("help")
async def render_help(message, user_id: int) -> None:
    builder = InlineKeyboardBuilder()
    await show(message, ru.help_text(), with_back(builder, "menu"))
