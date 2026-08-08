from __future__ import annotations

from datetime import datetime

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..db.database import session_scope
from ..db.models import Account, Cycle, CycleItem, CycleTemplate, Publication, QueueItem, VideoAsset
from ..db.helpers import get_settings
from ..fsm.states import (
    CycleAddVideos,
    CycleFromTemplate,
    CycleWizard,
    EditCycleTimes,
    QueueAdd,
    SaveCycleTemplate,
)
from ..keyboards.common import back_btn, cancel_btn, confirm_kb
from ..screens import screen
from ..services import cycles as cycles_service
from ..services import action_log, stats as stats_service
from ..texts import ru
from ..utils import esc, fmt_dt
from .common import show

router = Router(name="autoload")

CYCLE_STATUS = {
    "active": "🟢 активен",
    "paused": "⏸ на паузе",
    "finished": "🏁 завершён",
    "stopped": "⏹ остановлен",
}


# ------------------------------------------------------------ главный экран

@screen("auto_main")
async def render_auto_main(message, user_id: int) -> None:
    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Создать цикл", callback_data="auto:new")
    builder.button(text="🔁 Активные циклы", callback_data="auto:list")
    builder.button(text="📋 Шаблоны циклов", callback_data="auto:tpls")
    builder.button(text="📥 Очередь", callback_data="auto:queue")
    builder.button(text="⚙️ Параметры автозагрузки", callback_data="auto:set")
    builder.button(text="🗓 Расписание", callback_data="auto:sched")
    builder.add(back_btn("menu"))
    builder.adjust(1)
    await show(message, "🔁 <b>Автозагрузка видео</b>\n\nЦиклы публикаций, очередь и расписание:", builder.as_markup())


@router.callback_query(F.data == "auto:new")
async def cb_new_cycle(callback: CallbackQuery, state: FSMContext) -> None:
    await start_cycle_wizard(callback, state, prefilled_videos=None)


async def start_cycle_wizard(callback: CallbackQuery, state: FSMContext, prefilled_videos) -> None:
    await state.clear()
    await state.set_state(CycleWizard.name)
    await state.update_data(videos=prefilled_videos or [], accounts=[])
    hint = ""
    if prefilled_videos:
        hint = f"\n\n🎬 Видео #{prefilled_videos[0]} уже добавлено в будущий цикл."
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(callback.message, f"🔁 <b>Новый цикл</b>\n\nШаг 1/6. Отправьте название цикла:{hint}", builder.as_markup())
    await callback.answer()


# ------------------------------------------------------------------ список

@screen("auto_list")
async def render_cycle_list(message, user_id: int) -> None:
    async with session_scope() as session:
        cycles = list(
            (await session.execute(Cycle.__table__.select().where(Cycle.user_id == user_id).order_by(Cycle.id.desc()))).mappings().all()
        )
    lines = ["🔁 <b>Циклы публикаций</b>", ""]
    builder = InlineKeyboardBuilder()
    if not cycles:
        lines.append("Циклов пока нет.")
    for cycle in cycles:
        lines.append(f"• {esc(cycle['name'])} — {CYCLE_STATUS.get(cycle['status'], cycle['status'])}, публикаций: {cycle['published_count']}")
        builder.button(text=f"{esc(cycle['name'])[:40]}", callback_data=f"auto:view:{cycle['id']}")
    builder.button(text="➕ Создать цикл", callback_data="auto:new")
    builder.add(back_btn("auto_main"))
    builder.adjust(1)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data == "auto:list")
async def cb_list(callback: CallbackQuery) -> None:
    await render_cycle_list(callback.message, callback.from_user.id)
    await callback.answer()


# ------------------------------------------------------------------ карточка

