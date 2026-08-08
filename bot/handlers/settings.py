from __future__ import annotations

import json
from io import BytesIO

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..db.database import session_scope
from ..db.models import Combo, DescriptionTemplate, HashtagSet, ProxyConfig, SafetyPreset
from ..db.helpers import get_settings
from ..fsm.states import (
    AddCombo,
    AddHashtagSet,
    AddPreset,
    AddProxy,
    AddTemplate,
    EditTemplate,
    ImportData,
    SetMetricOffsets,
    SetTimezone,
)
from ..keyboards.common import back_btn, cancel_btn, confirm_kb
from ..screens import screen
from ..services import notifier, portable
from ..services.notifier import TOGGLE_LABELS
from ..texts import ru
from ..utils import esc
from .common import show

router = Router(name="settings")

TIMEZONES = [
    "Europe/Kaliningrad", "Europe/Moscow", "Europe/Samara", "Asia/Yekaterinburg",
    "Asia/Novosibirsk", "Asia/Krasnoyarsk", "Asia/Irkutsk", "Asia/Vladivostok",
    "Europe/Kiev", "Asia/Almaty", "Europe/Berlin", "America/New_York",
]


# ------------------------------------------------------------------ главный экран

@screen("settings")
async def render_settings(message, user_id: int) -> None:
    async with session_scope() as session:
        st = await get_settings(session, user_id)
        tz = st.timezone
    builder = InlineKeyboardBuilder()
    builder.button(text="🔔 Уведомления", callback_data="set:notif")
    builder.button(text="🌐 Прокси по умолчанию", callback_data="set:proxy")
    builder.button(text=f"🕒 Часовой пояс: {tz.split('/')[-1]}", callback_data="set:tz")
    builder.button(text="📝 Шаблоны описаний", callback_data="set:tpl")
    builder.button(text="#️⃣ Наборы хештегов", callback_data="set:hs")
    builder.button(text="⭐ Связки под рекомендации", callback_data="set:combo")
    builder.button(text="🧠 Умные рекомендации", callback_data="set:smart")
    builder.button(text="🛡 Безопасность и лимиты", callback_data="set:safety")
    builder.button(text="🎛 Пресеты безопасности", callback_data="set:presets")
    builder.button(text="📊 Сбор метрик", callback_data="set:metrics")
    builder.button(text="💾 Импорт / экспорт", callback_data="set:data")
    builder.button(text="🕘 Последние параметры", callback_data="set:last")
    builder.add(back_btn("menu"))
    builder.adjust(2, 1, 2, 2, 2, 2, 1)
    await show(message, "⚙️ <b>Настройки</b>\n\nВыберите подраздел:", builder.as_markup())


# ------------------------------------------------------------------ уведомления

async def render_notif(message, user_id: int) -> None:
    async with session_scope() as session:
        st = await get_settings(session, user_id)
        values = {key: getattr(st, field) for key, field in notifier.TOGGLES.items()}
        level = st.notify_level or "detailed"
    builder = InlineKeyboardBuilder()
    lines = ["🔔 <b>Уведомления</b>", "", f"Уровень подробности: {notifier.LEVEL_LABELS.get(level, level)}", ""]
    for key, label in notifier.LEVEL_LABELS.items():
        mark = "✅" if key == level else "⬜"
        builder.button(text=f"{mark} {label}", callback_data=f"set:level:{key}")
    lines.append("Тонкая настройка категорий:")
    lines.append("")
    for key, label in TOGGLE_LABELS.items():
        mark = "✅" if values[key] else "⬜"
        lines.append(f"{mark} {label}")
        builder.button(text=f"{mark} {label}", callback_data=f"set:tgl:{key}")
    builder.add(back_btn("settings"))
    builder.adjust(1)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data == "set:notif")
async def cb_notif(callback: CallbackQuery) -> None:
    await render_notif(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data.startswith("set:level:"))
