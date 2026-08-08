"""Импорт и экспорт шаблонов, связок, пресетов и настроек."""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import (
    Combo,
    CycleTemplate,
    DescriptionTemplate,
    HashtagSet,
    SafetyPreset,
    UserSettings,
)

EXPORT_VERSION = 1


async def export_user(session: AsyncSession, user_id: int) -> str:
    """Собирает все переносимые данные пользователя в JSON."""
    templates = list((await session.execute(
        select(DescriptionTemplate).where(DescriptionTemplate.user_id == user_id))).scalars())
    sets = list((await session.execute(
        select(HashtagSet).where(HashtagSet.user_id == user_id))).scalars())
    combos = list((await session.execute(
        select(Combo).where(Combo.user_id == user_id))).scalars())
    presets = list((await session.execute(
        select(SafetyPreset).where(SafetyPreset.user_id == user_id))).scalars())
    cycle_templates = list((await session.execute(
        select(CycleTemplate).where(CycleTemplate.user_id == user_id))).scalars())
    st = await session.get(UserSettings, user_id)

    payload = {
        "ttbot_export": EXPORT_VERSION,
        "templates": [{"name": t.name, "text": t.text} for t in templates],
        "hashtag_sets": [{"name": s.name, "hashtags": s.hashtags} for s in sets],
        "combos": [
            {"name": c.name, "description": c.description, "hashtags": c.hashtags, "marked_working": c.marked_working}
            for c in combos
        ],
        "safety_presets": [
            {
                "name": p.name,
                "max_posts_per_day": p.max_posts_per_day,
                "min_interval_hours": p.min_interval_hours,
                "jitter_minutes": p.jitter_minutes,
                "auto_pause_on_warning": p.auto_pause_on_warning,
            }
            for p in presets
        ],
        "cycle_templates": [{"name": ct.name, "config": ct.config} for ct in cycle_templates],
        "settings": {},
    }
    if st is not None:
        payload["settings"] = {
            "timezone": st.timezone,
            "metric_offsets_hours": st.metric_offsets_hours,
            "max_posts_per_day": st.max_posts_per_day,
            "min_interval_hours": st.min_interval_hours,
            "jitter_minutes": st.jitter_minutes,
            "auto_pause_on_warning": st.auto_pause_on_warning,
            "notify_level": st.notify_level,
        }
    return json.dumps(payload, ensure_ascii=False, indent=1)


async def import_user(session: AsyncSession, user_id: int, json_text: str) -> dict[str, int]:
    """Импортирует данные из JSON. Возвращает счётчики добавленного."""
    data = json.loads(json_text)  # ValueError пробрасывается наружу
    if not isinstance(data, dict) or "ttbot_export" not in data:
        raise ValueError("Это не файл экспорта бота")

    counts = {"templates": 0, "hashtag_sets": 0, "combos": 0, "safety_presets": 0, "cycle_templates": 0}

    for item in data.get("templates", []):
        if isinstance(item, dict) and item.get("name") and item.get("text"):
            session.add(DescriptionTemplate(user_id=user_id, name=str(item["name"])[:128], text=str(item["text"])))
            counts["templates"] += 1

    for item in data.get("hashtag_sets", []):
        if isinstance(item, dict) and item.get("name") and item.get("hashtags"):
            session.add(HashtagSet(user_id=user_id, name=str(item["name"])[:128], hashtags=str(item["hashtags"])))
            counts["hashtag_sets"] += 1

    for item in data.get("combos", []):
        if isinstance(item, dict) and item.get("name"):
            session.add(
                Combo(
                    user_id=user_id,
                    name=str(item["name"])[:128],
                    description=str(item.get("description", "")),
                    hashtags=str(item.get("hashtags", "")),
                    marked_working=bool(item.get("marked_working", False)),
                )
            )
            counts["combos"] += 1

    for item in data.get("safety_presets", []):
        if isinstance(item, dict) and item.get("name"):
            session.add(
                SafetyPreset(
                    user_id=user_id,
                    name=str(item["name"])[:128],
                    max_posts_per_day=int(item.get("max_posts_per_day", 3)),
                    min_interval_hours=float(item.get("min_interval_hours", 6.0)),
                    jitter_minutes=int(item.get("jitter_minutes", 20)),
                    auto_pause_on_warning=bool(item.get("auto_pause_on_warning", True)),
                )
            )
            counts["safety_presets"] += 1

    for item in data.get("cycle_templates", []):
        if isinstance(item, dict) and item.get("name") and item.get("config"):
            session.add(CycleTemplate(user_id=user_id, name=str(item["name"])[:128], config=str(item["config"])))
            counts["cycle_templates"] += 1

    settings_data = data.get("settings", {})
    if isinstance(settings_data, dict) and settings_data:
        st = await session.get(UserSettings, user_id)
        if st is not None:
            if settings_data.get("timezone"):
                st.timezone = str(settings_data["timezone"])[:64]
            if settings_data.get("metric_offsets_hours"):
                st.metric_offsets_hours = str(settings_data["metric_offsets_hours"])[:128]
            if settings_data.get("notify_level") in ("brief", "detailed", "critical"):
                st.notify_level = settings_data["notify_level"]
            for key in ("max_posts_per_day", "jitter_minutes"):
                if isinstance(settings_data.get(key), int):
                    setattr(st, key, settings_data[key])
            if isinstance(settings_data.get("min_interval_hours"), (int, float)):
                st.min_interval_hours = float(settings_data["min_interval_hours"])
            if isinstance(settings_data.get("auto_pause_on_warning"), bool):
                st.auto_pause_on_warning = settings_data["auto_pause_on_warning"]

    return counts
