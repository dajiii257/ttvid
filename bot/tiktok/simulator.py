from __future__ import annotations

import asyncio
import math
import random
import uuid

from .base import (
    ActivityWindow,
    ProfileData,
    PublishResult,
    RestrictionInfo,
    TikTokProvider,
    VideoMetricsData,
)


def _rng(seed: str) -> random.Random:
    return random.Random(sum(seed.encode("utf-8")) * 2654435761 % (2**32))


class SimulatorProvider(TikTokProvider):
    """Симулятор TikTok: правдоподобные данные без реальных обращений."""

    name = "simulator"

    async def _latency(self) -> None:
        await asyncio.sleep(random.uniform(0.15, 0.45))

    async def authorize(self, auth_type: str, credentials: str, proxy: str | None) -> tuple[bool, str]:
        await self._latency()
        if not credentials or not credentials.strip():
            return False, "Пустые данные авторизации"
        if credentials.strip().lower() == "fail":
            return False, "TikTok отклонил вход (неверные данные)"
        return True, "Вход выполнен успешно"

    async def fetch_profile(self, username: str) -> ProfileData:
        await self._latency()
        # Честный профиль: добавленный аккаунт показываем как есть.
        # Характеристики пустые и наполняются по мере публикаций и сбора метрик.
        return ProfileData(username=username)

    async def publish_video(self, username: str, video_source: str, params: dict) -> PublishResult:
        await self._latency()
        # малая вероятность ошибки публикации для реалистичности
        if random.random() < 0.03:
            raise RuntimeError("TikTok временно отклонил загрузку, попробуйте позже")
        external_id = f"sim-{uuid.uuid4().hex[:12]}"
        return PublishResult(external_id=external_id, url=f"https://www.tiktok.com/@{username}/video/{external_id}")

    async def fetch_video_metrics(self, external_id: str, age_hours: float) -> VideoMetricsData:
        await self._latency()
        rng = _rng(external_id)
        base = rng.randint(500, 80_000)
        viral = 1.0 if rng.random() > 0.12 else rng.uniform(3.0, 12.0)
        # логарифмическая кривая роста просмотров
        growth = math.log2(2 + max(age_hours, 0.1)) / math.log2(2 + 72)
        views = int(base * viral * growth)
        likes = int(views * rng.uniform(0.04, 0.14))
        comments = int(views * rng.uniform(0.002, 0.01))
        shares = int(views * rng.uniform(0.004, 0.02))
        return VideoMetricsData(views=views, likes=likes, comments=comments, shares=shares)

    async def fetch_audience_activity(self, username: str) -> list[ActivityWindow]:
        await self._latency()
        rng = _rng(username + ":activity")
        windows: list[ActivityWindow] = []
        for day in range(7):
            for hour in (9, 12, 15, 18, 20, 21, 22):
                peak_bonus = 20 if hour in (18, 20, 21) else 0
                weekend_bonus = 10 if day >= 5 else 0
                score = min(100, rng.randint(15, 60) + peak_bonus + weekend_bonus)
                windows.append(ActivityWindow(day=day, hour=hour, score=score))
        return sorted(windows, key=lambda w: w.score, reverse=True)

    async def check_restrictions(self, username: str) -> RestrictionInfo:
        await self._latency()
        roll = random.random()
        if roll < 0.04:
            return RestrictionInfo("warning", "TikTok вынес предупреждение о нарушении правил сообщества")
        if roll < 0.07:
            return RestrictionInfo("limited", "Временное ограничение охвата публикаций")
        if roll < 0.08:
            return RestrictionInfo("verification", "Требуется дополнительная проверка аккаунта")
        return RestrictionInfo("ok", "")
