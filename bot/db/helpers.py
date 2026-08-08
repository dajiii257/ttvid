from aiogram.types import User as TgUser
from sqlalchemy.ext.asyncio import AsyncSession

from .models import User, UserSettings


async def ensure_user(session: AsyncSession, tg_user: TgUser) -> User:
    """Создаёт пользователя и его настройки при первом обращении."""
    user = await session.get(User, tg_user.id)
    if user is None:
        user = User(id=tg_user.id, username=tg_user.username, first_name=tg_user.first_name)
        session.add(user)
        session.add(UserSettings(user_id=tg_user.id))
        await session.flush()
    return user


async def get_settings(session: AsyncSession, user_id: int) -> UserSettings:
    st = await session.get(UserSettings, user_id)
    if st is None:
        st = UserSettings(user_id=user_id)
        session.add(st)
        await session.flush()
    return st