async def cb_level(callback: CallbackQuery) -> None:
    level = callback.data.split(":")[2]
    if level not in notifier.LEVEL_KINDS:
        await callback.answer("Неизвестный уровень", show_alert=True)
        return
    async with session_scope() as session:
        st = await get_settings(session, callback.from_user.id)
        st.notify_level = level
    await render_notif(callback.message, callback.from_user.id)
    await callback.answer(f"Уровень: {notifier.LEVEL_LABELS[level]}")


@router.callback_query(F.data.startswith("set:tgl:"))
async def cb_toggle(callback: CallbackQuery) -> None:
    key = callback.data.split(":")[2]
    field = notifier.TOGGLES.get(key) or ("auto_pause_on_warning" if key == "auto_pause" else None)
    if field is None:
        await callback.answer("Неизвестный параметр", show_alert=True)
        return
    async with session_scope() as session:
        st = await get_settings(session, callback.from_user.id)
        setattr(st, field, not getattr(st, field))
    if key == "auto_pause":
        await render_safety(callback.message, callback.from_user.id)
    else:
        await render_notif(callback.message, callback.from_user.id)
    await callback.answer()


# ------------------------------------------------------------------ прокси

async def render_proxies(message, user_id: int) -> None:
    async with session_scope() as session:
        proxies = list(
            (await session.execute(ProxyConfig.__table__.select().where(ProxyConfig.user_id == user_id))).mappings().all()
        )
    lines = ["🌐 <b>Прокси по умолчанию</b>", ""]
    if not proxies:
        lines.append("Прокси не добавлены.")
    builder = InlineKeyboardBuilder()
    for proxy in proxies:
        star = " ⭐" if proxy["is_default"] else ""
        label = f"🌐 {proxy['country']} · {ru.PROXY_TYPES.get(proxy['proxy_type'], proxy['proxy_type'])}{star}"
        lines.append(f"{label} — статус: {'✅' if proxy['status'] == 'ok' else '❌'}")
        builder.button(text=f"⭐ По умолчанию: {proxy['country']}", callback_data=f"set:proxydef:{proxy['id']}")
        builder.button(text=f"🗑 Удалить: {proxy['country']}", callback_data=f"set:proxydel:{proxy['id']}")
    builder.button(text="➕ Добавить прокси", callback_data="set:proxyadd")
    builder.add(back_btn("settings"))
    builder.adjust(1)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data == "set:proxy")
async def cb_proxy(callback: CallbackQuery) -> None:
    await render_proxies(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data.startswith("set:proxydef:"))
async def cb_proxy_default(callback: CallbackQuery) -> None:
    proxy_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        proxies = list(
            (await session.execute(ProxyConfig.__table__.select().where(ProxyConfig.user_id == callback.from_user.id))).mappings().all()
        )
        for row in proxies:
            proxy = await session.get(ProxyConfig, row["id"])
            proxy.is_default = proxy.id == proxy_id
    await render_proxies(callback.message, callback.from_user.id)
    await callback.answer("Прокси по умолчанию обновлён")


@router.callback_query(F.data.startswith("set:proxydel:"))
async def cb_proxy_del(callback: CallbackQuery) -> None:
    proxy_id = int(callback.data.split(":")[2])
    await show(
        callback.message,
        "⚠️ Удалить этот прокси? Аккаунты, где он подключён, останутся без прокси.",
        confirm_kb(f"set:proxydelok:{proxy_id}", "settings"),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("set:proxydelok:"))
async def cb_proxy_del_ok(callback: CallbackQuery) -> None:
    proxy_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        from ..db.models import Account

        proxy = await session.get(ProxyConfig, proxy_id)
        if proxy is not None:
            accounts = (await session.execute(Account.__table__.select().where(Account.proxy_id == proxy_id))).mappings().all()
            for row in accounts:
                account = await session.get(Account, row["id"])
                account.proxy_id = None
            await session.delete(proxy)
    await render_proxies(callback.message, callback.from_user.id)
    await callback.answer("Прокси удалён")


