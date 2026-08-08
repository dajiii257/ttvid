FROM python:3.12-slim

WORKDIR /app

# Зависимости
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Код бота (папка bot и скрипты)
COPY bot ./bot
COPY scripts ./scripts

# База данных будет создана в /app/data — подключите volume, чтобы сохранить её
VOLUME /app/data

# Важно: запуск как модуль из корня проекта
CMD ["python", "-m", "bot.main"]
