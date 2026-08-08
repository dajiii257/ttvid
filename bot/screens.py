from typing import Awaitable, Callable

# Реестр экранов для навигации кнопками «Назад».
# Ключ — уровень, значение — async fn(message, user_id).
SCREENS: dict[str, Callable[..., Awaitable[None]]] = {}


def screen(name: str):
    def decorator(fn):
        SCREENS[name] = fn
        return fn

    return decorator