@router.callback_query(F.data == "set:proxyadd")
async def cb_proxy_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddProxy.text)
    await state.update_data(from_settings=True)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "🌐 Отправьте прокси одной строкой в формате:\n<code>страна;тип;адрес</code>\n"
        "Тип: residential, mobile или datacenter.",
        builder.as_markup(),
    )
    await callback.answer()


# ------------------------------------------------------------------ часовой пояс

@router.callback_query(F.data == "set:tz")
async def cb_tz(callback: CallbackQuery, state: FSMContext) -> None:
    builder = InlineKeyboardBuilder()
    for index, tz in enumerate(TIMEZONES):
        builder.button(text=tz, callback_data=f"set:tzset:{index}")
    builder.button(text="✏️ Ввести вручную", callback_data="set:tzmanual")
    builder.add(back_btn("settings"))
    builder.adjust(2)
    await show(callback.message, "🕒 <b>Часовой пояс</b>\n\nИспользуется для расписаний и дайджестов:", builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("set:tzset:"))
async def cb_tz_set(callback: CallbackQuery) -> None:
    index = int(callback.data.split(":")[2])
    tz = TIMEZONES[index] if 0 <= index < len(TIMEZONES) else "Europe/Moscow"
    async with session_scope() as session:
        st = await get_settings(session, callback.from_user.id)
        st.timezone = tz
    await render_settings(callback.message, callback.from_user.id)
    await callback.answer(f"Часовой пояс: {tz}")


@router.callback_query(F.data == "set:tzmanual")
async def cb_tz_manual(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(SetTimezone.text)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(callback.message, "🕒 Отправьте часовой пояс, например <code>Asia/Tashkent</code>:", builder.as_markup())
    await callback.answer()


@router.message(SetTimezone.text)
async def tz_text(message: Message, state: FSMContext) -> None:
    tz = (message.text or "").strip()
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(tz)
    except Exception:
        await message.answer("Не могу распознать такой часовой пояс. Пример: <code>Europe/Moscow</code>")
        return
    async with session_scope() as session:
        st = await get_settings(session, message.from_user.id)
        st.timezone = tz
    await state.clear()
    await render_settings(message, message.from_user.id)


# ------------------------------------------------------------------ шаблоны

async def render_templates(message, user_id: int) -> None:
    async with session_scope() as session:
        templates = list(
            (await session.execute(DescriptionTemplate.__table__.select().where(DescriptionTemplate.user_id == user_id))).mappings().all()
        )
    lines = ["📝 <b>Библиотека шаблонов описаний</b>", ""]
    if not templates:
        lines.append("Шаблонов пока нет. Поддерживаются переменные {date}, {day} и свои {переменные}.")
    builder = InlineKeyboardBuilder()
    for tpl in templates:
        lines.append(f"• {esc(tpl['name'])}")
        builder.button(text=f"✏️ {tpl['name']}", callback_data=f"set:tpledit:{tpl['id']}")
        builder.button(text=f"🗑 {tpl['name']}", callback_data=f"set:tpldel:{tpl['id']}")
    builder.button(text="➕ Добавить шаблон", callback_data="set:tpladd")
    builder.add(back_btn("settings"))
    builder.adjust(2)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data == "set:tpl")
async def cb_tpl(callback: CallbackQuery) -> None:
    await render_templates(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data == "set:tpladd")
async def cb_tpl_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddTemplate.text)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "📝 Отправьте шаблон сообщением:\n1 строка — название, далее — текст.\n"
        "Пример:\n<code>Прогрев\nСмотри до конца 🔥 {date}</code>",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(AddTemplate.text)
async def tpl_add_text(message: Message, state: FSMContext) -> None:
    from ..services.templates import parse_named_text

    name, body = parse_named_text(message.text or "")
    if not name or not body:
        await message.answer("Нужно две части: название (1 строка) и текст.")
        return
    async with session_scope() as session:
        session.add(DescriptionTemplate(user_id=message.from_user.id, name=name, text=body))
    await state.clear()
    await render_templates(message, message.from_user.id)


