from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import Combo, DescriptionTemplate, HashtagSet


async def list_templates(session: AsyncSession, user_id: int) -> list[DescriptionTemplate]:
    return list(
        (await session.execute(select(DescriptionTemplate).where(DescriptionTemplate.user_id == user_id))).scalars()
    )


async def list_hashtag_sets(session: AsyncSession, user_id: int) -> list[HashtagSet]:
    return list((await session.execute(select(HashtagSet).where(HashtagSet.user_id == user_id))).scalars())


async def list_combos(session: AsyncSession, user_id: int) -> list[Combo]:
    return list(
        (
            await session.execute(
                select(Combo).where(Combo.user_id == user_id).order_by(Combo.wins.desc(), Combo.uses.desc())
            )
        ).scalars()
    )


def parse_combo_text(text: str) -> tuple[str, str, str]:
    """Разбор формата 'название / описание / хештеги'."""
    parts = [p.strip() for p in text.split("/", 2)]
    name = parts[0] if len(parts) > 0 else ""
    description = parts[1] if len(parts) > 1 else ""
    hashtags = parts[2] if len(parts) > 2 else ""
    return name, description, hashtags


def parse_named_text(text: str) -> tuple[str, str]:
    """Разбор формата 'название\\nтекст' для шаблонов и наборов хештегов."""
    text = text.strip()
    if "\n" in text:
        name, body = text.split("\n", 1)
        return name.strip(), body.strip()
    return text[:64], ""