async def render_cycle_card(message, user_id: int, cycle_id: int) -> None:
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle is None or cycle.user_id != user_id:
            await show(message, "Цикл не найден.")
            return
        desc_variants = cycles_service.variants_from_json(cycle.description_variants)
        tag_variants = cycles_service.variants_from_json(cycle.hashtag_variants)
        accounts = [ca.account.username for ca in cycle.accounts if ca.account]
        lines = [
            f"🔁 <b>Цикл «{esc(cycle.name)}»</b>",
            "",
            f"📌 Статус: {CYCLE_STATUS.get(cycle.status, cycle.status)}",
            f"👤 Аккаунты: {', '.join('@' + esc(u) for u in accounts) or '—'}",
            f"🎬 Видео в наборе: {len(cycle.items)}",
            f"📝 Вариантов описаний: {len(desc_variants)} (A/B)" if desc_variants else "📝 Описания: нет",
            f"#️⃣ Вариантов хештегов: {len(tag_variants)} (ротация)" if tag_variants else "#️⃣ Хештеги: нет",
            f"🎵 Звук: {esc(cycle.sound) or 'оригинальный'}",
            "",
            "🗓 <b>Расписание:</b>",
            f"   Интервал: {cycle.interval_hours:g} ч",
            f"   Разброс: до {cycle.jitter_minutes} мин",
            (f"   Окна: {cycle.times_of_day}" if cycle.times_of_day else ""),
            "",
            "🛑 <b>Условия автоостановки:</b>",
            f"   Лимит публикаций: {cycle.target_count or 'без лимита'}",
            f"   Порог здоровья: {cycle.health_threshold}",
            f"   Признаки ограничений: автопауза",
            "",
            f"🔀 Ротация видео: {ru.ROTATION_LABELS.get(cycle.rotation, cycle.rotation)}",
            f"🎨 Разнообразие контента: {'включено' if cycle.diversity_mode else 'выключено'}",
            f"📤 Опубликовано: {cycle.published_count}",
            f"⏭ Следующая публикация: {fmt_dt(cycle.next_due_at) if cycle.status == 'active' else '—'}",
        ]
        builder = InlineKeyboardBuilder()
        if cycle.status == "active":
            builder.button(text="⏸ Пауза", callback_data=f"auto:pause:{cycle.id}")
        else:
            builder.button(text="▶️ Запустить", callback_data=f"auto:start:{cycle.id}")
        builder.button(text=f"🎬 Видео: {len(cycle.items)}", callback_data=f"auto:vids:{cycle.id}")
        builder.button(text="🗓 Расписание", callback_data=f"auto:scheded:{cycle.id}")
        builder.button(text="📈 Статистика", callback_data=f"auto:stats:{cycle.id}")
        builder.button(text="✏️ Редактировать", callback_data=f"auto:edit:{cycle.id}")
        builder.button(text="🧬 Клонировать", callback_data=f"auto:clone:{cycle.id}")
        builder.button(text="📋 Сохранить как шаблон", callback_data=f"auto:savetpl:{cycle.id}")
        builder.button(text="🗑 Удалить", callback_data=f"auto:del:{cycle.id}")
        builder.button(text="⬅️ К списку", callback_data="auto:to_list")
        builder.adjust(2)
        text = "\n".join(line for line in lines if line != "")
    await show(message, text, builder.as_markup())


@router.callback_query(F.data == "auto:to_list")
async def cb_to_list(callback: CallbackQuery) -> None:
    await render_cycle_list(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data.startswith("auto:view:"))
async def cb_view_cycle(callback: CallbackQuery) -> None:
    await render_cycle_card(callback.message, callback.from_user.id, int(callback.data.split(":")[2]))
    await callback.answer()


@router.callback_query(F.data.startswith("auto:pause:"))
async def cb_pause(callback: CallbackQuery) -> None:
    cycle_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle:
            cycle.status = "paused"
    await render_cycle_card(callback.message, callback.from_user.id, cycle_id)
    await callback.answer("Цикл на паузе")


@router.callback_query(F.data.startswith("auto:startok:"))
async def cb_start_cycle_ok(callback: CallbackQuery) -> None:
    cycle_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle:
            st = await get_settings(session, callback.from_user.id)
            await cycles_service.set_active(session, cycle, st, True)
    await render_cycle_card(callback.message, callback.from_user.id, cycle_id)
    await callback.answer("Цикл запущен")
    await action_log.log(callback.from_user.id, "cycle_start", str(cycle_id))


@router.callback_query(F.data.startswith("auto:start:"))
async def cb_start_cycle(callback: CallbackQuery) -> None:
    cycle_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle is None or cycle.user_id != callback.from_user.id:
            await callback.answer("Цикл не найден", show_alert=True)
            return
        active_videos = sum(1 for item in cycle.items if not item.paused)
        accounts_count = len(cycle.accounts)
        name = cycle.name
        interval = cycle.interval_hours
        times = cycle.times_of_day
        target = cycle.target_count
    lines = [
        f"⚠️ <b>Запуск цикла «{esc(name)}»</b>",
        "",
        "Проверьте сводку перед стартом:",
        f"👤 Аккаунтов: {accounts_count}",
        f"🎬 Активных видео: {active_videos}",
        f"🕒 Интервал: {interval:g} ч" + (f", окна: {times}" if times else ""),
        f"🛑 Лимит публикаций: {target or 'без лимита'}",
        "",
        "Публикации начнутся автоматически по расписанию.",
    ]
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, запустить", callback_data=f"auto:startok:{cycle_id}")
    builder.button(text="⬅️ Отмена", callback_data=f"auto:view:{cycle_id}")
    builder.adjust(1)
    await show(callback.message, "\n".join(lines), builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("auto:stats:"))
async def cb_cycle_stats(callback: CallbackQuery) -> None:
    cycle_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        text = await stats_service.cycle_stats(session, cycle) if cycle else "Цикл не найден."
    builder = InlineKeyboardBuilder()
    builder.button(text="⬅️ К циклу", callback_data=f"auto:view:{cycle_id}")
    await show(callback.message, text, builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("auto:clone:"))
async def cb_clone(callback: CallbackQuery) -> None:
    cycle_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle is None:
            await callback.answer("Цикл не найден", show_alert=True)
            return
        clone = await cycles_service.clone_cycle(session, cycle)
        clone_id = clone.id
    await callback.message.answer("🧬 Цикл склонирован (на паузе). Замените видеоряд при необходимости и запустите.")
    await render_cycle_card(callback.message, callback.from_user.id, clone_id)
    await callback.answer()


# ------------------------------------------------------------------ редактирование

