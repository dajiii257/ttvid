from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------- пользователи

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)  # Telegram user id
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)


class UserSettings(Base):
    __tablename__ = "user_settings"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)

    # уведомления
    notify_success: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_errors: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_health: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_restrictions: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_cycles: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_reports: Mapped[bool] = mapped_column(Boolean, default=True)

    # общие параметры
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Moscow")

    # безопасность / лимиты
    max_posts_per_day: Mapped[int] = mapped_column(Integer, default=3)
    min_interval_hours: Mapped[float] = mapped_column(Float, default=6.0)
    jitter_minutes: Mapped[int] = mapped_column(Integer, default=20)
    auto_pause_on_warning: Mapped[bool] = mapped_column(Boolean, default=True)

    # сбор метрик (часы после публикации, через запятую)
    metric_offsets_hours: Mapped[str] = mapped_column(String(128), default="1,6,24,72")

    # уровень подробности уведомлений: brief | detailed | critical
    notify_level: Mapped[str] = mapped_column(String(16), default="detailed")

    # последние использованные параметры (значения по умолчанию)
    last_template_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_hashtag_set_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    def offsets(self) -> list[int]:
        return [int(x) for x in self.metric_offsets_hours.split(",") if x.strip().isdigit()]


# ----------------------------------------------------------------------- прокси

class ProxyConfig(Base):
    __tablename__ = "proxies"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    address: Mapped[str] = mapped_column(Text, default="")
    country: Mapped[str] = mapped_column(String(64), default="—")
    proxy_type: Mapped[str] = mapped_column(String(32), default="residential")
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok | error | unchecked
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


# --------------------------------------------------------------------- аккаунты

class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    username: Mapped[str] = mapped_column(String(64))
    auth_type: Mapped[str] = mapped_column(String(16), default="cookies")  # cookies | login | token
    credentials: Mapped[str] = mapped_column(Text, default="")
    region: Mapped[str] = mapped_column(String(32), default="—")
    note: Mapped[str] = mapped_column(Text, default="")

    # пользовательские теги (через запятую) и группа
    tags: Mapped[str] = mapped_column(Text, default="")
    group_name: Mapped[str] = mapped_column(String(64), default="")
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)

    # active | warning | limited | shadow | banned | verification
    status: Mapped[str] = mapped_column(String(16), default="active")
    recovery_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    health: Mapped[int] = mapped_column(Integer, default=75)

    followers: Mapped[int] = mapped_column(Integer, default=0)
    total_videos: Mapped[int] = mapped_column(Integer, default=0)
    avg_views: Mapped[float] = mapped_column(Float, default=0.0)
    avg_engagement: Mapped[float] = mapped_column(Float, default=0.0)
    last_publish_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    added_at: Mapped[datetime] = mapped_column(default=datetime.now)

    proxy_id: Mapped[int | None] = mapped_column(ForeignKey("proxies.id"), nullable=True)
    proxy: Mapped[ProxyConfig | None] = relationship()


class HealthRecord(Base):
    __tablename__ = "health_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    score: Mapped[int] = mapped_column(Integer, default=0)
    c_activity: Mapped[int] = mapped_column(Integer, default=0)
    c_frequency: Mapped[int] = mapped_column(Integer, default=0)
    c_quality: Mapped[int] = mapped_column(Integer, default=0)
    c_restrictions: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(Text, default="")  # причина изменения


class AccountEvent(Base):
    __tablename__ = "account_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    kind: Mapped[str] = mapped_column(String(16), default="warning")  # warning | restriction | recovery | info
    text: Mapped[str] = mapped_column(Text, default="")
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)


# ----------------------------------------------------------------------- видео

class VideoAsset(Base):
    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    source: Mapped[str] = mapped_column(Text)  # file_id или URL
    kind: Mapped[str] = mapped_column(String(8), default="file")  # file | url
    title: Mapped[str] = mapped_column(String(256), default="")
    duration: Mapped[int] = mapped_column(Integer, default=0)  # секунды
    times_used: Mapped[int] = mapped_column(Integer, default=0)


# ------------------------------------------------------------- шаблоны/связки

class DescriptionTemplate(Base):
    __tablename__ = "templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(128), default="")
    text: Mapped[str] = mapped_column(Text, default="")


class HashtagSet(Base):
    __tablename__ = "hashtag_sets"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(128), default="")
    hashtags: Mapped[str] = mapped_column(Text, default="")


class Combo(Base):
    __tablename__ = "combos"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(128), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[str] = mapped_column(Text, default="")
    uses: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    marked_working: Mapped[bool] = mapped_column(Boolean, default=False)


# ----------------------------------------------------------------------- циклы