@router.callback_query(F.data.startswith("set:tpledit:"))
async def cb_tpl_edit(callback: CallbackQuery, state: FSMContext) -> None:
    tpl_id = int(callback.data.split(":")[2])
    await state.set_state(EditTemplate.text)
    await state.update_data(tpl_id=tpl_id)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(callback.message, "✏️ Отправьте новое содержимое: 1 строка — название, далее — текст.", builder.as_markup())
    await callback.answer()


@router.message(EditTemplate.text)
async def tpl_edit_text(message: Message, state: FSMContext) -> None:
    from ..services.templates import parse_named_text

    data = await state.get_data()
    name, body = parse_named_text(message.text or "")
    async with session_scope() as session:
        tpl = await session.get(DescriptionTemplate, data.get("tpl_id"))
        if tpl is not None:
            tpl.name = name or tpl.name
            tpl.text = body or tpl.text
    await state.clear()
    await render_templates(message, message.from_user.id)


@router.callback_query(F.data.startswith("set:tpldel:"))
async def cb_tpl_del(callback: CallbackQuery) -> None:
    tpl_id = int(callback.data.split(":")[2])
    await show(callback.message, "⚠️ Удалить шаблон?", confirm_kb(f"set:tpldelok:{tpl_id}", "settings"))
    await callback.answer()


@router.callback_query(F.data.startswith("set:tpldelok:"))
async def cb_tpl_del_ok(callback: CallbackQuery) -> None:
    tpl_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        tpl = await session.get(DescriptionTemplate, tpl_id)
        if tpl is not None:
            await session.delete(tpl)
    await render_templates(callback.message, callback.from_user.id)
    await callback.answer("Шаблон удалён")


# ------------------------------------------------------------------ наборы хештегов

async def render_hashtags(message, user_id: int) -> None:
    async with session_scope() as session:
        sets = list(
            (await session.execute(HashtagSet.__table__.select().where(HashtagSet.user_id == user_id))).mappings().all()
        )
    lines = ["#️⃣ <b>Наборы хештегов</b>", ""]
    if not sets:
        lines.append("Наборов пока нет.")
    builder = InlineKeyboardBuilder()
    for tag_set in sets:
        lines.append(f"• {esc(tag_set['name'])}: {esc(tag_set['hashtags'][:60])}")
        builder.button(text=f"🗑 {tag_set['name']}", callback_data=f"set:hsdel:{tag_set['id']}")
    builder.button(text="➕ Добавить набор", callback_data="set:hsadd")
    builder.add(back_btn("settings"))
    builder.adjust(2)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data == "set:hs")
async def cb_hs(callback: CallbackQuery) -> None:
    await render_hashtags(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data == "set:hsadd")
async def cb_hs_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddHashtagSet.text)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "#️⃣ Отправьте набор: 1 строка — название, далее — хештеги через пробел.\n"
        "Пример:\n<code>Общие\n#рек #fyp #viral</code>",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(AddHashtagSet.text)
async def hs_add_text(message: Message, state: FSMContext) -> None:
    from ..services.templates import parse_named_text

    name, body = parse_named_text(message.text or "")
    if not name or not body:
        await message.answer("Нужно две части: название и хештеги.")
        return
    async with session_scope() as session:
        session.add(HashtagSet(user_id=message.from_user.id, name=name, hashtags=body))
    await state.clear()
    await render_hashtags(message, message.from_user.id)


@router.callback_query(F.data.startswith("set:hsdel:"))
async def cb_hs_del(callback: CallbackQuery) -> None:
    hs_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        tag_set = await session.get(HashtagSet, hs_id)
        if tag_set is not None:
            await session.delete(tag_set)
    await render_hashtags(callback.message, callback.from_user.id)
    await callback.answer("Набор удалён")


