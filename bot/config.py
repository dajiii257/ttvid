# ============================================================
#  НАСТРОЙКИ БОТА — заполните значения в этом файле
# ============================================================

# Токен бота от @BotFather
BOT_TOKEN = "8715869810:AAEY_Rugx5xGEdNK3_HLXGUMltaTqbfJkE8"

# Telegram ID пользователей, которым разрешён доступ к боту.
# Можно указать несколько человек через запятую, например:
# ADMIN_IDS = [123456789, 987654321, 111222333]
ADMIN_IDS: list[int] = [7942025011, 8307076618]

# Провайдер интеграции с TikTok.
# "simulator" — встроенный симулятор (реальные запросы не выполняются).
TIKTOK_PROVIDER = "simulator"

# Путь к файлу базы данных SQLite
DB_PATH = "data/bot.db"

# ============================================================
#  Дальше ничего менять не нужно
# ============================================================


class Settings:
    def __init__(self) -> None:
        self.bot_token: str = BOT_TOKEN.strip()
        self.tiktok_provider: str = TIKTOK_PROVIDER
        self.db_path: str = DB_PATH

    @property
    def admin_ids(self) -> set[int]:
        """Множество ID пользователей с доступом к боту."""
        return {int(x) for x in ADMIN_IDS if int(x) > 0}


settings = Settings()
