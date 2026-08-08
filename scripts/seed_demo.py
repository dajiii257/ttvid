"""Заполнение демо-данными для проверки бота.

Запуск из корня проекта:
    python -m scripts.seed_demo [telegram_user_id]

Если ID не передан, используется первый из ADMIN_USER_IDS.
"""
from __future__ import annotations

import asyncio
import random
import sys
from datetime import datetime, timedelta

from bot.config import settings
from bot.db.database import init_db, session_scope
from bot.db.models import (
    Account,
    AccountEvent,
    Combo,
    Cycle,
    CycleAccount,
    CycleItem,
    DescriptionTemplate,
    HashtagSet,
    MetricPoint,
    ProxyConfig,
    Publication,
    QueueItem,
    User,
    UserSettings,
    VideoAsset,
)
from bot.services import accounts as accounts_service
from bot.services import health
from bot.tiktok.factory import get_provider
from sqlalchemy import select as sa_select


async def wipe(session, user_id: int) -> None:
    """Полная очистка данных пользователя для повторного заполнения."""
    for account in (await session.execute(sa_select(Account).where(Account.user_id == user_id))).scalars():
        await accounts_service.delete_account(session, account.id)
    for cycle in (await session.execute(sa_select(Cycle).where(Cycle.user_id == user_id))).scalars():
        pubs = (await session.execute(sa_select(Publication).where(Publication.cycle_id == cycle.id))).scalars()
        for pub in pubs:
            pub.cycle_id = None
        await session.delete(cycle)
    for model in (QueueItem, VideoAsset, DescriptionTemplate, HashtagSet, Combo, ProxyConfig):
        for row in (await session.execute(sa_select(model).where(model.user_id == user_id))).scalars():
            await session.delete(row)
    await session.flush()


