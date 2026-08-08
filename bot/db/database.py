import os
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ..config import settings
from .models import Base

engine = create_async_engine(f"sqlite+aiosqlite:///{settings.db_path}", echo=False)
SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

# Лёгкие миграции: недостающие колонки добавляются в существующие таблицы.
MIGRATIONS: dict[str, list[tuple[str, str]]] = {
    "accounts": [
        ("tags", "TEXT DEFAULT ''"),
        ("group_name", "VARCHAR(64) DEFAULT ''"),
        ("pinned", "BOOLEAN DEFAULT 0"),
    ],
    "user_settings": [
        ("notify_level", "VARCHAR(16) DEFAULT 'detailed'"),
        ("last_template_id", "INTEGER"),
        ("last_hashtag_set_id", "INTEGER"),
    ],
    "health_records": [
        ("reason", "TEXT DEFAULT ''"),
    ],
    "cycle_items": [
        ("paused", "BOOLEAN DEFAULT 0"),
    ],
}


async def _apply_migrations() -> None:
    async with engine.begin() as conn:
        for table, columns in MIGRATIONS.items():
            rows = (await conn.execute(text(f"PRAGMA table_info({table})"))).all()
            if not rows:
                continue  # таблица ещё не создавалась — её создаст create_all
            existing = {row[1] for row in rows}
            for name, column_type in columns:
                if name not in existing:
                    await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {column_type}"))


async def init_db() -> None:
    directory = os.path.dirname(settings.db_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await _apply_migrations()


@asynccontextmanager
async def session_scope():
    async with SessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
