from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def back_btn(target: str, text: str = "⬅️ Назад") -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=f"back:{target}")


def cancel_btn() -> InlineKeyboardButton:
    return InlineKeyboardButton(text="❌ Отмена", callback_data="fsm:cancel")


def main_menu_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="👤 Аккаунты", callback_data="go:accounts")
    builder.button(text="⚙️ Настройки", callback_data="go:settings")
    builder.button(text="📤 Загрузить видео", callback_data="go:upload")
    builder.button(text="🔁 Автозагрузка видео", callback_data="go:auto")
    builder.button(text="📊 Статистика", callback_data="go:stats")
    builder.button(text="📚 Отчёты и журналы", callback_data="go:reports")
    builder.button(text="🔍 Поиск", callback_data="go:search")
    builder.button(text="ℹ️ Справка", callback_data="go:help")
    builder.adjust(2, 2, 2, 2)
    return builder.as_markup()


def confirm_kb(ok_callback: str, back_target: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Подтвердить", callback_data=ok_callback)
    builder.add(back_btn(back_target))
    builder.adjust(1)
    return builder.as_markup()


def with_back(builder: InlineKeyboardBuilder, target: str) -> InlineKeyboardMarkup:
    builder.add(back_btn(target))
    return builder.as_markup()