class Cycle(Base):
    __tablename__ = "cycles"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(128), default="")
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | paused | finished | stopped
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)

    rotation: Mapped[str] = mapped_column(String(16), default="sequential")  # sequential | random | no_repeat
    cursor: Mapped[int] = mapped_column(Integer, default=0)
    account_index: Mapped[int] = mapped_column(Integer, default=0)

    interval_hours: Mapped[float] = mapped_column(Float, default=12.0)
    jitter_minutes: Mapped[int] = mapped_column(Integer, default=20)
    times_of_day: Mapped[str] = mapped_column(String(128), default="")  # "09:00,18:00"

    target_count: Mapped[int] = mapped_column(Integer, default=0)  # 0 = без лимита
    health_threshold: Mapped[int] = mapped_column(Integer, default=35)

    diversity_mode: Mapped[bool] = mapped_column(Boolean, default=True)
    rotate_hashtags: Mapped[bool] = mapped_column(Boolean, default=True)
    rotate_descriptions: Mapped[bool] = mapped_column(Boolean, default=True)

    description_variants: Mapped[str] = mapped_column(Text, default="[]")  # JSON list[str]
    hashtag_variants: Mapped[str] = mapped_column(Text, default="[]")  # JSON list[str]
    sound: Mapped[str] = mapped_column(String(128), default="")

    published_count: Mapped[int] = mapped_column(Integer, default=0)
    next_due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    accounts: Mapped[list[CycleAccount]] = relationship(
        back_populates="cycle", cascade="all, delete-orphan", lazy="selectin"
    )
    items: Mapped[list[CycleItem]] = relationship(
        back_populates="cycle", cascade="all, delete-orphan", lazy="selectin"
    )


class CycleAccount(Base):
    __tablename__ = "cycle_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("cycles.id"))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))

    cycle: Mapped[Cycle] = relationship(back_populates="accounts")
    account: Mapped[Account] = relationship(lazy="selectin")


class CycleItem(Base):
    __tablename__ = "cycle_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("cycles.id"))
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id"))
    uses: Mapped[int] = mapped_column(Integer, default=0)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)  # временно исключено

    cycle: Mapped[Cycle] = relationship(back_populates="items")
    video: Mapped[VideoAsset] = relationship(lazy="selectin")


# ----------------------------------------------------------------------- очередь

class QueueItem(Base):
    __tablename__ = "queue_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id"))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    template_id: Mapped[int | None] = mapped_column(ForeignKey("templates.id"), nullable=True)
    hashtag_set_id: Mapped[int | None] = mapped_column(ForeignKey("hashtag_sets.id"), nullable=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | done | failed
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)

    video: Mapped[VideoAsset] = relationship(lazy="selectin")
    account: Mapped[Account] = relationship(lazy="selectin")


# -------------------------------------------------------------------- публикации

class Publication(Base):
    __tablename__ = "publications"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    video_id: Mapped[int | None] = mapped_column(ForeignKey("videos.id"), nullable=True)
    cycle_id: Mapped[int | None] = mapped_column(ForeignKey("cycles.id"), nullable=True)
    queue_id: Mapped[int | None] = mapped_column(ForeignKey("queue_items.id"), nullable=True)

    description: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[str] = mapped_column(Text, default="")
    sound: Mapped[str] = mapped_column(String(128), default="")
    ab_variant: Mapped[int] = mapped_column(Integer, default=0)

    status: Mapped[str] = mapped_column(String(16), default="scheduled")  # scheduled | published | failed
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    external_id: Mapped[str] = mapped_column(String(64), default="")

    allow_comments: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_duet: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_stitch: Mapped[bool] = mapped_column(Boolean, default=True)

    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    shares: Mapped[int] = mapped_column(Integer, default=0)

    account: Mapped[Account] = relationship(lazy="selectin")
    video: Mapped[VideoAsset | None] = relationship(lazy="selectin")


class MetricPoint(Base):
    __tablename__ = "metric_points"

    id: Mapped[int] = mapped_column(primary_key=True)
    publication_id: Mapped[int] = mapped_column(ForeignKey("publications.id"))
    offset_hours: Mapped[int] = mapped_column(Integer, default=0)
    due_at: Mapped[datetime] = mapped_column(DateTime)
    collected: Mapped[bool] = mapped_column(Boolean, default=False)
    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    shares: Mapped[int] = mapped_column(Integer, default=0)


# ------------------------------------------------------------------------ журнал

class ActionLog(Base):
    __tablename__ = "action_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    action: Mapped[str] = mapped_column(String(64), default="")
    details: Mapped[str] = mapped_column(Text, default="")


class ErrorLog(Base):
    __tablename__ = "error_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(default=datetime.now)
    error_type: Mapped[str] = mapped_column(String(32), default="system")  # publish | cycle | queue | auth | system
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    video_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    critical: Mapped[bool] = mapped_column(Boolean, default=False)
    message: Mapped[str] = mapped_column(Text, default="")
    context: Mapped[str] = mapped_column(Text, default="")


# ------------------------------------------------------------- черновики/пресеты

class UploadDraft(Base):
    __tablename__ = "upload_drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    data: Mapped[str] = mapped_column(Text, default="{}")  # JSON шагов мастера
    updated_at: Mapped[datetime] = mapped_column(default=datetime.now)


class CycleTemplate(Base):
    __tablename__ = "cycle_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(128), default="")
    config: Mapped[str] = mapped_column(Text, default="{}")  # JSON структуры цикла
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)


class SafetyPreset(Base):
    __tablename__ = "safety_presets"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(128), default="")
    max_posts_per_day: Mapped[int] = mapped_column(Integer, default=3)
    min_interval_hours: Mapped[float] = mapped_column(Float, default=6.0)
    jitter_minutes: Mapped[int] = mapped_column(Integer, default=20)
    auto_pause_on_warning: Mapped[bool] = mapped_column(Boolean, default=True)
