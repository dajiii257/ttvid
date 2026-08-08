from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass
class ProfileData:
    username: str
    followers: int = 0
    region: str = "—"
    total_videos: int = 0
    avg_views: float = 0.0
    avg_engagement: float = 0.0
    last_publish_at: datetime | None = None


@dataclass
class PublishResult:
    external_id: str
    url: str


@dataclass
class VideoMetricsData:
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0


@dataclass
class RestrictionInfo:
    # ok | warning | limited | shadow | banned | verification
    status: str = "ok"
    message: str = ""


@dataclass
class ActivityWindow:
    day: int  # 0 = понедельник
    hour: int
    score: int  # 0-100


class TikTokProvider(ABC):
    """Интерфейс интеграции с TikTok.

    Точка расширения: реальная реализация может быть подключена
    вместо симулятора без изменения остального кода.
    """

    name: str = "abstract"

    @abstractmethod
    async def authorize(self, auth_type: str, credentials: str, proxy: str | None) -> tuple[bool, str]:
        """Проверка входа. Возвращает (успех, сообщение)."""

    @abstractmethod
    async def fetch_profile(self, username: str) -> ProfileData:
        """Сбор базовых характеристик аккаунта."""

    @abstractmethod
    async def publish_video(self, username: str, video_source: str, params: dict) -> PublishResult:
        """Публикация видео. params: description, hashtags, sound, allow_* и т.д."""

    @abstractmethod
    async def fetch_video_metrics(self, external_id: str, age_hours: float) -> VideoMetricsData:
        """Метрики видео спустя age_hours после публикации."""

    @abstractmethod
    async def fetch_audience_activity(self, username: str) -> list[ActivityWindow]:
        """История активности аудитории по дням/часам."""

    @abstractmethod
    async def check_restrictions(self, username: str) -> RestrictionInfo:
        """Проверка признаков ограничений аккаунта."""

    async def sound_suggestions(self, niche: str = "") -> list[str]:
        """Рекомендации звуков на основе данных по нише."""
        return [
            "🎵 Original Sound — Trending #1",
            "🎵 Viral Remix 2026",
            "🎵 Phonk Boost",
            "🎵 Chill Lo-Fi Beat",
            "🎵 Epic Cinematic Rise",
        ]
