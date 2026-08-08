from __future__ import annotations

import re

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..db.database import session_scope
from ..db.models import Account, AccountEvent, HealthRecord, ProxyConfig
from ..db.helpers import get_settings
from ..fsm.states import AccGroup, AccNote, AccSearch, AccTags, AddAccount, AddBulk, AddProxy
from ..keyboards.common import back_btn, cancel_btn, confirm_kb
from ..screens import screen
from ..services import accounts as accounts_service
from ..services import action_log, auth_detect, cycles as cycles_service, error_log, health, safety
from ..texts import ru
from ..tiktok.factory import get_provider
from ..utils import esc, fmt_dt, fmt_num, health_color
from .common import show

router = Router(name="accounts")
provider = get_provider()

DAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

FILTER_LABELS = {
    "all": "Все аккаунты",
    "pinned": "📌 Закреплённые",
    "warn": "⚠️ С предупреждениями",
    "restricted": "🚨 С ограничениями",
    "low": "🔴 Здоровье ниже 60",
}


def _split_tags(raw: str) -> list[str]:
    return [t.strip() for t in (raw or "").split(",") if t.strip()]


def _apply_filter(accounts: list, mode: str, tag: str) -> list:
    if mode == "pinned":
        return [a for a in accounts if a["pinned"]]
    if mode == "warn":
        return [a for a in accounts if a["status"] == "warning"]
    if mode == "restricted":
        return [a for a in accounts if a["status"] in ("limited", "shadow", "banned")]
    if mode == "low":
        return [a for a in accounts if a["health"] < 60]
    if tag:
        return [a for a in accounts if tag in _split_tags(a["tags"])]
    return accounts


async def _all_tags(user_id: int) -> list[str]:
    async with session_scope() as session:
        rows = (await session.execute(
            Account.__table__.select().where(Account.user_id == user_id))).mappings().all()
    tags: set[str] = set()
    for row in rows:
        tags.update(_split_tags(row["tags"]))
    return sorted(tags)


# ------------------------------------------------------------------ список

@screen("acc_list")
async def render_list(message, user_id: int, mode: str = "all", tag: str = "") -> None:
    async with session_scope() as session:
        accounts = list(
            (
                await session.execute(
                    Account.__table__.select().where(Account.user_id == user_id).order_by(Account.id)
                )
            ).mappings().all()
        )
    filtered = _apply_filter(accounts, mode, tag)
    filtered.sort(key=lambda a: (not a["pinned"], a["id"]))

    header = FILTER_LABELS.get(mode) or f"🏷 Тег: {tag}"
    lines = [f"👤 <b>Аккаунты</b> — {header}", ""]
    if not accounts:
        lines.append("Аккаунты ещё не добавлены.")
    elif not filtered:
        lines.append("Под этот фильтр ничего не попадает.")

    builder = InlineKeyboardBuilder()
    for acc in filtered:
        pin = "📌 " if acc["pinned"] else ""
        tag_line = f" · 🏷 {esc(acc['tags'][:30])}" if acc["tags"] else ""
        group_line = f" · 👥 {esc(acc['group_name'])}" if acc["group_name"] else ""
        lines.append(
            f"{pin}{health_color(acc['health'])} @{esc(acc['username'])} — {ru.status_label(acc['status'])} "
            f"· {acc['health']}/100{group_line}{tag_line}"
        )
        builder.button(text=f"{pin}{health_color(acc['health'])} @{acc['username']}"[:60], callback_data=f"acc:view:{acc['id']}")
        builder.button(text=f"⚡ @{acc['username'][:20]}: действия", callback_data=f"acc:qmenu:{acc['id']}")
    builder.button(text="➕ Добавить аккаунт", callback_data="acc:add")
    builder.button(text="📦 Массовое добавление", callback_data="acc:addbulk")
    builder.button(text="🔍 Поиск", callback_data="acc:search")
    builder.button(text="🎛 Фильтры", callback_data="acc:filters")
    if accounts:
        builder.button(text="🔄 Обновить все", callback_data="acc:refresh_all")
    builder.add(back_btn("menu"))
    builder.adjust(2, 2, 2, 2, 1, 1)
    await show(message, "\n".join(lines), builder.as_markup())


# ------------------------------------------------------------------ фильтры

@router.callback_query(F.data == "acc:filters")
async def cb_filters(callback: CallbackQuery) -> None:
    builder = InlineKeyboardBuilder()
    for mode, label in FILTER_LABELS.items():
        builder.button(text=label, callback_data=f"acc:flt:{mode}")
    tags = await _all_tags(callback.from_user.id)
    for index, tag in enumerate(tags[:10]):
        builder.button(text=f"🏷 {tag}"[:60], callback_data=f"acc:flttag:{index}")
    builder.add(back_btn("acc_list"))
    builder.adjust(1)
    await show(callback.message, "🎛 <b>Фильтры списка аккаунтов</b>\n\nВыберите условие:", builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("acc:flt:"))
