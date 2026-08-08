"""Автоопределение формата данных авторизации TikTok."""
from __future__ import annotations

import json
import re

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

AUTH_TYPE_LABELS = {
    "cookies": "🍪 Cookie-данные",
    "login": "🔑 Логин + пароль",
    "email": "📧 E-mail + пароль",
    "token": "🎫 Session-токен",
    "nick": "👤 Только ник (потребуется QR или пароль)",
    "qr": "📱 QR-код",
}


def _looks_like_cookie(text: str) -> bool:
    if "sessionid=" in text or "tt_webid" in text or "ms_token" in text:
        return True
    pairs = [p for p in text.split(";") if "=" in p]
    return len(pairs) >= 3


def _looks_like_json_session(text: str) -> bool:
    stripped = text.strip()
    if not stripped.startswith("{"):
        return False
    try:
        data = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return False
    return isinstance(data, dict) and any(k in data for k in ("sessionid", "session_key", "sid_guard", "cookies"))


def username_from_email(email: str) -> str:
    """Имя аккаунта из e-mail: локальная часть, точки → подчёркивания."""
    return email.split("@", 1)[0].replace(".", "_")[:60]


def clean_username(raw: str) -> str:
    """Нормализация имени аккаунта из любого источника.

    Убирает пробелы и ведущий @; если вместо ника прислали e-mail —
    берёт локальную часть, чтобы в карточке не стоял адрес почты.
    """
    name = (raw or "").strip().lstrip("@")
    if "@" in name:
        name = username_from_email(name)
    return name


def detect_format(text: str) -> dict:
    """Определяет тип данных и извлекает имя аккаунта.

    Поддерживаемые форматы:
    - cookie-строка (sessionid=...; ...)
    - JSON с session-данными
    - «логин пароль» или «email:пароль»
    - одиночный токен
    - просто ник (@username)
    - «username | данные» — явное имя аккаунта
    """
    raw = (text or "").strip()
    result = {"auth_type": "", "username": "", "credentials": raw, "label": ""}
    if not raw:
        return result

    # явное имя через разделитель «|»
    username_override = ""
    if "|" in raw:
        left, right = raw.split("|", 1)
        if left.strip():
            username_override = clean_username(left)
            raw = right.strip()

    if _looks_like_json_session(raw):
        result.update(auth_type="token", credentials=raw)
    elif _looks_like_cookie(raw):
        result.update(auth_type="cookies", credentials=raw)
        email = EMAIL_RE.search(raw)
        if email and not username_override:
            username_override = username_from_email(email.group(0))
    else:
        parts = re.split(r"[\s:]+", raw)
        if len(parts) == 2 and (EMAIL_RE.fullmatch(parts[0]) or len(parts[0]) >= 3):
            # логин или e-mail + пароль
            is_email = "@" in parts[0]
            result.update(auth_type="email" if is_email else "login", credentials=f"{parts[0]} {parts[1]}")
            if not username_override:
                username_override = username_from_email(parts[0]) if is_email else parts[0]
        elif len(raw) >= 24 and " " not in raw:
            # длинная строка без пробелов — похоже на токен сессии
            result.update(auth_type="token", credentials=raw)
        else:
            # одиночное короткое значение — принимаем за ник
            result.update(auth_type="nick", credentials="", username=clean_username(raw))
            result["label"] = AUTH_TYPE_LABELS["nick"]
            return result

    result["username"] = username_override
    result["label"] = AUTH_TYPE_LABELS.get(result["auth_type"], result["auth_type"])
    return result


def describe(detected: dict) -> str:
    """Человекочитаемое описание результата определения."""
    if not detected.get("auth_type"):
        return "Не удалось определить формат данных."
    lines = [f"Формат определён: {detected['label']}"]
    if detected.get("username"):
        lines.append(f"Имя аккаунта: @{detected['username']}")
    else:
        lines.append("Имя аккаунта не найдено в данных — его нужно указать.")
    return "\n".join(lines)