@router.callback_query(F.data.startswith("auto:edit:"))
async def cb_edit(callback: CallbackQuery) -> None:
    cycle_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle is None:
            await callback.answer("Цикл не найден", show_alert=True)
            return
        text = (
            f"✏️ <b>Редактирование цикла «{esc(cycle.name)}»</b>\n\n"
            f"Интервал: {cycle.interval_hours:g} ч | Лимит публикаций: {cycle.target_count or 'без лимита'}"
        )
    builder = InlineKeyboardBuilder()
    builder.button(text="➖ Интервал −1ч", callback_data=f"auto:eint:{cycle_id}:down")
    builder.button(text="➕ Интервал +1ч", callback_data=f"auto:eint:{cycle_id}:up")
    builder.button(text="➖ Лимит −5", callback_data=f"auto:elim:{cycle_id}:down")
    builder.button(text="➕ Лимит +5", callback_data=f"auto:elim:{cycle_id}:up")
    builder.button(text="⬅️ К циклу", callback_data=f"auto:view:{cycle_id}")
    builder.adjust(2)
    await show(callback.message, text, builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("auto:eint:") | F.data.startswith("auto:elim:"))
async def cb_edit_adjust(callback: CallbackQuery) -> None:
    _, kind, cycle_id, direction = callback.data.split(":")
    cycle_id = int(cycle_id)
    delta = 1 if direction == "up" else -1
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle:
            if kind == "eint":
                cycle.interval_hours = max(1.0, cycle.interval_hours + delta)
            else:
                cycle.target_count = max(0, cycle.target_count + delta * 5)
    await cb_edit(callback)


# ------------------------------------------------------------------ удаление

@router.callback_query(F.data.startswith("auto:del:"))
async def cb_del_cycle(callback: CallbackQuery) -> None:
    cycle_id = int(callback.data.split(":")[2])
    await show(
        callback.message,
        "⚠️ Удалить цикл? История публикаций сохранится, но связи с циклом будут сняты.",
        confirm_kb(f"auto:delok:{cycle_id}", "auto_main"),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("auto:delok:"))
async def cb_del_cycle_ok(callback: CallbackQuery) -> None:
    cycle_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle is not None:
            pubs = (await session.execute(Publication.__table__.select().where(Publication.cycle_id == cycle_id))).mappings().all()
            for row in pubs:
                pub = await session.get(Publication, row["id"])
                pub.cycle_id = None
            await session.delete(cycle)
    await render_cycle_list(callback.message, callback.from_user.id)
    await callback.answer("Цикл удалён")
    await action_log.log(callback.from_user.id, "cycle_delete", str(cycle_id))


# ------------------------------------------------------------------ видеоряд цикла

@router.callback_query(F.data.startswith("auto:vids:"))
async def cb_cycle_videos(callback: CallbackQuery) -> None:
    await render_cycle_videos(callback.message, callback.from_user.id, int(callback.data.split(":")[2]))
    await callback.answer()


async def render_cycle_videos(message, user_id: int, cycle_id: int) -> None:
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle is None or cycle.user_id != user_id:
            await show(message, "Цикл не найден.")
            return
        name = cycle.name
        items = [
            (item.id, item.video_id, item.paused, item.video.title if item.video else f"видео #{item.video_id}")
            for item in cycle.items
        ]
    lines = [
        f"🎬 <b>Видеоряд цикла «{esc(name)}»</b>",
        "",
        "Нажмите на видео, чтобы временно исключить его из цикла без удаления:",
        "",
    ]
    builder = InlineKeyboardBuilder()
    for item_id, video_id, paused, title in items:
        mark = "⏸" if paused else "▶️"
        suffix = " (на паузе)" if paused else ""
        lines.append(f"{mark} #{video_id} — {esc(title[:40])}{suffix}")
        builder.button(text=f"{mark} #{video_id}"[:48], callback_data=f"citem:tgl:{cycle_id}:{item_id}")
    if not items:
        lines.append("Видео пока нет.")
    builder.button(text="➕ Массовое добавление видео", callback_data=f"cadd:start:{cycle_id}")
    builder.button(text="⬅️ К циклу", callback_data=f"auto:view:{cycle_id}")
    builder.adjust(2)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data.startswith("citem:tgl:"))
async def cb_item_toggle(callback: CallbackQuery) -> None:
    _, _, cycle_raw, item_raw = callback.data.split(":")
    cycle_id, item_id = int(cycle_raw), int(item_raw)
    async with session_scope() as session:
        item = await session.get(CycleItem, item_id)
        if item is not None and item.cycle_id == cycle_id:
            item.paused = not item.paused
    await render_cycle_videos(callback.message, callback.from_user.id, cycle_id)
    await callback.answer()