async def seed(user_id: int) -> None:
    await init_db()
    provider = get_provider()

    async with session_scope() as session:
        await wipe(session, user_id)
        if await session.get(User, user_id) is None:
            session.add(User(id=user_id, username="demo", first_name="Demo"))
            session.add(UserSettings(user_id=user_id))
            await session.flush()

        # ------------------------------------------------------------ прокси
        proxies = []
        for country, ptype in (("US", "residential"), ("DE", "mobile")):
            proxy = ProxyConfig(
                user_id=user_id,
                address=f"demo:{country.lower()}@proxy.example:8000",
                country=country,
                proxy_type=ptype,
                status="ok",
                is_default=country == "US",
            )
            session.add(proxy)
            proxies.append(proxy)
        await session.flush()

        # ---------------------------------------------------------- аккаунты
        # Демо-аккаунты «с историей»: характеристики заполняются здесь,
        # т.к. провайдер возвращает честные пустые профили для новых аккаунтов.
        accounts = []
        for index, username in enumerate(("demo_creator", "demo_lifestyle", "demo_shop")):
            profile = await provider.fetch_profile(username)
            rng = random.Random(username)
            account = Account(
                user_id=user_id,
                username=username,
                auth_type=("cookies", "login", "token")[index % 3],
                credentials="demo_credentials",
                region=rng.choice(["RU", "KZ", "US", "DE", "TR"]),
                followers=rng.randint(500, 250_000),
                total_videos=rng.randint(5, 400),
                avg_views=float(rng.randint(800, 120_000)),
                avg_engagement=round(rng.uniform(2.0, 12.0), 2),
                last_publish_at=datetime.now() - timedelta(hours=rng.randint(2, 96)),
                proxy_id=proxies[index % 2].id,
                note=("Основной аккаунт", "Лайфстайл", "Магазин")[index],
            )
            session.add(account)
            accounts.append(account)
        await session.flush()

        for account in accounts:
            await health.recalc_account(session, account)
            await health.recalc_account(session, account)
        # у одного аккаунта — активное предупреждение
        session.add(
            AccountEvent(
                account_id=accounts[2].id,
                kind="warning",
                text="TikTok вынес предупреждение о нарушении правил сообщества",
            )
        )
        accounts[2].status = "warning"
        session.add(AccountEvent(account_id=accounts[0].id, kind="info", text="Аккаунт добавлен в бот"))

        # --------------------------------------------------- шаблоны и связки
        session.add(DescriptionTemplate(user_id=user_id, name="Прогрев", text="Смотри до конца — дальше самое интересное 🔥 {date}"))
        session.add(DescriptionTemplate(user_id=user_id, name="Вопрос аудитории", text="А вы знали об этом? Напишите в комментариях 👇"))
        session.add(HashtagSet(user_id=user_id, name="Общие", hashtags="#рек #fyp #рекомендации #viral"))
        session.add(HashtagSet(user_id=user_id, name="Нишевые", hashtags="#лайфхак #советы #обзор"))
        session.add(Combo(user_id=user_id, name="Связка прогрева", description="Смотри до конца 🔥", hashtags="#рек #fyp #viral", uses=12, wins=7, marked_working=True))
        session.add(Combo(user_id=user_id, name="Связка вопросов", description="А вы знали? 👇", hashtags="#рек #советы", uses=5, wins=1))

        # ------------------------------------------------------------- видео
        videos = []
        for i in range(3):
            video = VideoAsset(user_id=user_id, source=f"https://example.com/demo_video_{i}.mp4", kind="url", duration=21 + i * 6, title=f"Демо-видео {i + 1}")
            session.add(video)
            videos.append(video)
        await session.flush()

        # ----------------------------------------------------------- публикации
        for i, account in enumerate(accounts[:2]):
            for j in range(3):
                pub = Publication(
                    account_id=account.id,
                    video_id=videos[j % 3].id,
                    description="Демо-публикация",
                    hashtags="#рек #fyp",
                    status="published",
                    published_at=datetime.now() - timedelta(days=6 - j, hours=i + 1),
                    external_id=f"sim-demo-{i}{j}",
                    views=1500 * (j + 1) + i * 700,
                    likes=120 * (j + 1),
                    comments=14 * (j + 1),
                    shares=22 * (j + 1),
                    ab_variant=(j % 2) + 1,
                )
                session.add(pub)
                await session.flush()
                session.add(
                    MetricPoint(
                        publication_id=pub.id,
                        offset_hours=24,
                        due_at=pub.published_at + timedelta(hours=24),
                        collected=True,
                        views=pub.views,
                        likes=pub.likes,
                        comments=pub.comments,
                        shares=pub.shares,
                    )
                )

        # -------------------------------------------------------------- цикл
        cycle = Cycle(
            user_id=user_id,
            name="Демо-цикл",
            status="active",
            rotation="sequential",
            interval_hours=12,
            jitter_minutes=20,
            target_count=20,
            health_threshold=35,
            description_variants='["Смотри до конца 🔥 {date}", "А вы знали об этом? 👇"]',
            hashtag_variants='["#рек #fyp #viral", "#лайфхак #советы"]',
            sound="🎵 Viral Remix 2026",
            next_due_at=datetime.now() + timedelta(minutes=3),
        )
        session.add(cycle)
        await session.flush()
        session.add(CycleAccount(cycle_id=cycle.id, account_id=accounts[0].id))
        session.add(CycleAccount(cycle_id=cycle.id, account_id=accounts[1].id))
        for video in videos:
            session.add(CycleItem(cycle_id=cycle.id, video_id=video.id))

        # ------------------------------------------------------------ очередь
        session.add(QueueItem(user_id=user_id, video_id=videos[0].id, account_id=accounts[1].id, scheduled_at=datetime.now() + timedelta(hours=5)))
        session.add(QueueItem(user_id=user_id, video_id=videos[1].id, account_id=accounts[0].id))

    print(f"✅ Демо-данные созданы для пользователя {user_id}.")
    print("   Первый цикл опубликует видео примерно через 3 минуты после запуска бота.")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if len(sys.argv) > 1:
        uid = int(sys.argv[1])
    else:
        if not settings.admin_ids:
            raise SystemExit("Укажите Telegram ID аргументом или заполните ADMIN_IDS в bot/config.py")
        uid = next(iter(settings.admin_ids))
    asyncio.run(seed(uid))