# ------------------------------------------------------------------ связки

async def render_combos(message, user_id: int) -> None:
    async with session_scope() as session:
        combos = list(
            (await session.execute(Combo.__table__.select().where(Combo.user_id == user_id))).mappings().all()
        )
    lines = ["⭐ <b>Рабочие связки под рекомендации</b>", "", "Связка = описание + хештеги. Бот копит статистику и помечает лучшие.", ""]
    if not combos:
        lines.append("Связок пока нет.")
    builder = InlineKeyboardBuilder()
    for combo in combos:
        mark = "✅" if combo["marked_working"] else "⬜"
        lines.append(f"{mark} {esc(combo['name'])} — использований {combo['uses']}, побед {combo['wins']}")
        builder.button(text=f"{mark} {combo['name']}", callback_data=f"set:combomark:{combo['id']}")
        builder.button(text=f"🗑 {combo['name']}", callback_data=f"set:combodel:{combo['id']}")
    builder.button(text="➕ Добавить связку", callback_data="set:comboadd")
    builder.add(back_btn("settings"))
    builder.adjust(2)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data == "set:combo")
async def cb_combo(callback: CallbackQuery) -> None:
    await render_combos(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data == "set:comboadd")
async def cb_combo_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddCombo.text)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "⭐ Отправьте связку через «/»:\n<code>Название / Описание / Хештеги</code>",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(AddCombo.text)
async def combo_add_text(message: Message, state: FSMContext) -> None:
    from ..services.templates import parse_combo_text

    name, description, hashtags = parse_combo_text(message.text or "")
    if not name:
        await message.answer("Формат: <code>Название / Описание / Хештеги</code>")
        return
    async with session_scope() as session:
        session.add(Combo(user_id=message.from_user.id, name=name, description=description, hashtags=hashtags))
    await state.clear()
    await render_combos(message, message.from_user.id)


@router.callback_query(F.data.startswith("set:combomark:"))
async def cb_combo_mark(callback: CallbackQuery) -> None:
    combo_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        combo = await session.get(Combo, combo_id)
        if combo is not None:
            combo.marked_working = not combo.marked_working
    await render_combos(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data.startswith("set:combodel:"))
async def cb_combo_del(callback: CallbackQuery) -> None:
    combo_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        combo = await session.get(Combo, combo_id)
        if combo is not None:
            await session.delete(combo)
    await render_combos(callback.message, callback.from_user.id)
    await callback.answer("Связка удалена")


# ------------------------------------------------------------------ умные рекомендации

@router.callback_query(F.data == "set:smart")
async def cb_smart(callback: CallbackQuery) -> None:
    text = (
        "🧠 <b>Умные рекомендации и анализ</b>\n\n"
        "• Хештеги предлагаются из рабочих связок и истории успешных публикаций аккаунта.\n"
        "• Звуки подбираются по данным ниши.\n"
        "• Лучшие окна публикации рассчитываются из активности аудитории каждого аккаунта "
        "(кнопка «🕒 Окна публикации» в карточке).\n"
        "• Перед публикацией бот анализирует хронометраж и даёт подсказки по структуре.\n\n"
        "Анализ работает автоматически на основе накапливаемых данных."
    )
    builder = InlineKeyboardBuilder()
    builder.add(back_btn("settings"))
    await show(callback.message, text, builder.as_markup())
    await callback.answer()


# ------------------------------------------------------------------ безопасность