@router.callback_query(F.data.startswith("cadd:start:"))
async def cb_add_videos_start(callback: CallbackQuery, state: FSMContext) -> None:
    cycle_id = int(callback.data.split(":")[2])
    await state.clear()
    await state.set_state(CycleAddVideos.videos)
    await state.update_data(cycle_id=cycle_id, added=[])
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Готово", callback_data="cyadd:done")
    builder.add(cancel_btn())
    await show(
        callback.message,
        "📦 <b>Массовое добавление видео</b>\n\nОтправляйте видеофайлы или ссылки — каждое попадёт в набор цикла.\n"
        "Когда закончите, нажмите «Готово».",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(CycleAddVideos.videos)
async def cadd_video(message: Message, state: FSMContext) -> None:
    if message.video is not None:
        source, kind, duration = message.video.file_id, "file", message.video.duration or 0
        title = message.video.file_name or f"video_{message.video.file_unique_id}"
    elif message.text and message.text.startswith(("http://", "https://")):
        source, kind, duration, title = message.text.strip(), "url", 0, message.text.strip()[:80]
    else:
        await message.answer("Пришлите видеофайл или ссылку.")
        return
    async with session_scope() as session:
        video = VideoAsset(user_id=message.from_user.id, source=source, kind=kind, duration=duration, title=title)
        session.add(video)
        await session.flush()
        video_id = video.id
    data = await state.get_data()
    added = data.get("added", []) + [video_id]
    await state.update_data(added=added)
    await message.answer(f"🎬 Видео #{video_id} добавлено (всего {len(added)}).")


@router.callback_query(F.data == "cyadd:done")
async def cadd_done(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    cycle_id = data.get("cycle_id")
    added = data.get("added", [])
    if not added:
        await callback.answer("Ни одно видео не добавлено", show_alert=True)
        return
    async with session_scope() as session:
        for video_id in added:
            session.add(CycleItem(cycle_id=cycle_id, video_id=video_id))
    await state.clear()
    await render_cycle_videos(callback.message, callback.from_user.id, cycle_id)
    await callback.answer(f"Добавлено видео: {len(added)}")
    await action_log.log(callback.from_user.id, "cycle_add_videos", f"cycle={cycle_id}, count={len(added)}")


# ------------------------------------------------------------------ быстрое расписание

@router.callback_query(F.data.startswith("auto:scheded:"))
async def cb_edit_times(callback: CallbackQuery, state: FSMContext) -> None:
    cycle_id = int(callback.data.split(":")[2])
    await state.clear()
    await state.set_state(EditCycleTimes.text)
    await state.update_data(cycle_id=cycle_id)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "🗓 <b>Быстрое изменение расписания</b>\n\nОтправьте новый интервал в часах (например <code>12</code>) "
        "или окна времени (например <code>09:00,18:00</code>).\nИзменение применяется сразу, даже к запущенному циклу.",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(EditCycleTimes.text)
async def edit_times_message(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if ":" in text:
        times = ",".join(t.strip() for t in text.split(",") if ":" in t)
        interval, times_of_day = 24.0, times
    else:
        try:
            interval = max(float(text.replace(",", ".")), 1.0)
        except ValueError:
            await message.answer("Нужно число часов или время вида <code>09:00,18:00</code>.")
            return
        times_of_day = ""
    data = await state.get_data()
    cycle_id = data.get("cycle_id")
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle is None or cycle.user_id != message.from_user.id:
            await message.answer("Цикл не найден.")
            return
        cycle.interval_hours = interval
        cycle.times_of_day = times_of_day
        if cycle.status == "active":
            st = await get_settings(session, message.from_user.id)
            cycle.next_due_at = cycles_service.compute_next_due(cycle, st, datetime.now())
    await state.clear()
    await message.answer("✅ Расписание обновлено.")
    await render_cycle_card(message, message.from_user.id, cycle_id)
    await action_log.log(message.from_user.id, "cycle_schedule", str(cycle_id))


# ------------------------------------------------------------------ шаблоны циклов

@router.callback_query(F.data == "auto:tpls")
async def cb_tpls(callback: CallbackQuery) -> None:
    await render_tpl_list(callback.message, callback.from_user.id)
    await callback.answer()


async def render_tpl_list(message, user_id: int) -> None:
    async with session_scope() as session:
        templates = list(
            (
                await session.execute(
                    CycleTemplate.__table__.select().where(CycleTemplate.user_id == user_id).order_by(CycleTemplate.id.desc())
                )
            ).mappings().all()
        )
    lines = ["📋 <b>Шаблоны циклов</b>", "", "Сохраняйте удачную структуру цикла и создавайте новые циклы в один клик:", ""]
    builder = InlineKeyboardBuilder()
    if not templates:
        lines.append("Шаблонов пока нет. Открыть цикл → «Сохранить как шаблон».")
    for tpl in templates:
        lines.append(f"• {esc(tpl['name'])} — {fmt_dt(tpl['created_at'])}")
        builder.button(text=f"🚀 {tpl['name'][:36]}", callback_data=f"autotpl:new:{tpl['id']}")
        builder.button(text=f"🗑 {tpl['name'][:20]}", callback_data=f"autotpl:del:{tpl['id']}")
    builder.add(back_btn("auto_main"))
    builder.adjust(2)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data.startswith("auto:savetpl:"))
async def cb_save_tpl(callback: CallbackQuery, state: FSMContext) -> None:
    cycle_id = int(callback.data.split(":")[2])
    await state.clear()
    await state.set_state(SaveCycleTemplate.name)
    await state.update_data(cycle_id=cycle_id)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(callback.message, "📋 Отправьте название шаблона цикла:", builder.as_markup())
    await callback.answer()


@router.message(SaveCycleTemplate.name)
async def save_tpl_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if not name:
        await message.answer("Название не может быть пустым.")
        return
    data = await state.get_data()
    async with session_scope() as session:
        cycle = await session.get(Cycle, data.get("cycle_id"))
        if cycle is None or cycle.user_id != message.from_user.id:
            await message.answer("Цикл не найден.")
            return
        await cycles_service.save_template(session, cycle, name[:128])
    await state.clear()
    await message.answer(f"✅ Шаблон «{esc(name[:60])}» сохранён.")
    await render_tpl_list(message, message.from_user.id)
    await action_log.log(message.from_user.id, "cycle_tpl_save", name)


@router.callback_query(F.data.startswith("autotpl:new:"))
async def cb_tpl_new(callback: CallbackQuery, state: FSMContext) -> None:
    tpl_id = int(callback.data.split(":")[2])
    await state.clear()
    await state.set_state(CycleFromTemplate.name)
    await state.update_data(tpl_id=tpl_id)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(callback.message, "🚀 Отправьте название нового цикла из шаблона:", builder.as_markup())
    await callback.answer()


@router.message(CycleFromTemplate.name)
async def tpl_new_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if not name:
        await message.answer("Название не может быть пустым.")
        return
    data = await state.get_data()
    async with session_scope() as session:
        template = await session.get(CycleTemplate, data.get("tpl_id"))
        if template is None or template.user_id != message.from_user.id:
            await message.answer("Шаблон не найден.")
            return
        cycle = await cycles_service.create_from_template(session, message.from_user.id, template, name[:128])
        cycle_id = cycle.id if cycle else None
    await state.clear()
    if cycle_id is None:
        await message.answer("⚠️ Не удалось создать цикл: в шаблоне не осталось доступных аккаунтов или видео.")
        return
    await message.answer("✅ Цикл создан из шаблона (на паузе). Замените видео при необходимости и запустите.")
    await render_cycle_card(message, message.from_user.id, cycle_id)
    await action_log.log(message.from_user.id, "cycle_from_tpl", str(cycle_id))


@router.callback_query(F.data.startswith("autotpl:delok:"))
async def cb_tpl_del_ok(callback: CallbackQuery) -> None:
    tpl_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        tpl = await session.get(CycleTemplate, tpl_id)
        if tpl is not None and tpl.user_id == callback.from_user.id:
            await session.delete(tpl)
    await render_tpl_list(callback.message, callback.from_user.id)
    await callback.answer("Шаблон удалён")


@router.callback_query(F.data.startswith("autotpl:del:"))
async def cb_tpl_del(callback: CallbackQuery) -> None:
    tpl_id = int(callback.data.split(":")[2])
    await show(callback.message, "⚠️ Удалить шаблон цикла?", confirm_kb(f"autotpl:delok:{tpl_id}", "auto_main"))
    await callback.answer()


# ------------------------------------------------------------------ мастер

@router.message(CycleWizard.name)
async def wiz_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if not name:
        await message.answer("Название не может быть пустым.")
        return
    await state.update_data(name=name, accounts=[])
    await state.set_state(CycleWizard.accounts)
    async with session_scope() as session:
        accounts = list(
            (await session.execute(Account.__table__.select().where(Account.user_id == message.from_user.id))).mappings().all()
        )
    builder = InlineKeyboardBuilder()
    for acc in accounts:
        builder.button(text=f"⬜ @{acc['username']}", callback_data=f"cyw:acc:{acc['id']}")
    builder.button(text="➡️ Далее", callback_data="cyw:accs")
    builder.add(cancel_btn())
    builder.adjust(2)
    await message.answer("Шаг 2/6. Выберите аккаунты цикла:", reply_markup=builder.as_markup())


async def render_wiz_accounts(message, user_id: int, selected: list[int]) -> None:
    async with session_scope() as session:
        accounts = list(
            (await session.execute(Account.__table__.select().where(Account.user_id == user_id))).mappings().all()
        )
    builder = InlineKeyboardBuilder()
    for acc in accounts:
        mark = "✅" if acc["id"] in selected else "⬜"
        builder.button(text=f"{mark} @{acc['username']}", callback_data=f"cyw:acc:{acc['id']}")
    builder.button(text="➡️ Далее", callback_data="cyw:accs")
    builder.add(cancel_btn())
    builder.adjust(2)
    await show(message, f"Выбрано аккаунтов: {len(selected)}. Отметьте нужные:", builder.as_markup())


@router.callback_query(F.data.startswith("cyw:acc:"))
async def wiz_acc_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != CycleWizard.accounts:
        await callback.answer()
        return
    acc_id = int(callback.data.split(":")[2])
    data = await state.get_data()
    selected = data.get("accounts", [])
    if acc_id in selected:
        selected.remove(acc_id)
    else:
        selected.append(acc_id)
    await state.update_data(accounts=selected)
    await render_wiz_accounts(callback.message, callback.from_user.id, selected)
    await callback.answer()


@router.callback_query(F.data == "cyw:accs")
async def wiz_accs_done(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("accounts"):
        await callback.answer("Выберите хотя бы один аккаунт", show_alert=True)
        return
    await state.set_state(CycleWizard.videos)
    count = len(data.get("videos", []))
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Готово", callback_data="cyw:vids_done")
    builder.add(cancel_btn())
    await show(
        callback.message,
        f"Шаг 3/6. Отправляйте видеофайлы или ссылки — они попадут в набор цикла.\nДобавлено: {count}. "
        "Когда закончите, нажмите «Готово».",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(CycleWizard.videos)
async def wiz_videos(message: Message, state: FSMContext) -> None:
    if message.video is not None:
        source, kind, duration = message.video.file_id, "file", message.video.duration or 0
        title = message.video.file_name or f"video_{message.video.file_unique_id}"
    elif message.text and message.text.startswith(("http://", "https://")):
        source, kind, duration, title = message.text.strip(), "url", 0, message.text.strip()[:80]
    else:
        await message.answer("Пришлите видеофайл или ссылку.")
        return
    async with session_scope() as session:
        video = VideoAsset(user_id=message.from_user.id, source=source, kind=kind, duration=duration, title=title)
        session.add(video)
        await session.flush()
        video_id = video.id
    data = await state.get_data()
    videos = data.get("videos", []) + [video_id]
    await state.update_data(videos=videos)
    await message.answer(f"🎬 Видео добавлено (всего {len(videos)}).")


@router.callback_query(F.data == "cyw:vids_done")
async def wiz_vids_done(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("videos"):
        await callback.answer("Добавьте хотя бы одно видео", show_alert=True)
        return
    await state.set_state(CycleWizard.descriptions)
    builder = InlineKeyboardBuilder()
    builder.button(text="⏭ Пропустить", callback_data="cyw:desc_skip")
    builder.add(cancel_btn())
    await show(
        callback.message,
        "Шаг 4/6. <b>Описания</b>\n\nОтправьте один или несколько вариантов описаний — каждый с новой строки. "
        "Несколько вариантов запускают A/B-тест внутри цикла. Поддерживаются переменные {date}, {day}.",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(CycleWizard.descriptions)
async def wiz_desc(message: Message, state: FSMContext) -> None:
    variants = [line.strip() for line in (message.text or "").split("\n") if line.strip()]
    if not variants:
        await message.answer("Пришлите хотя бы один вариант или нажмите «Пропустить».")
        return
    await state.update_data(descriptions=variants)
    await state.set_state(CycleWizard.hashtags)
    builder = InlineKeyboardBuilder()
    builder.button(text="⏭ Пропустить", callback_data="cyw:tags_skip")
    builder.add(cancel_btn())
    await message.answer(
        f"✅ Вариантов описаний: {len(variants)}."
        + (" Будет проведён A/B-тест." if len(variants) > 1 else ""),
        reply_markup=builder.as_markup(),
    )
    await message.answer(
        "Шаг 5/6. <b>Хештеги</b>\n\nОтправьте один или несколько наборов хештегов — каждый с новой строки. "
        "Несколько наборов будут автоматически ротироваться.",
        reply_markup=None,
    )


@router.callback_query(F.data == "cyw:desc_skip")
async def wiz_desc_skip(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(descriptions=[])
    await state.set_state(CycleWizard.hashtags)
    builder = InlineKeyboardBuilder()
    builder.button(text="⏭ Пропустить", callback_data="cyw:tags_skip")
    builder.add(cancel_btn())
    await show(callback.message, "Шаг 5/6. Отправьте наборы хештегов (каждый с новой строки) или пропустите:", builder.as_markup())
    await callback.answer()


@router.message(CycleWizard.hashtags)
async def wiz_tags(message: Message, state: FSMContext) -> None:
    variants = [line.strip() for line in (message.text or "").split("\n") if line.strip()]
    await state.update_data(hashtags=variants)
    await state.set_state(CycleWizard.schedule)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await message.answer(
        "Шаг 6/6. <b>Расписание</b>\n\nОтправьте интервал в часах (например <code>12</code>) "
        "или конкретное время через запятую (например <code>09:00,18:00</code>). "
        "Случайный разброс добавится автоматически.",
        reply_markup=builder.as_markup(),
    )


@router.callback_query(F.data == "cyw:tags_skip")
async def wiz_tags_skip(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(hashtags=[])
    await state.set_state(CycleWizard.schedule)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "Шаг 6/6. Отправьте интервал в часах (например <code>12</code>) или время (например <code>09:00,18:00</code>):",
        builder.as_markup(),
    )
    await callback.answer()


@router.message(CycleWizard.schedule)
async def wiz_schedule(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if ":" in text:
        times = ",".join(t.strip() for t in text.split(",") if ":" in t)
        await state.update_data(interval_hours=24.0, times_of_day=times)
    else:
        try:
            interval = float(text.replace(",", "."))
        except ValueError:
            await message.answer("Нужно число часов или время вида <code>09:00,18:00</code>.")
            return
        await state.update_data(interval_hours=max(interval, 1.0), times_of_day="")
    await state.set_state(CycleWizard.limit)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await message.answer(
        "🛑 Отправьте лимит публикаций для автоостановки (число) или <code>0</code>, если без лимита. "
        "Также цикл сам остановится при просадке здоровья или ограничениях.",
        reply_markup=builder.as_markup(),
    )


@router.message(CycleWizard.limit)
async def wiz_limit(message: Message, state: FSMContext) -> None:
    try:
        target = max(0, int((message.text or "").strip()))
    except ValueError:
        await message.answer("Нужно целое число или 0.")
        return
    await state.update_data(target=target, rotation="sequential")
    await render_wiz_summary(message, state)


async def render_wiz_summary(message, state: FSMContext) -> None:
    data = await state.get_data()
    rotation = data.get("rotation", "sequential")
    lines = [
        "🧾 <b>Сводка цикла</b>",
        "",
        f"Название: {esc(data.get('name', ''))}",
        f"Аккаунтов: {len(data.get('accounts', []))}",
        f"Видео в наборе: {len(data.get('videos', []))}",
        f"Вариантов описаний: {len(data.get('descriptions', []))}",
        f"Наборов хештегов: {len(data.get('hashtags', []))}",
        f"Интервал: {data.get('interval_hours', 12):g} ч" + (f", окна: {data['times_of_day']}" if data.get("times_of_day") else ""),
        f"Лимит публикаций: {data.get('target', 0) or 'без лимита'}",
        f"Ротация видео: {ru.ROTATION_LABELS.get(rotation, rotation)}",
    ]
    builder = InlineKeyboardBuilder()
    builder.button(text=f"🔀 Ротация: {ru.ROTATION_LABELS.get(rotation, rotation)}", callback_data="cyw:rotnext")
    builder.button(text="✅ Создать цикл", callback_data="cyw:done")
    builder.add(cancel_btn())
    builder.adjust(1)
    await show(message, "\n".join(lines), builder.as_markup())


ROTATION_ORDER = ["sequential", "random", "no_repeat"]


@router.callback_query(F.data == "cyw:rotnext")
async def wiz_rot_next(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    current = data.get("rotation", "sequential")
    nxt = ROTATION_ORDER[(ROTATION_ORDER.index(current) + 1) % len(ROTATION_ORDER)]
    await state.update_data(rotation=nxt)
    await render_wiz_summary(callback.message, state)
    await callback.answer()


@router.callback_query(F.data == "cyw:done")
async def wiz_done(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    await callback.answer("Создаю цикл…")
    async with session_scope() as session:
        st = await get_settings(session, callback.from_user.id)
        cycle = await cycles_service.create_cycle(
            session,
            callback.from_user.id,
            name=data.get("name", "Цикл"),
            account_ids=data.get("accounts", []),
            video_ids=data.get("videos", []),
            description_variants=data.get("descriptions", []),
            hashtag_variants=data.get("hashtags", []),
            interval_hours=data.get("interval_hours", 12.0),
            jitter_minutes=st.jitter_minutes,
            target_count=data.get("target", 0),
            rotation=data.get("rotation", "sequential"),
            times_of_day=data.get("times_of_day", ""),
        )
        cycle_id = cycle.id
    await state.clear()
    await render_cycle_card(callback.message, callback.from_user.id, cycle_id)
    await action_log.log(callback.from_user.id, "cycle_create", str(cycle_id))


# ------------------------------------------------------------------ очередь

@screen("queue")
async def render_queue(message, user_id: int) -> None:
    async with session_scope() as session:
        items = list(
            (
                await session.execute(
                    QueueItem.__table__.select().where(QueueItem.user_id == user_id, QueueItem.status == "pending").order_by(QueueItem.id.desc())
                )
            ).mappings().all()
        )
        accounts = {row["id"]: row["username"] for row in (await session.execute(Account.__table__.select().where(Account.user_id == user_id))).mappings()}
    lines = ["📥 <b>Очередь видео</b>", "", "Бот публикует элементы очереди с учётом лимитов и разметки:", ""]
    builder = InlineKeyboardBuilder()
    if not items:
        lines.append("Очередь пуста.")
    for item in items[:15]:
        when = fmt_dt(item["scheduled_at"]) if item["scheduled_at"] else "как только возможно"
        username = accounts.get(item["account_id"], "?")
        lines.append(f"• видео #{item['video_id']} → @{esc(username)} — {when}")
        builder.button(text=f"🗑 #{item['id']}", callback_data=f"q:del:{item['id']}")
    builder.button(text="➕ Добавить в очередь", callback_data="q:add")
    builder.add(back_btn("auto_main"))
    builder.adjust(3)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data == "auto:queue")
async def cb_queue(callback: CallbackQuery) -> None:
    await render_queue(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data.startswith("q:del:"))
async def cb_q_del(callback: CallbackQuery) -> None:
    item_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        item = await session.get(QueueItem, item_id)
        if item is not None:
            await session.delete(item)
    await render_queue(callback.message, callback.from_user.id)
    await callback.answer("Удалено")


@router.callback_query(F.data == "q:add")
async def cb_q_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(QueueAdd.video)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(callback.message, "📥 <b>Добавление в очередь</b>\n\nОтправьте видеофайл или ссылку:", builder.as_markup())
    await callback.answer()


@router.message(QueueAdd.video)
async def q_video(message: Message, state: FSMContext) -> None:
    if message.video is not None:
        source, kind, duration = message.video.file_id, "file", message.video.duration or 0
        title = message.video.file_name or f"video_{message.video.file_unique_id}"
    elif message.text and message.text.startswith(("http://", "https://")):
        source, kind, duration, title = message.text.strip(), "url", 0, message.text.strip()[:80]
    else:
        await message.answer("Пришлите видеофайл или ссылку.")
        return
    async with session_scope() as session:
        video = VideoAsset(user_id=message.from_user.id, source=source, kind=kind, duration=duration, title=title)
        session.add(video)
        await session.flush()
        video_id = video.id
        accounts = list(
            (await session.execute(Account.__table__.select().where(Account.user_id == message.from_user.id))).mappings().all()
        )
    await state.update_data(video_id=video_id)
    await state.set_state(QueueAdd.account)
    builder = InlineKeyboardBuilder()
    for acc in accounts:
        builder.button(text=f"@{acc['username']}", callback_data=f"qadd:acc:{acc['id']}")
    builder.add(cancel_btn())
    builder.adjust(2)
    await message.answer("Выберите аккаунт для этого видео:", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("qadd:acc:"))
async def cb_q_acc(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != QueueAdd.account:
        await callback.answer()
        return
    acc_id = int(callback.data.split(":")[2])
    await state.update_data(account_id=acc_id)
    await state.set_state(QueueAdd.time)
    builder = InlineKeyboardBuilder()
    builder.button(text="🕒 Как можно скорее", callback_data="qadd:now")
    builder.add(cancel_btn())
    await show(callback.message, "⏰ Когда опубликовать? Для конкретного времени отправьте <code>ДД.ММ ЧЧ:ММ</code>:", builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "qadd:now")
async def cb_q_now(callback: CallbackQuery, state: FSMContext) -> None:
    await _create_queue_item(callback.message, state, None)
    await callback.answer()


@router.message(QueueAdd.time)
async def q_time(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    parsed = None
    for fmt in ("%d.%m.%Y %H:%M", "%d.%m %H:%M"):
        try:
            parsed = datetime.strptime(text, fmt)
            if parsed.year == 1900:
                parsed = parsed.replace(year=datetime.now().year)
            break
        except ValueError:
            continue
    if parsed is None or parsed <= datetime.now():
        await message.answer("Формат: <code>ДД.ММ ЧЧ:ММ</code>, время должно быть в будущем.")
        return
    await _create_queue_item(message, state, parsed)


async def _create_queue_item(message: Message, state: FSMContext, scheduled_at: datetime | None) -> None:
    data = await state.get_data()
    async with session_scope() as session:
        session.add(
            QueueItem(
                user_id=message.from_user.id,
                video_id=data.get("video_id"),
                account_id=data.get("account_id"),
                scheduled_at=scheduled_at,
            )
        )
    await state.clear()
    when = fmt_dt(scheduled_at) if scheduled_at else "как можно скорее"
    await message.answer(f"✅ Добавлено в очередь ({when}).")
    await render_queue(message, message.from_user.id)


# ------------------------------------------------------- параметры и расписание

@router.callback_query(F.data == "auto:set")
async def cb_auto_set(callback: CallbackQuery) -> None:
    async with session_scope() as session:
        st = await get_settings(session, callback.from_user.id)
        text = (
            "⚙️ <b>Глобальные параметры автозагрузки</b>\n\n"
            f"📏 Публикаций в день на аккаунт: {st.max_posts_per_day}\n"
            f"⏳ Минимальный интервал: {st.min_interval_hours:g} ч\n"
            f"🎲 Случайный разброс: до {st.jitter_minutes} мин\n"
            f"{'✅' if st.auto_pause_on_warning else '⬜'} Автопауза при предупреждениях\n"
            f"📊 Сбор метрик: T+{st.metric_offsets_hours.replace(',', 'ч, T+')}ч\n\n"
            "Изменить значения можно в разделе «Настройки → Безопасность и лимиты».\n\n"
            "🛡 При снижении здоровья бот предложит режим восстановления и уменьшит частоту публикаций."
        )
    builder = InlineKeyboardBuilder()
    builder.add(back_btn("auto_main"))
    await show(callback.message, text, builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "auto:sched")
async def cb_schedule(callback: CallbackQuery) -> None:
    async with session_scope() as session:
        cycles = list(
            (
                await session.execute(
                    Cycle.__table__.select().where(Cycle.user_id == callback.from_user.id, Cycle.status == "active")
                )
            ).mappings().all()
        )
        queue = list(
            (
                await session.execute(
                    QueueItem.__table__.select().where(QueueItem.user_id == callback.from_user.id, QueueItem.status == "pending")
                )
            ).mappings().all()
        )
        scheduled = list(
            (
                await session.execute(
                    Publication.__table__.select().where(Publication.status == "scheduled").order_by(Publication.scheduled_at)
                )
            ).mappings().all()
        )
        acc_names = {
            row["id"]: row["username"]
            for row in (await session.execute(Account.__table__.select().where(Account.user_id == callback.from_user.id))).mappings()
        }
    lines = ["🗓 <b>Расписание</b>", "", "🔁 Циклы:"]
    if cycles:
        for cycle in sorted(cycles, key=lambda c: c["next_due_at"] or datetime.max):
            lines.append(f"• {esc(cycle['name'])} — следующая публикация {fmt_dt(cycle['next_due_at'])}")
    else:
        lines.append("Активных циклов нет.")
    lines.append("\n📥 Очередь:")
    if queue:
        for item in queue[:10]:
            lines.append(f"• видео #{item['video_id']} — {fmt_dt(item['scheduled_at']) if item['scheduled_at'] else 'как можно скорее'}")
    else:
        lines.append("Пусто.")
    lines.append("\n⏰ Отложенные публикации:")
    if scheduled:
        for pub in scheduled[:10]:
            lines.append(f"• @{esc(acc_names.get(pub['account_id'], '?'))} — {fmt_dt(pub['scheduled_at'])}")
    else:
        lines.append("Нет.")
    builder = InlineKeyboardBuilder()
    builder.add(back_btn("auto_main"))
    await show(callback.message, "\n".join(lines), builder.as_markup())
    await callback.answer()
