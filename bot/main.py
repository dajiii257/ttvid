from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from .config import settings
from .db.database import init_db
from .handlers import (
    accounts,
    autoload,
    common,
    help as help_h,
    menu,
    reports,
    search,
    settings as settings_h,
    stats,
    upload,
)
from .scheduler import start_scheduler


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if not settings.bot_token or settings.bot_token == "ВСТАВЬТЕ_ТОКЕН_СЮДА":
        raise SystemExit("BOT_TOKEN не задан. Откройте bot/config.py и впишите токен от @BotFather.")
    if not settings.admin_ids:
        raise SystemExit("ADMIN_IDS пуст. Укажите Telegram ID пользователей в bot/config.py.")

    await init_db()

    bot = Bot(token=settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.message.middleware(common.AccessMiddleware())
    dp.callback_query.middleware(common.AccessMiddleware())

    # порядок важен: общий роутер с fallback-хендлером — последним
    dp.include_routers(
        menu.router,
        accounts.router,
        settings_h.router,
        upload.router,
        autoload.router,
        stats.router,
        reports.router,
        search.router,
        help_h.router,
        common.router,
    )

    start_scheduler(bot)
    logging.info("Бот запущен (провайдер TikTok: %s)", settings.tiktok_provider)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