async def render_safety(message, user_id: int) -> None:
    async with session_scope() as session:
        st = await get_settings(session, user_id)
        auto_pause = st.auto_pause_on_warning
        lines = [
            "🛡 <b>Безопасность и лимиты</b>",
            "",
            safety_view(st),
            "",
            f"{'✅' if auto_pause else '⬜'} Автопауза циклов при предупреждениях",
            "",
            "При снижении здоровья бот предложит режим восстановления, "
            "а при ограничениях автоматически приостановит циклы.",
        ]
    builder = InlineKeyboardBuilder()
    builder.button(text="➖ День −", callback_data="set:safe:posts:down")
    builder.button(text="➕ День +", callback_data="set:safe:posts:up")
    builder.button(text="➖ Интервал −", callback_data="set:safe:interval:down")
    builder.button(text="➕ Интервал +", callback_data="set:safe:interval:up")
    builder.button(text="➖ Разброс −", callback_data="set:safe:jitter:down")
    builder.button(text="➕ Разброс +", callback_data="set:safe:jitter:up")
    builder.button(text=f"{'✅' if auto_pause else '⬜'} Автопауза", callback_data="set:tgl:auto_pause")
    builder.add(back_btn("settings"))
    builder.adjust(2)
    await show(message, "\n".join(lines), builder.as_markup())


def safety_view(st) -> str:
    return (
        f"📏 Публикаций в день на аккаунт: {st.max_posts_per_day}\n"
        f"⏳ Минимальный интервал: {st.min_interval_hours:g} ч\n"
        f"🎲 Случайный разброс времени: до {st.jitter_minutes} мин"
    )


@router.callback_query(F.data == "set:safety")
async def cb_safety(callback: CallbackQuery) -> None:
    await render_safety(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data.startswith("set:safe:"))
async def cb_safe_adjust(callback: CallbackQuery) -> None:
    _, _, key, direction = callback.data.split(":")
    delta = 1 if direction == "up" else -1
    async with session_scope() as session:
        st = await get_settings(session, callback.from_user.id)
        if key == "posts":
            st.max_posts_per_day = max(1, min(10, st.max_posts_per_day + delta))
        elif key == "interval":
            st.min_interval_hours = max(1.0, min(48.0, st.min_interval_hours + delta))
        elif key == "jitter":
            st.jitter_minutes = max(0, min(120, st.jitter_minutes + delta * 5))
    await render_safety(callback.message, callback.from_user.id)
    await callback.answer()


# ------------------------------------------------------------------ сбор метрик

async def render_metrics(message, user_id: int) -> None:
    async with session_scope() as session:
        st = await get_settings(session, user_id)
        offsets = st.metric_offsets_hours
    text = (
        "📊 <b>Сбор метрик после публикации</b>\n\n"
        f"Текущие интервалы: T+{offsets.replace(',', 'ч, T+')}ч\n\n"
        "Бот автоматически собирает просмотры, лайки, комментарии и репосты "
        "через эти промежутки и уведомляет о заметных отклонениях от среднего уровня аккаунта."
    )
    builder = InlineKeyboardBuilder()
    builder.button(text="✏️ Изменить интервалы", callback_data="set:metricsedit")
    builder.add(back_btn("settings"))
    builder.adjust(1)
    await show(message, text, builder.as_markup())


@router.callback_query(F.data == "set:metrics")
async def cb_metrics(callback: CallbackQuery) -> None:
    await render_metrics(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data == "set:metricsedit")