async def cb_flt(callback: CallbackQuery) -> None:
    mode = callback.data.split(":")[2]
    await render_list(callback.message, callback.from_user.id, mode=mode)
    await callback.answer()


@router.callback_query(F.data.startswith("acc:flttag:"))
async def cb_flt_tag(callback: CallbackQuery) -> None:
    index = int(callback.data.split(":")[2])
    tags = await _all_tags(callback.from_user.id)
    if 0 <= index < len(tags):
        await render_list(callback.message, callback.from_user.id, mode="tag", tag=tags[index])
    await callback.answer()


# ------------------------------------------------------------------ быстрые действия

@router.callback_query(F.data.startswith("acc:qmenu:"))
async def cb_qmenu(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is None:
            await callback.answer("Аккаунт не найден", show_alert=True)
            return
        pin_label = "📌 Открепить" if account.pinned else "📌 Закрепить вверху"
    builder = InlineKeyboardBuilder()
    builder.button(text="🔄 Обновить данные", callback_data=f"acc:refresh:{account_id}")
    builder.button(text="📤 Опубликовать", callback_data=f"acc:quick:{account_id}")
    builder.button(text="⏸ Пауза циклов аккаунта", callback_data=f"acc:pausecy:{account_id}")
    builder.button(text=pin_label, callback_data=f"acc:pin:{account_id}")
    builder.button(text="👤 Открыть карточку", callback_data=f"acc:view:{account_id}")
    builder.add(back_btn("acc_list"))
    builder.adjust(1)
    await show(callback.message, "⚡ <b>Быстрые действия</b>\n\nВыберите действие:", builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("acc:pin:"))
async def cb_pin(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is not None:
            account.pinned = not account.pinned
    await render_list(callback.message, callback.from_user.id)
    await callback.answer("Список обновлён")


@router.callback_query(F.data.startswith("acc:pausecy:"))
async def cb_pause_cycles(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        paused = await cycles_service.pause_for_account(session, account_id)
    if paused:
        await callback.message.answer("⏸ Приостановлены циклы: " + ", ".join(paused))
    else:
        await callback.message.answer("ℹ️ Активных циклов с этим аккаунтом нет.")
    await callback.answer()
    await action_log.log(callback.from_user.id, "account_pause_cycles", str(account_id))


# ------------------------------------------------------------------ карточка

async def build_card(session, account: Account) -> str:
    components = await health.last_components(session, account.id)
    if components is None:
        components = await health.compute_components(session, account)
    warnings = await session.scalar(health.active_warnings_count_query(account.id)) or 0
    st = await get_settings(session, account.user_id)
    pubs = await accounts_service.last_publications(session, account.id, 5)
    avg_views = accounts_service.account_avg_views(pubs) or account.avg_views
    avg_eng = accounts_service.account_avg_engagement(pubs) or account.avg_engagement

    proxy_line = "🚫 не подключён"
    if account.proxy is not None:
        status_icon = {"ok": "✅", "error": "❌"}.get(account.proxy.status, "❓")
        proxy_line = f"{esc(account.proxy.country)}, {ru.PROXY_TYPES.get(account.proxy.proxy_type, account.proxy.proxy_type)} {status_icon}"

    lines = [
        f"{'📌 ' if account.pinned else ''}👤 <b>Аккаунт @{esc(account.username)}</b>",
        "",
        f"📌 Статус: {ru.status_label(account.status)}" + (" · 🛠 режим восстановления" if account.recovery_mode else ""),
        f"💚 Здоровье: <b>{account.health}/100</b> {health_color(account.health)}",
        f"   🏃 Активность: {components['activity']}",
        f"   📤 Частота публикаций: {components['frequency']}",
        f"   🎬 Качество последних видео: {components['quality']}",
        f"   🚨 Признаки ограничений: {components['restrictions']}",
        f"⚠️ Активных предупреждений: {warnings}",
        f"📅 Добавлен: {fmt_dt(account.added_at)}",
        f"👥 Подписчики: {fmt_num(account.followers)}",
        f"👁 Средние просмотры: {fmt_num(avg_views)}",
        f"❤️ Средняя вовлечённость: {avg_eng:.1f}%",
        f"🎬 Опубликовано видео: {account.total_videos}",
        f"🕒 Последняя публикация: {fmt_dt(account.last_publish_at)}",
        f"🌍 Регион: {esc(account.region)}",
        f"🔐 Авторизация: {ru.auth_label(account.auth_type)}",
        f"🌐 Прокси: {proxy_line}",
    ]
    if account.group_name:
        lines.append(f"👥 Группа: {esc(account.group_name)}")
    if account.tags:
        lines.append(f"🏷 Теги: {esc(account.tags)}")
    lines += [
        "",
        "🛡 <b>Лимиты безопасной частоты:</b>",
        safety.safe_limits_text(st, account.recovery_mode),
    ]
    if account.note:
        lines.append(f"\n💬 Заметка: {esc(account.note)}")

    lines.append("\n📜 <b>Последние публикации:</b>")
    if pubs:
        lines.extend(accounts_service.format_history_line(p) for p in pubs)
    else:
        lines.append("Публикаций ещё не было.")

    events = list(
        (
            await session.execute(
                AccountEvent.__table__.select()
                .where(AccountEvent.account_id == account.id)
                .order_by(AccountEvent.id.desc())
                .limit(5)
            )
        ).mappings().all()
    )
    lines.append("\n🗂 <b>История ограничений и предупреждений:</b>")
    if events:
        for ev in events:
            mark = "" if ev["resolved"] else " (активно)"
            lines.append(f"• {fmt_dt(ev['created_at'])} — {esc(ev['text'])}{mark}")
    else:
        lines.append("Событий не зафиксировано.")
    return "\n".join(lines)


def card_kb(account_id: int, recovery: bool) -> InlineKeyboardBuilder:
    builder = InlineKeyboardBuilder()
    builder.button(text="🔄 Обновить данные", callback_data=f"acc:refresh:{account_id}")
    builder.button(text="📝 Заметка", callback_data=f"acc:note:{account_id}")
    builder.button(text="🏷 Теги и группа", callback_data=f"acc:tags:{account_id}")
    builder.button(text="🌐 Прокси", callback_data=f"acc:proxy:{account_id}")
    builder.button(text="📤 Быстрая публикация", callback_data=f"acc:quick:{account_id}")
    builder.button(text="🕒 Окна публикации", callback_data=f"acc:windows:{account_id}")
    builder.button(text="📈 Расширенная статистика", callback_data=f"acc:stats:{account_id}")
    if recovery:
        builder.button(text="✅ Выключить режим восстановления", callback_data=f"acc:recoff:{account_id}")
    else:
        builder.button(text="🛠 Режим восстановления", callback_data=f"acc:recovery:{account_id}")
    builder.button(text="🗑 Удалить аккаунт", callback_data=f"acc:del:{account_id}")
    builder.add(back_btn("acc_list"))
    builder.adjust(1)
    return builder


async def render_card(message, user_id: int, account_id: int) -> None:
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is None or account.user_id != user_id:
            await show(message, "Аккаунт не найден.")
            return
        text = await build_card(session, account)
        kb = card_kb(account_id, account.recovery_mode).as_markup()
    await show(message, text, kb)


@router.callback_query(F.data.startswith("acc:view:"))
async def cb_view(callback: CallbackQuery) -> None:
    await render_card(callback.message, callback.from_user.id, int(callback.data.split(":")[2]))
    await callback.answer()


# ------------------------------------------------------------------ обновление

@router.callback_query(F.data.startswith("acc:refresh:"))
async def cb_refresh(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    await callback.answer("Обновляю…")
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is None:
            return
        notes = await accounts_service.refresh_account(session, provider, account)
        if notes and account.status in ("warning", "limited", "shadow"):
            st = await get_settings(session, account.user_id)
            if st.auto_pause_on_warning:
                paused = await cycles_service.pause_for_account(session, account.id)
                if paused:
                    notes.append("Автоматически приостановлены циклы: " + ", ".join(paused))
        text = await build_card(session, account)
        kb = card_kb(account_id, account.recovery_mode).as_markup()
        username = account.username
    await show(callback.message, text, kb)
    if notes:
        await callback.message.answer("⚠️ " + "\n⚠️ ".join(notes))
    await action_log.log(callback.from_user.id, "account_refresh", username)


@router.callback_query(F.data == "acc:refresh_all")
async def cb_refresh_all(callback: CallbackQuery) -> None:
    await callback.answer("Обновляю все аккаунты…")
    async with session_scope() as session:
        accounts = list((await session.execute(
            Account.__table__.select().where(Account.user_id == callback.from_user.id))).mappings().all())
    progress = await callback.message.answer("🔄 Обновляю аккаунты…")
    total_notes = 0
    for index, row in enumerate(accounts, start=1):
        try:
            await progress.edit_text(f"🔄 Обновление {index}/{len(accounts)}: @{row['username']}…")
        except Exception:
            pass
        async with session_scope() as session:
            account = await session.get(Account, row["id"])
            if account is not None:
                notes = await accounts_service.refresh_account(session, provider, account)
                total_notes += len(notes)
    await render_list(callback.message, callback.from_user.id)
    try:
        await progress.edit_text(f"✅ Обновлено аккаунтов: {len(accounts)}, новых событий: {total_notes}")
    except Exception:
        await callback.message.answer(f"✅ Обновлено аккаунтов: {len(accounts)}, новых событий: {total_notes}")


# ------------------------------------------------------------------ добавление

@router.callback_query(F.data == "acc:add")
async def cb_add(callback: CallbackQuery, state: FSMContext) -> None:
    builder = InlineKeyboardBuilder()
    builder.button(text="🤖 Определить формат автоматически", callback_data="accadd:auto")
    builder.button(text=ru.AUTH_LABELS["email"], callback_data="accadd:auth:email")
    builder.button(text=ru.AUTH_LABELS["login"], callback_data="accadd:auth:login")
    builder.button(text=ru.AUTH_LABELS["cookies"], callback_data="accadd:auth:cookies")
    builder.button(text=ru.AUTH_LABELS["token"], callback_data="accadd:auth:token")
    builder.button(text="📱 Через QR-код", callback_data="accadd:qr")
    builder.button(text="📦 Массовое добавление", callback_data="acc:addbulk")
    builder.add(back_btn("acc_list"))
    builder.adjust(1)
    await show(
        callback.message,
        "🔐 <b>Добавление аккаунта</b>\n\n"
        "Поддерживаются: логин + пароль, e-mail + пароль, ник, cookie, session-данные и QR-код.\n"
        "Бот сам определяет формат данных, если выбрать автоопределение.\n\nШаг 1/3. Выберите способ:",
        builder.as_markup(),
    )
    await callback.answer()


async def render_add_proxy_step(message, note: str = "") -> None:
    data_note = f"\n\n{note}" if note else ""
    async with session_scope() as session:
        proxies = list(
            (await session.execute(
                ProxyConfig.__table__.select().where(ProxyConfig.user_id == message.from_user.id))).mappings().all()
        )
    builder = InlineKeyboardBuilder()
    for proxy in proxies:
        builder.button(
            text=f"🌐 {proxy['country']} · {ru.PROXY_TYPES.get(proxy['proxy_type'], proxy['proxy_type'])}",
            callback_data=f"accadd:proxy:{proxy['id']}",
        )
    builder.button(text="🚫 Без прокси", callback_data="accadd:proxy:0")
    builder.add(cancel_btn())
    builder.adjust(1)
    if hasattr(message, "chat"):
        await message.answer(f"Шаг 3/3. Выберите прокси для аккаунта:{data_note}", reply_markup=builder.as_markup())
    else:
        await show(message, f"Шаг 3/3. Выберите прокси для аккаунта:{data_note}", builder.as_markup())


@router.callback_query(F.data.startswith("accadd:auth:"))
async def cb_add_auth(callback: CallbackQuery, state: FSMContext) -> None:
    auth_type = callback.data.split(":")[2]
    await state.set_state(AddAccount.credentials)
    await state.update_data(auth_type=auth_type)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    if auth_type == "email":
        # для e-mail имя аккаунта не спрашиваем — создаём из адреса автоматически
        await show(
            callback.message,
            "🔐 <b>Добавление аккаунта</b>\n\nШаг 2/3. Отправьте сообщением:\n"
            + ru.AUTH_HINTS[auth_type],
            builder.as_markup(),
        )
    else:
        await show(
            callback.message,
            "🔐 <b>Добавление аккаунта</b>\n\nШаг 2/3. Отправьте сообщением:\n"
            "1️⃣ первая строка — имя аккаунта TikTok (например <code>my_account</code>)\n"
            f"2️⃣ вторая строка — данные авторизации.\n\n{ru.AUTH_HINTS[auth_type]}",
            builder.as_markup(),
        )
    await callback.answer()


@router.message(AddAccount.credentials)
async def add_credentials(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Нужен текстовый формат: первая строка — имя аккаунта, вторая — данные.")
        return
    data = await state.get_data()
    parts = message.text.strip().split("\n", 1)
    first, second = parts[0].strip(), (parts[1].strip() if len(parts) > 1 else "")
    if data.get("auth_type") == "email":
        # формат «e-mail пароль» — имя аккаунта создаём из адреса
        tokens = re.split(r"[\s:]+", message.text.strip())
        email_part = next((t for t in tokens if "@" in t), "")
        password_part = next((t for t in tokens if t != email_part and t), "")
        if not email_part or not password_part:
            await message.answer("Не вижу e-mail и пароль. Пример: <code>почта@домен.com пароль</code>")
            return
        username = auth_detect.username_from_email(email_part)
        credentials = f"{email_part} {password_part}"
        await state.update_data(username=username, credentials=credentials)
        await message.answer(f"✅ Имя аккаунта: @{username}")
        await render_add_proxy_step(message)
        return
    username = auth_detect.clean_username(first)
    credentials = second
    if not username or not credentials:
        await message.answer("Не вижу двух строк. Первая — имя аккаунта, вторая — данные авторизации.")
        return
    await state.update_data(username=username, credentials=credentials)
    await render_add_proxy_step(message)


# --------------------------------------------------- автоопределение формата

@router.callback_query(F.data == "accadd:auto")
async def cb_add_auto(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddAccount.auto)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "🤖 <b>Автоопределение формата</b>\n\n"
        "Отправьте данные любым удобным способом — бот сам поймёт формат:\n"
        "• cookie-строка (<code>sessionid=...; tt_webid=...</code>)\n"
        "• JSON с session-данными\n"
        "• <code>логин пароль</code> или <code>email:пароль</code>\n"
        "• session-токен одной строкой\n"
        "• просто ник (<code>@username</code>) — тогда предложу QR-вход\n\n"
        "💡 Имя аккаунта можно указать явно: <code>имя | данные</code>",
        builder.as_markup(),
    )
    await callback.answer()


async def _start_qr(message, state: FSMContext, username: str) -> None:
    """Имитация QR-входа: показываем код и ждём подтверждения."""
    await state.update_data(username=username, auth_type="qr", credentials=username)
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Готово, вход выполнен", callback_data="accadd:qr_ok")
    builder.add(cancel_btn())
    builder.adjust(1)
    text = (
        f"📱 <b>QR-вход для @{esc(username)}</b>\n\n"
        "1️⃣ Откройте TikTok на телефоне\n"
        "2️⃣ Профиль → «Сканер QR»\n"
        "3️⃣ Отсканируйте код ниже:\n\n"
        f"<code>TIKTOK-QR::{esc(username)}::{abs(hash(username)) % 10 ** 8:08d}</code>\n\n"
        "После подтверждения входа на телефоне нажмите «Готово»."
    )
    if hasattr(message, "edit_text"):
        await show(message, text, builder.as_markup())
    else:
        await message.answer(text, reply_markup=builder.as_markup())


@router.message(AddAccount.auto)
async def add_auto_data(message: Message, state: FSMContext) -> None:
    detected = auth_detect.detect_format(message.text or "")
    if not detected.get("auth_type"):
        await message.answer("🤔 Не смог определить формат. Пришлите cookie, логин+пароль, токен или ник.")
        return
    if detected["auth_type"] == "nick":
        await _start_qr(message, state, detected["username"])
        return
    if not detected["username"]:
        await state.update_data(auth_type=detected["auth_type"], credentials=detected["credentials"])
        await state.set_state(AddAccount.username)
        builder = InlineKeyboardBuilder()
        builder.add(cancel_btn())
        await message.answer(
            f"✅ {detected['label']}\n\nНе нашёл имя аккаунта в данных. Отправьте ник TikTok сообщением:",
            reply_markup=builder.as_markup(),
        )
        return
    await state.update_data(
        auth_type=detected["auth_type"], credentials=detected["credentials"], username=detected["username"]
    )
    await message.answer(f"✅ {auth_detect.describe(detected)}")
    await render_add_proxy_step(message)


@router.message(AddAccount.username)
async def add_username(message: Message, state: FSMContext) -> None:
    username = auth_detect.clean_username(message.text or "")
    if not username:
        await message.answer("Пришлите имя аккаунта текстом.")
        return
    await state.update_data(username=username)
    await render_add_proxy_step(message)


@router.callback_query(F.data == "accadd:qr")
async def cb_add_qr(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddAccount.qr_wait)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(callback.message, "📱 Отправьте ник TikTok, который хотите добавить через QR-код:", builder.as_markup())
    await callback.answer()


@router.message(AddAccount.qr_wait)
async def qr_username(message: Message, state: FSMContext) -> None:
    username = auth_detect.clean_username(message.text or "")
    if not username:
        await message.answer("Пришлите ник текстом.")
        return
    await _start_qr(message, state, username)


@router.callback_query(F.data == "accadd:qr_ok")
async def cb_qr_ok(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("username"):
        await callback.answer("Сначала укажите ник", show_alert=True)
        return
    await render_add_proxy_step(callback.message)
    await callback.answer()


# ------------------------------------------------------------- выбор прокси и создание

@router.callback_query(F.data.startswith("accadd:proxy:"))
async def cb_add_proxy(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("username"):
        await callback.answer("Сначала отправьте данные аккаунта", show_alert=True)
        return
    await callback.answer("Подключаю…")
    proxy_id = int(callback.data.split(":")[2])

    proxy_address = None
    async with session_scope() as session:
        if proxy_id:
            proxy = await session.get(ProxyConfig, proxy_id)
            if proxy is not None:
                proxy_address = proxy.address or None

        ok, msg = await provider.authorize(data["auth_type"], data["credentials"], proxy_address)
        if not ok:
            await state.clear()
            await error_log.log_error(
                callback.from_user.id, "auth", str(msg), context=f"добавление @{data['username']}"
            )
            builder = InlineKeyboardBuilder()
            builder.button(text="🔁 Попробовать снова", callback_data="acc:add")
            builder.add(back_btn("acc_list"))
            builder.adjust(1)
            await show(callback.message, f"❌ Не удалось войти: {esc(msg)}", builder.as_markup())
            await action_log.log(callback.from_user.id, "account_add_failed", data["username"])
            return

        profile = await provider.fetch_profile(data["username"])
        account = Account(
            user_id=callback.from_user.id,
            username=data["username"],
            auth_type=data["auth_type"],
            credentials=data["credentials"],
            region=profile.region,
            followers=profile.followers,
            total_videos=profile.total_videos,
            avg_views=profile.avg_views,
            avg_engagement=profile.avg_engagement,
            last_publish_at=profile.last_publish_at,
            proxy_id=proxy_id or None,
        )
        session.add(account)
        await session.flush()
        await health.recalc_account(session, account)
        session.add(AccountEvent(account_id=account.id, kind="info", text="Аккаунт добавлен в бот"))
        text = await build_card(session, account)
        kb = card_kb(account.id, account.recovery_mode).as_markup()
    await state.clear()
    await show(callback.message, f"✅ Аккаунт @{esc(data['username'])} добавлен! Базовые характеристики собраны.\n\n{text}", kb)
    await action_log.log(callback.from_user.id, "account_add", data["username"])


# ------------------------------------------------------------------ массовое добавление

@router.callback_query(F.data == "acc:addbulk")
async def cb_add_bulk(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddBulk.text)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "📦 <b>Массовое добавление аккаунтов</b>\n\n"
        "Отправьте список — по одному аккаунту на строку, в любом формате:\n"
        "• <code>имя | cookie-строка</code>\n"
        "• <code>email пароль</code>\n"
        "• <code>имя | session-токен</code>\n\n"
        "Строки с одними никами пропускаются (для них нужен QR-вход).",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(AddBulk.text)
async def bulk_text(message: Message, state: FSMContext) -> None:
    lines = [line.strip() for line in (message.text or "").split("\n") if line.strip()]
    if not lines:
        await message.answer("Список пуст. Пришлите хотя бы одну строку.")
        return
    await state.clear()

    async with session_scope() as session:
        default_proxy = (await session.execute(
            ProxyConfig.__table__.select().where(
                ProxyConfig.user_id == message.from_user.id, ProxyConfig.is_default == True  # noqa: E712
            )
        )).mappings().first()
        proxy_address = default_proxy["address"] if default_proxy else None
        default_proxy_id = default_proxy["id"] if default_proxy else None

    progress = await message.answer(f"⏳ Массовое добавление: 0/{len(lines)}…")
    results: list[str] = []
    added = 0
    for index, line in enumerate(lines, start=1):
        try:
            await progress.edit_text(f"⏳ Массовое добавление: {index}/{len(lines)}…")
        except Exception:
            pass
        detected = auth_detect.detect_format(line)
        if not detected["auth_type"] or detected["auth_type"] == "nick":
            results.append(f"⚠️ «{esc(line[:40])}» — ник или неопознанный формат, пропущено (нужен QR)")
            continue
        username = detected["username"] or f"user_{index}"
        ok, msg = await provider.authorize(detected["auth_type"], detected["credentials"], proxy_address)
        if not ok:
            await error_log.log_error(message.from_user.id, "auth", str(msg), context=f"массовое добавление @{username}")
            results.append(f"❌ @{esc(username)}: {esc(str(msg)[:80])}")
            continue
        async with session_scope() as session:
            profile = await provider.fetch_profile(username)
            account = Account(
                user_id=message.from_user.id,
                username=username,
                auth_type=detected["auth_type"],
                credentials=detected["credentials"],
                region=profile.region,
                followers=profile.followers,
                total_videos=profile.total_videos,
                avg_views=profile.avg_views,
                avg_engagement=profile.avg_engagement,
                last_publish_at=profile.last_publish_at,
                proxy_id=default_proxy_id,
            )
            session.add(account)
            await session.flush()
            await health.recalc_account(session, account)
            session.add(AccountEvent(account_id=account.id, kind="info", text="Аккаунт добавлен массово"))
        added += 1
        results.append(f"✅ @{esc(username)}")

    await action_log.log(message.from_user.id, "account_bulk_add", f"added={added}, total={len(lines)}")
    await render_list(message, message.from_user.id)
    summary = "\n".join(results[:30])
    await message.answer(f"📦 <b>Готово: добавлено {added} из {len(lines)}</b>\n\n{summary}")


# ------------------------------------------------------------------ заметка

@router.callback_query(F.data.startswith("acc:note:"))
async def cb_note(callback: CallbackQuery, state: FSMContext) -> None:
    account_id = int(callback.data.split(":")[2])
    await state.set_state(AccNote.text)
    await state.update_data(account_id=account_id)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "📝 Отправьте развёрнутую заметку / внутренний комментарий для аккаунта:",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(AccNote.text)
async def note_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    account_id = data.get("account_id")
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is not None:
            account.note = (message.text or "").strip()
    await state.clear()
    await render_card(message, message.from_user.id, account_id)


# ------------------------------------------------------------------ теги и группа

@router.callback_query(F.data.startswith("acc:tags:"))
async def cb_tags(callback: CallbackQuery, state: FSMContext) -> None:
    account_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is None:
            await callback.answer("Аккаунт не найден", show_alert=True)
            return
        current = f"\n\nСейчас:\n🏷 Теги: {esc(account.tags) or '—'}\n👥 Группа: {esc(account.group_name) or '—'}"
    builder = InlineKeyboardBuilder()
    builder.button(text="👥 Изменить группу", callback_data=f"acc:group:{account_id}")
    builder.add(cancel_btn())
    await state.set_state(AccTags.text)
    await state.update_data(account_id=account_id)
    await show(
        callback.message,
        f"🏷 Отправьте теги через запятую (например <code>основные, прогрев</code>).{current}",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(AccTags.text)
async def tags_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    account_id = data.get("account_id")
    tags = ", ".join(_split_tags(message.text or ""))
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is not None:
            account.tags = tags
    await state.clear()
    await render_card(message, message.from_user.id, account_id)


@router.callback_query(F.data.startswith("acc:group:"))
async def cb_group(callback: CallbackQuery, state: FSMContext) -> None:
    account_id = int(callback.data.split(":")[2])
    await state.set_state(AccGroup.text)
    await state.update_data(account_id=account_id)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "👥 Отправьте название группы (например <code>основные</code>, <code>тестовые</code>, <code>восстановление</code>):",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(AccGroup.text)
async def group_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    account_id = data.get("account_id")
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is not None:
            account.group_name = (message.text or "").strip()[:64]
    await state.clear()
    await render_card(message, message.from_user.id, account_id)


# ------------------------------------------------------------------ поиск

@router.callback_query(F.data == "acc:search")
async def cb_search(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AccSearch.text)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(callback.message, "🔍 Отправьте текст для поиска по аккаунтам (ник, заметка, теги, группа):", builder.as_markup())
    await callback.answer()


@router.message(AccSearch.text)
async def search_text(message: Message, state: FSMContext) -> None:
    query = (message.text or "").strip().lower().lstrip("@")
    await state.clear()
    if not query:
        await render_list(message, message.from_user.id)
        return
    async with session_scope() as session:
        accounts = list(
            (await session.execute(
                Account.__table__.select().where(Account.user_id == message.from_user.id))).mappings().all()
        )
    found = [
        a for a in accounts
        if query in (a["username"] or "").lower()
        or query in (a["note"] or "").lower()
        or query in (a["tags"] or "").lower()
        or query in (a["group_name"] or "").lower()
    ]
    lines = [f"🔍 <b>Результаты поиска</b> «{esc(query)}»", ""]
    builder = InlineKeyboardBuilder()
    if not found:
        lines.append("Ничего не найдено.")
    for acc in found:
        lines.append(f"{health_color(acc['health'])} @{esc(acc['username'])} — {acc['health']}/100")
        builder.button(text=f"@{acc['username']}"[:60], callback_data=f"acc:view:{acc['id']}")
    builder.add(back_btn("acc_list"))
    builder.adjust(1)
    await show(message, "\n".join(lines), builder.as_markup())
    await action_log.log(message.from_user.id, "search", query)


# ------------------------------------------------------------------ прокси

@router.callback_query(F.data.startswith("acc:proxy:"))
async def cb_proxy(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        proxies = list(
            (await session.execute(ProxyConfig.__table__.select().where(ProxyConfig.user_id == callback.from_user.id))).mappings().all()
        )
    builder = InlineKeyboardBuilder()
    for proxy in proxies:
        builder.button(
            text=f"🌐 {proxy['country']} · {ru.PROXY_TYPES.get(proxy['proxy_type'], proxy['proxy_type'])}",
            callback_data=f"acc:setproxy:{account_id}:{proxy['id']}",
        )
    builder.button(text="🚫 Отключить прокси", callback_data=f"acc:setproxy:{account_id}:0")
    builder.button(text="➕ Добавить прокси", callback_data=f"acc:proxyadd:{account_id}")
    builder.button(text="⬅️ К карточке", callback_data=f"acc:view:{account_id}")
    builder.adjust(1)
    await show(callback.message, "🌐 <b>Прокси аккаунта</b>\n\nВыберите прокси:", builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("acc:proxyadd:"))
async def cb_proxy_add(callback: CallbackQuery, state: FSMContext) -> None:
    account_id = int(callback.data.split(":")[2])
    await state.set_state(AddProxy.text)
    await state.update_data(account_id=account_id)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "🌐 Отправьте прокси одной строкой в формате:\n<code>страна;тип;адрес</code>\n"
        "Тип: residential, mobile или datacenter.\nПример: <code>US;residential;user:pass@host:8000</code>",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(AddProxy.text)
async def proxy_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    account_id = data.get("account_id")
    parts = (message.text or "").split(";")
    if len(parts) != 3:
        await message.answer("Формат: <code>страна;тип;адрес</code>")
        return
    country, proxy_type, address = (p.strip() for p in parts)
    if proxy_type not in ru.PROXY_TYPES:
        await message.answer("Тип должен быть: residential, mobile или datacenter.")
        return
    async with session_scope() as session:
        session.add(ProxyConfig(user_id=message.from_user.id, country=country or "—", proxy_type=proxy_type, address=address))
    await state.clear()
    if data.get("from_settings"):
        from .settings import render_proxies

        await message.answer("✅ Прокси добавлен.")
        await render_proxies(message, message.from_user.id)
        return
    await message.answer("✅ Прокси добавлен. Теперь выберите его в списке.")
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is not None:
            proxies = list(
                (await session.execute(ProxyConfig.__table__.select().where(ProxyConfig.user_id == message.from_user.id))).mappings().all()
            )
    builder = InlineKeyboardBuilder()
    for proxy in proxies:
        builder.button(
            text=f"🌐 {proxy['country']} · {ru.PROXY_TYPES.get(proxy['proxy_type'], proxy['proxy_type'])}",
            callback_data=f"acc:setproxy:{account_id}:{proxy['id']}",
        )
    builder.button(text="⬅️ К карточке", callback_data=f"acc:view:{account_id}")
    builder.adjust(1)
    await message.answer("🌐 Выберите прокси:", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("acc:setproxy:"))
async def cb_set_proxy(callback: CallbackQuery) -> None:
    _, _, acc_id, proxy_id = callback.data.split(":")
    async with session_scope() as session:
        account = await session.get(Account, int(acc_id))
        if account is not None:
            account.proxy_id = int(proxy_id) or None
    await render_card(callback.message, callback.from_user.id, int(acc_id))
    await callback.answer("Прокси обновлён")


# ------------------------------------------------------- окна и статистика

@router.callback_query(F.data.startswith("acc:windows:"))
async def cb_windows(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is None:
            await callback.answer("Аккаунт не найден", show_alert=True)
            return
        username = account.username
    await callback.answer("Анализирую активность аудитории…")
    windows = await provider.fetch_audience_activity(username)
    lines = [f"🕒 <b>Лучшие окна публикации для @{esc(username)}</b>", "", "На основе истории активности аудитории:", ""]
    for w in windows[:5]:
        lines.append(f"• {DAYS[w.day]} {w.hour:02d}:00 — активность {w.score}/100 {'🔥' if w.score >= 80 else ''}")
    lines.append("\n💡 Цикл может публиковать видео в эти окна — задайте время в расписании цикла.")
    builder = InlineKeyboardBuilder()
    builder.button(text="⬅️ К карточке", callback_data=f"acc:view:{account_id}")
    await show(callback.message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data.startswith("acc:stats:"))
async def cb_stats(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is None:
            await callback.answer("Аккаунт не найден", show_alert=True)
            return
        records = list(
            (
                await session.execute(
                    HealthRecord.__table__.select()
                    .where(HealthRecord.account_id == account_id)
                    .order_by(HealthRecord.id.desc())
                    .limit(7)
                )
            ).mappings().all()
        )
        pubs = await accounts_service.last_publications(session, account_id, 10)
        events = list(
            (
                await session.execute(
                    AccountEvent.__table__.select()
                    .where(AccountEvent.account_id == account_id)
                    .order_by(AccountEvent.id.desc())
                    .limit(10)
                )
            ).mappings().all()
        )
    lines = [f"📈 <b>Расширенная статистика @{esc(account.username)}</b>", "", "💚 Динамика здоровья (последние замеры):"]
    for record in reversed(records):
        reason = f" — {esc(record['reason'][:90])}" if record["reason"] else ""
        lines.append(f"• {fmt_dt(record['created_at'])} — {record['score']}/100{reason}")
    if not records:
        lines.append("Замеров пока нет.")
    lines.append("\n📜 Публикации с метриками:")
    if pubs:
        lines.extend(accounts_service.format_history_line(p) for p in pubs)
    else:
        lines.append("Публикаций ещё не было.")
    lines.append("\n🗂 События:")
    if events:
        for ev in events:
            lines.append(f"• {fmt_dt(ev['created_at'])} — {esc(ev['text'])}")
    else:
        lines.append("Событий не зафиксировано.")
    builder = InlineKeyboardBuilder()
    builder.button(text="⬅️ К карточке", callback_data=f"acc:view:{account_id}")
    await show(callback.message, "\n".join(lines), builder.as_markup())
    await callback.answer()


# -------------------------------------------------------- восстановление

@router.callback_query(F.data.startswith("acc:recovery:") | F.data.startswith("acc:recoff:"))
async def cb_recovery(callback: CallbackQuery) -> None:
    enable = callback.data.startswith("acc:recovery:")
    account_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        account = await session.get(Account, account_id)
        if account is not None:
            accounts_service.set_recovery_mode(session, account, enable)
    await render_card(callback.message, callback.from_user.id, account_id)
    await callback.answer("Режим восстановления включён" if enable else "Режим восстановления выключен")
    await action_log.log(callback.from_user.id, "recovery_mode", f"{account_id}:{'on' if enable else 'off'}")


# ------------------------------------------------------------------ удаление

@router.callback_query(F.data.startswith("acc:del:"))
async def cb_del(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    await show(
        callback.message,
        "⚠️ <b>Удалить аккаунт?</b>\n\nБудут удалены его публикации, история и связи с циклами. Действие необратимо.",
        confirm_kb(f"acc:delok:{account_id}", "acc_list"),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("acc:delok:"))
async def cb_del_ok(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        await accounts_service.delete_account(session, account_id)
    await render_list(callback.message, callback.from_user.id)
    await callback.answer("Аккаунт удалён")
    await action_log.log(callback.from_user.id, "account_delete", str(account_id))


# ------------------------------------------------------------ быстрая публикация

@router.callback_query(F.data.startswith("acc:quick:"))
async def cb_quick(callback: CallbackQuery, state: FSMContext) -> None:
    from .upload import start_upload

    account_id = int(callback.data.split(":")[2])
    await start_upload(callback, state, prefilled_accounts=[account_id], prefilled_videos=None)