async def cb_metrics_edit(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(SetMetricOffsets.text)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(callback.message, "📊 Отправьте интервалы в часах через запятую, например <code>1,6,24,72</code>:", builder.as_markup())
    await callback.answer()


@router.message(SetMetricOffsets.text)
async def metrics_text(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    values = [x.strip() for x in raw.split(",") if x.strip().isdigit()]
    if not values:
        await message.answer("Нужны числа через запятую, например <code>1,6,24,72</code>")
        return
    async with session_scope() as session:
        st = await get_settings(session, message.from_user.id)
        st.metric_offsets_hours = ",".join(values)
    await state.clear()
    await render_metrics(message, message.from_user.id)


# ------------------------------------------------------------------ пресеты безопасности

async def render_presets(message, user_id: int) -> None:
    async with session_scope() as session:
        presets = list(
            (
                await session.execute(
                    SafetyPreset.__table__.select().where(SafetyPreset.user_id == user_id).order_by(SafetyPreset.id)
                )
            ).mappings().all()
        )
    lines = [
        "🎛 <b>Пресеты безопасности и частоты</b>",
        "",
        "Собственные наборы лимитов применяются в один клик:",
        "",
    ]
    builder = InlineKeyboardBuilder()
    if not presets:
        lines.append("Пресетов пока нет.")
    for preset in presets:
        pause = "автопауза" if preset["auto_pause_on_warning"] else "без автопаузы"
        lines.append(
            f"• {esc(preset['name'])} — {preset['max_posts_per_day']}/день, интервал {preset['min_interval_hours']:g} ч, "
            f"разброс {preset['jitter_minutes']} мин, {pause}"
        )
        builder.button(text=f"▶️ {preset['name'][:30]}", callback_data=f"set:presetapply:{preset['id']}")
        builder.button(text=f"🗑 {preset['name'][:20]}", callback_data=f"set:presetdel:{preset['id']}")
    builder.button(text="➕ Создать пресет", callback_data="set:presetadd")
    builder.add(back_btn("settings"))
    builder.adjust(2)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data == "set:presets")
async def cb_presets(callback: CallbackQuery) -> None:
    await render_presets(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data.startswith("set:presetapply:"))
async def cb_preset_apply(callback: CallbackQuery) -> None:
    preset_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        preset = await session.get(SafetyPreset, preset_id)
        if preset is None or preset.user_id != callback.from_user.id:
            await callback.answer("Пресет не найден", show_alert=True)
            return
        st = await get_settings(session, callback.from_user.id)
        st.max_posts_per_day = preset.max_posts_per_day
        st.min_interval_hours = preset.min_interval_hours
        st.jitter_minutes = preset.jitter_minutes
        st.auto_pause_on_warning = preset.auto_pause_on_warning
        name = preset.name
    await render_safety(callback.message, callback.from_user.id)
    await callback.answer(f"Пресет «{name}» применён")


@router.callback_query(F.data.startswith("set:presetdelok:"))
async def cb_preset_del_ok(callback: CallbackQuery) -> None:
    preset_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        preset = await session.get(SafetyPreset, preset_id)
        if preset is not None and preset.user_id == callback.from_user.id:
            await session.delete(preset)
    await render_presets(callback.message, callback.from_user.id)
    await callback.answer("Пресет удалён")


@router.callback_query(F.data.startswith("set:presetdel:"))
async def cb_preset_del(callback: CallbackQuery) -> None:
    preset_id = int(callback.data.split(":")[2])
    await show(callback.message, "⚠️ Удалить пресет?", confirm_kb(f"set:presetdelok:{preset_id}", "settings"))
    await callback.answer()


@router.callback_query(F.data == "set:presetadd")
async def cb_preset_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddPreset.text)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "🎛 Отправьте пресет через «/»:\n<code>Название / Публикаций в день / Интервал, ч / Разброс, мин</code>\n"
        "Пример: <code>Осторожный / 2 / 12 / 30</code>",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(AddPreset.text)
async def preset_add_text(message: Message, state: FSMContext) -> None:
    parts = [part.strip() for part in (message.text or "").split("/")]
    if len(parts) < 4 or not parts[0]:
        await message.answer("Формат: <code>Название / Публикаций в день / Интервал, ч / Разброс, мин</code>")
        return
    try:
        posts = max(1, min(20, int(parts[1])))
        interval = max(1.0, min(72.0, float(parts[2].replace(",", "."))))
        jitter = max(0, min(180, int(parts[3])))
    except ValueError:
        await message.answer("Числа не распознаны. Пример: <code>Осторожный / 2 / 12 / 30</code>")
        return
    async with session_scope() as session:
        session.add(
            SafetyPreset(
                user_id=message.from_user.id,
                name=parts[0][:128],
                max_posts_per_day=posts,
                min_interval_hours=interval,
                jitter_minutes=jitter,
            )
        )
    await state.clear()
    await render_presets(message, message.from_user.id)


# ------------------------------------------------------------------ импорт / экспорт

async def render_data(message, user_id: int) -> None:
    text = (
        "💾 <b>Импорт и экспорт</b>\n\n"
        "Переносимые данные: шаблоны описаний, наборы хештегов, связки, пресеты безопасности, "
        "шаблоны циклов и настройки.\n\n"
        "Экспорт выгружается файлом JSON, импорт принимает файл или текст."
    )
    builder = InlineKeyboardBuilder()
    builder.button(text="📤 Экспортировать всё", callback_data="set:export")
    builder.button(text="📥 Импортировать", callback_data="set:import")
    builder.add(back_btn("settings"))
    builder.adjust(1)
    await show(message, text, builder.as_markup())


@router.callback_query(F.data == "set:data")
async def cb_data(callback: CallbackQuery) -> None:
    await render_data(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data == "set:export")
async def cb_export(callback: CallbackQuery) -> None:
    async with session_scope() as session:
        payload = await portable.export_user(session, callback.from_user.id)
    document = BufferedInputFile(payload.encode("utf-8"), filename="tiktok_bot_export.json")
    await callback.message.answer_document(document, caption="💾 Экспорт шаблонов, связок, пресетов и настроек.")
    await callback.answer("Экспорт готов")


@router.callback_query(F.data == "set:import")
async def cb_import(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(ImportData.text)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "📥 Отправьте файл экспорта (JSON) или вставьте его содержимое сообщением. "
        "Данные будут добавлены к текущим.",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(ImportData.text)
async def import_text(message: Message, state: FSMContext) -> None:
    if message.document is not None:
        buffer = BytesIO()
        await message.bot.download(message.document, destination=buffer)
        json_text = buffer.getvalue().decode("utf-8", errors="replace")
    else:
        json_text = message.text or ""
    try:
        async with session_scope() as session:
            counts = await portable.import_user(session, message.from_user.id, json_text)
    except (json.JSONDecodeError, ValueError) as exc:
        await message.answer(f"⚠️ Импорт не выполнен: {esc(str(exc))}. Проверьте, что это файл экспорта бота.")
        return
    await state.clear()
    lines = [
        "✅ <b>Импорт завершён</b>",
        "",
        f"Шаблоны описаний: {counts['templates']}",
        f"Наборы хештегов: {counts['hashtag_sets']}",
        f"Связки: {counts['combos']}",
        f"Пресеты безопасности: {counts['safety_presets']}",
        f"Шаблоны циклов: {counts['cycle_templates']}",
    ]
    await message.answer("\n".join(lines))
    await render_data(message, message.from_user.id)


# ------------------------------------------------------------------ последние параметры

@router.callback_query(F.data == "set:last")
async def cb_last_params(callback: CallbackQuery) -> None:
    async with session_scope() as session:
        st = await get_settings(session, callback.from_user.id)
        tpl_name, set_name = "—", "—"
        if st.last_template_id:
            tpl = await session.get(DescriptionTemplate, st.last_template_id)
            tpl_name = tpl.name if tpl else "—"
        if st.last_hashtag_set_id:
            tag_set = await session.get(HashtagSet, st.last_hashtag_set_id)
            set_name = tag_set.name if tag_set else "—"
        lines = [
            "🕘 <b>Последние использованные параметры</b>",
            "",
            "Бот запоминает их и подставляет по умолчанию:",
            "",
            f"📝 Шаблон описания: {esc(tpl_name)}",
            f"#️⃣ Набор хештегов: {esc(set_name)}",
            f"🔔 Уровень уведомлений: {notifier.LEVEL_LABELS.get(st.notify_level or 'detailed')}",
            "",
            safety_view(st),
        ]
    builder = InlineKeyboardBuilder()
    builder.add(back_btn("settings"))
    await show(callback.message, "\n".join(lines), builder.as_markup())
    await callback.answer()
