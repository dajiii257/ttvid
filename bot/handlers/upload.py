from __future__ import annotations

import json
from datetime import datetime

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..db.database import session_scope
from ..db.models import (
    Account,
    Cycle,
    CycleItem,
    DescriptionTemplate,
    Publication,
    QueueItem,
    UploadDraft,
    UserSettings,
    VideoAsset,
)
from ..db.helpers import get_settings
from ..fsm.states import Upload
from ..keyboards.common import back_btn, cancel_btn
from ..services import publishing
from ..services import action_log, safety
from ..tiktok.factory import get_provider
from ..utils import esc, fmt_dt
from .common import show

router = Router(name="upload")
provider = get_provider()


# ---------------------------------------------------------------- меню раздела

async def render_upload_menu(message, user_id: int) -> None:
    async with session_scope() as session:
        draft = (
            await session.execute(UploadDraft.__table__.select().where(UploadDraft.user_id == user_id))
        ).mappings().first()
        last_pub = (
            await session.execute(
                Publication.__table__.select()
                .join(Account, Account.id == Publication.account_id)
                .where(Account.user_id == user_id)
                .order_by(Publication.id.desc())
            )
        ).mappings().first()
    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Новая публикация", callback_data="upl:new")
    if draft:
        builder.button(text=f"📂 Черновик от {fmt_dt(draft['updated_at'])}", callback_data="upl:resume")
    if last_pub:
        builder.button(text="🔁 Повторить последнюю публикацию", callback_data="upl:repeat")
    builder.add(back_btn("menu"))
    builder.adjust(1)
    await show(
        message,
        "📤 <b>Загрузка видео</b>\n\nМастер публикации проведёт по шагам: аккаунты → видео → описание → "
        "хештеги → звук → параметры → предпросмотр. Незавершённую публикацию можно сохранить в черновик.",
        builder.as_markup(),
    )


@router.callback_query(F.data == "upl:new")
async def cb_new_upload(callback: CallbackQuery, state: FSMContext) -> None:
    await start_upload(callback, state, prefilled_accounts=None, prefilled_videos=None)


# ---------------------------------------------------------------- черновики

DRAFT_KEYS = (
    "accounts", "video_id", "description", "hashtags", "sound", "scheduled_at",
    "allow_comments", "allow_duet", "allow_stitch", "last_tpl_id", "last_hs_id",
)


def _draft_payload(data: dict) -> dict:
    return {key: data[key] for key in DRAFT_KEYS if data.get(key) not in (None, "", [])}


async def _delete_draft(session, user_id: int) -> None:
    row = (await session.execute(UploadDraft.__table__.select().where(UploadDraft.user_id == user_id))).mappings().first()
    if row:
        draft = await session.get(UploadDraft, row["id"])
        if draft is not None:
            await session.delete(draft)


@router.callback_query(F.data == "upl:save")
async def cb_save_draft(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    payload = _draft_payload(data)
    if not payload:
        await callback.answer("Нечего сохранять — пройдите хотя бы пару шагов", show_alert=True)
        return
    async with session_scope() as session:
        await _delete_draft(session, callback.from_user.id)
        session.add(UploadDraft(user_id=callback.from_user.id, data=json.dumps(payload, ensure_ascii=False)))
    await callback.answer("💾 Черновик сохранён. Вернуться к нему можно в разделе «Загрузка»")


@router.callback_query(F.data == "upl:resume")
async def cb_resume_draft(callback: CallbackQuery, state: FSMContext) -> None:
    async with session_scope() as session:
        row = (
            await session.execute(UploadDraft.__table__.select().where(UploadDraft.user_id == callback.from_user.id))
        ).mappings().first()
    if not row:
        await callback.answer("Черновик не найден", show_alert=True)
        return
    try:
        payload = json.loads(row["data"])
    except (json.JSONDecodeError, ValueError):
        payload = {}
    await state.clear()
    await state.set_state(Upload.sound)  # мастер активен
    await state.update_data(**payload)
    await render_params(callback.message, state)
    await callback.answer("Черновик восстановлен")


@router.callback_query(F.data == "upl:ddel")
async def cb_draft_delete(callback: CallbackQuery) -> None:
    async with session_scope() as session:
        await _delete_draft(session, callback.from_user.id)
    await render_upload_menu(callback.message, callback.from_user.id)
    await callback.answer("Черновик удалён")


# ---------------------------------------------------------------- повтор последней

@router.callback_query(F.data == "upl:repeat")
async def cb_repeat_last(callback: CallbackQuery, state: FSMContext) -> None:
    async with session_scope() as session:
        row = (
            await session.execute(
                Publication.__table__.select()
                .join(Account, Account.id == Publication.account_id)
                .where(Account.user_id == callback.from_user.id)
                .order_by(Publication.id.desc())
            )
        ).mappings().first()
    if not row:
        await callback.answer("Публикаций ещё не было", show_alert=True)
        return
    await state.clear()
    await state.update_data(
        accounts=[row["account_id"]],
        description=row["description"] or "",
        hashtags=row["hashtags"] or "",
        sound=row["sound"] or "",
        allow_comments=bool(row["allow_comments"]),
        allow_duet=bool(row["allow_duet"]),
        allow_stitch=bool(row["allow_stitch"]),
    )
    await state.set_state(Upload.video)
    builder = InlineKeyboardBuilder()
    builder.add(cancel_btn())
    await show(
        callback.message,
        "🔁 <b>Повтор последней публикации</b>\n\n"
        f"Описание, хештеги, звук и параметры подставлены от публикации #{row['id']}.\n"
        "Осталось отправить новое видео (файлом или ссылкой):",
        builder.as_markup(),
    )
    await callback.answer()


# ---------------------------------------------------------------- старт

async def start_upload(callback: CallbackQuery, state: FSMContext, prefilled_accounts, prefilled_videos) -> None:
    await state.clear()
    await state.set_state(Upload.accounts)
    await state.update_data(accounts=prefilled_accounts or [], videos=prefilled_videos or [])
    await render_accounts_step(callback.message, callback.from_user.id, prefilled_accounts or [])
    await callback.answer()


async def render_accounts_step(message, user_id: int, selected: list[int]) -> None:
    async with session_scope() as session:
        accounts = list(
            (await session.execute(Account.__table__.select().where(Account.user_id == user_id))).mappings().all()
        )
    if not accounts:
        await show(message, "📤 <b>Загрузка видео</b>\n\nСначала добавьте хотя бы один аккаунт в разделе «Аккаунты».")
        return
    lines = ["📤 <b>Загрузка видео</b>", "", "Шаг 1/7. Выберите аккаунты (можно несколько):"]
    builder = InlineKeyboardBuilder()
    for acc in accounts:
        mark = "✅" if acc["id"] in selected else "⬜"
        lines.append(f"{mark} @{esc(acc['username'])}")
        builder.button(text=f"{mark} @{acc['username']}", callback_data=f"upl:acc:{acc['id']}")
    builder.button(text="➡️ Далее", callback_data="upl:accs_done")
    builder.add(cancel_btn())
    builder.adjust(2)
    await show(message, "\n".join(lines), builder.as_markup())


@router.callback_query(F.data.startswith("upl:acc:"))
async def cb_acc_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != Upload.accounts:
        await callback.answer()
        return
    account_id = int(callback.data.split(":")[2])
    data = await state.get_data()
    selected: list[int] = data.get("accounts", [])
    if account_id in selected:
        selected.remove(account_id)
    else:
        selected.append(account_id)
    await state.update_data(accounts=selected)
    await render_accounts_step(callback.message, callback.from_user.id, selected)
    await callback.answer()


@router.callback_query(F.data == "upl:accs_done")
async def cb_accs_done(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("accounts"):
        await callback.answer("Выберите хотя бы один аккаунт", show_alert=True)
        return
    if data.get("videos"):
        # видео уже передано (например, после публикации)
        await state.set_state(Upload.description)
        await state.update_data(video_id=data["videos"][0])
        await render_description_step(callback.message, user_id=callback.from_user.id)
    else:
        await state.set_state(Upload.video)
        builder = InlineKeyboardBuilder()
        builder.add(cancel_btn())
        await show(
            callback.message,
            "Шаг 2/7. Отправьте видеофайл сообщением или пришлите ссылку на видео:",
            builder.as_markup(),
        )
    await callback.answer()


# ---------------------------------------------------------------- видео

@router.message(Upload.video)
async def video_message(message: Message, state: FSMContext) -> None:
    if message.video is not None:
        source, kind, duration = message.video.file_id, "file", message.video.duration or 0
        title = message.video.file_name or f"video_{message.video.file_unique_id}"
    elif message.text and (message.text.startswith("http://") or message.text.startswith("https://")):
        source, kind, duration, title = message.text.strip(), "url", 0, message.text.strip()[:80]
    else:
        await message.answer("Пришлите видеофайл или ссылку (http/https).")
        return

    async with session_scope() as session:
        video = VideoAsset(user_id=message.from_user.id, source=source, kind=kind, duration=duration, title=title)
        session.add(video)
        await session.flush()
        video_id = video.id
    await state.update_data(video_id=video_id)
    await state.set_state(Upload.description)

    builder = InlineKeyboardBuilder()
    builder.button(text="➡️ Далее: описание", callback_data="upl:next_desc")
    builder.add(cancel_btn())
    await message.answer(publishing.video_analysis(duration), reply_markup=builder.as_markup())


@router.callback_query(F.data == "upl:next_desc")
async def cb_next_desc(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Upload.description)
    await render_description_step(callback.message, user_id=callback.from_user.id)
    await callback.answer()


# ---------------------------------------------------------------- описание

async def render_description_step(message, user_id: int | None = None, state: FSMContext | None = None) -> None:
    builder = InlineKeyboardBuilder()
    async with session_scope() as session:
        uid = user_id or (await state.get_data()).get("user_id")
        templates = list(
            (await session.execute(DescriptionTemplate.__table__.select().where(DescriptionTemplate.user_id == uid))).mappings().all()
        )
    for tpl in templates[:6]:
        builder.button(text=f"📝 {tpl['name']}", callback_data=f"upl:tpl:{tpl['id']}")
    builder.button(text="🎲 Сгенерировать варианты", callback_data="upl:descgen")
    builder.button(text="➡️ Далее: хештеги", callback_data="upl:next_tags")
    builder.add(cancel_btn())
    builder.adjust(2)
    await show(
        message,
        "Шаг 3/7. <b>Описание</b>\n\nОтправьте текст описания сообщением, выберите шаблон "
        "или сгенерируйте варианты. Переменные: {date}, {day}.",
        builder.as_markup(),
    )


@router.message(Upload.description)
async def desc_message(message: Message, state: FSMContext) -> None:
    await state.update_data(description=(message.text or "").strip())
    builder = InlineKeyboardBuilder()
    builder.button(text="🎲 Сгенерировать варианты", callback_data="upl:descgen")
    builder.button(text="➡️ Далее: хештеги", callback_data="upl:next_tags")
    builder.add(cancel_btn())
    builder.adjust(2)
    await message.answer(f"✅ Описание сохранено:\n«{esc((message.text or '').strip()[:200])}»", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("upl:tpl:"))
async def cb_desc_tpl(callback: CallbackQuery, state: FSMContext) -> None:
    tpl_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        tpl = await session.get(DescriptionTemplate, tpl_id)
        text = publishing.render_template(tpl.text) if tpl else ""
    await state.update_data(description=text, last_tpl_id=tpl_id)
    builder = InlineKeyboardBuilder()
    builder.button(text="🎲 Сгенерировать варианты", callback_data="upl:descgen")
    builder.button(text="➡️ Далее: хештеги", callback_data="upl:next_tags")
    builder.add(cancel_btn())
    builder.adjust(2)
    await show(callback.message, f"✅ Описание из шаблона:\n«{esc(text[:300])}»", builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "upl:descgen")
async def cb_desc_gen(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    variants = publishing.generate_description_variants(data.get("description", ""))
    await state.update_data(desc_variants=variants)
    builder = InlineKeyboardBuilder()
    for index, variant in enumerate(variants):
        preview = variant.replace("\n", " ")[:48]
        builder.button(text=f"Вариант {index + 1}: {preview}…", callback_data=f"upl:descv:{index}")
    builder.button(text="➡️ Далее: хештеги", callback_data="upl:next_tags")
    builder.add(cancel_btn())
    builder.adjust(1)
    await show(callback.message, "🎲 Выберите вариант описания:", builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("upl:descv:"))
async def cb_desc_pick(callback: CallbackQuery, state: FSMContext) -> None:
    index = int(callback.data.split(":")[2])
    data = await state.get_data()
    variants = data.get("desc_variants", [])
    if 0 <= index < len(variants):
        await state.update_data(description=variants[index])
        await callback.answer(f"Выбран вариант {index + 1}")
    builder = InlineKeyboardBuilder()
    builder.button(text="➡️ Далее: хештеги", callback_data="upl:next_tags")
    builder.add(cancel_btn())
    await show(callback.message, "✅ Описание обновлено. Продолжаем?", builder.as_markup())


# ---------------------------------------------------------------- хештеги

@router.callback_query(F.data == "upl:next_tags")
async def cb_next_tags(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Upload.hashtags)
    await render_hashtags_step(callback.message, callback.from_user.id)
    await callback.answer()


async def render_hashtags_step(message, user_id: int) -> None:
    async with session_scope() as session:
        suggested = await publishing.suggest_hashtag_sets(session, user_id)
    builder = InlineKeyboardBuilder()
    lines = ["Шаг 4/7. <b>Хештеги</b>", "", "Умный подбор на основе ниши и истории успешных публикаций:", ""]
    for tag_set in suggested[:6]:
        builder.button(text=f"#️⃣ {tag_set.name}"[:60], callback_data=f"upl:hs:{tag_set.id}")
        lines.append(f"• {esc(tag_set.name)}: {esc(tag_set.hashtags[:50])}")
    if not suggested:
        lines.append("Наборов пока нет — введите хештеги вручную.")
    builder.button(text="➡️ Далее: звук", callback_data="upl:next_sound")
    builder.add(cancel_btn())
    builder.adjust(2)
    await show(message, "\n".join(lines), builder.as_markup())


@router.message(Upload.hashtags)
async def tags_message(message: Message, state: FSMContext) -> None:
    await state.update_data(hashtags=(message.text or "").strip())
    builder = InlineKeyboardBuilder()
    builder.button(text="➡️ Далее: звук", callback_data="upl:next_sound")
    builder.add(cancel_btn())
    await message.answer("✅ Хештеги сохранены.", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("upl:hs:"))
async def cb_hs_pick(callback: CallbackQuery, state: FSMContext) -> None:
    set_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        if set_id < 0:  # связка
            from ..db.models import Combo

            combo = await session.get(Combo, -set_id)
            tags = combo.hashtags if combo else ""
            if combo:
                combo.uses += 1
        else:
            from ..db.models import HashtagSet

            tag_set = await session.get(HashtagSet, set_id)
            tags = tag_set.hashtags if tag_set else ""
    await state.update_data(hashtags=tags, last_hs_id=set_id if set_id > 0 else None)
    builder = InlineKeyboardBuilder()
    builder.button(text="➡️ Далее: звук", callback_data="upl:next_sound")
    builder.add(cancel_btn())
    await show(callback.message, f"✅ Хештеги применены: {esc(tags[:120])}", builder.as_markup())
    await callback.answer()


# ---------------------------------------------------------------- звук

@router.callback_query(F.data == "upl:next_sound")
async def cb_next_sound(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Upload.sound)
    sounds = await provider.sound_suggestions()
    builder = InlineKeyboardBuilder()
    lines = ["Шаг 5/7. <b>Звук</b>", "", "Рекомендации на основе данных по нише:", ""]
    for index, sound in enumerate(sounds):
        builder.button(text=sound[:48], callback_data=f"upl:snd:{index}")
        lines.append(f"• {esc(sound)}")
    builder.button(text="🔇 Оригинальный звук (без замены)", callback_data="upl:sndnone")
    builder.button(text="➡️ Далее: параметры", callback_data="upl:params")
    builder.add(cancel_btn())
    builder.adjust(1)
    await state.update_data(sounds=sounds)
    await show(callback.message, "\n".join(lines), builder.as_markup())
    await callback.answer()


@router.message(Upload.sound)
async def sound_message(message: Message, state: FSMContext) -> None:
    await state.update_data(sound=(message.text or "").strip())
    builder = InlineKeyboardBuilder()
    builder.button(text="➡️ Далее: параметры", callback_data="upl:params")
    builder.add(cancel_btn())
    await message.answer("✅ Звук сохранён.", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("upl:snd:"))
async def cb_snd_pick(callback: CallbackQuery, state: FSMContext) -> None:
    index = int(callback.data.split(":")[2])
    data = await state.get_data()
    sounds = data.get("sounds", [])
    if 0 <= index < len(sounds):
        await state.update_data(sound=sounds[index])
        await callback.answer("Звук выбран")
    builder = InlineKeyboardBuilder()
    builder.button(text="➡️ Далее: параметры", callback_data="upl:params")
    await show(callback.message, "✅ Звук выбран. Продолжаем?", builder.as_markup())


@router.callback_query(F.data == "upl:sndnone")
async def cb_snd_none(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(sound="")
    await callback.answer("Оригинальный звук")
    builder = InlineKeyboardBuilder()
    builder.button(text="➡️ Далее: параметры", callback_data="upl:params")
    await show(callback.message, "✅ Оставляем оригинальный звук.", builder.as_markup())


# ---------------------------------------------------------------- параметры

@router.callback_query(F.data == "upl:params")
async def cb_params(callback: CallbackQuery, state: FSMContext) -> None:
    await render_params(callback.message, state)
    await callback.answer()


async def render_params(message, state: FSMContext) -> None:
    data = await state.get_data()
    scheduled = data.get("scheduled_at", "")
    comments = data.get("allow_comments", True)
    duet = data.get("allow_duet", True)
    stitch = data.get("allow_stitch", True)
    builder = InlineKeyboardBuilder()
    time_label = f"🕒 Время: {scheduled.replace('T', ' ')}" if scheduled else "🕒 Время: опубликовать сейчас"
    builder.button(text=time_label, callback_data="upl:timebtn")
    builder.button(text=f"{'✅' if comments else '⬜'} Комментарии", callback_data="upl:t:comments")
    builder.button(text=f"{'✅' if duet else '⬜'} Duet", callback_data="upl:t:duet")
    builder.button(text=f"{'✅' if stitch else '⬜'} Stitch", callback_data="upl:t:stitch")
    builder.button(text="🖼 Обложка: авто (первый кадр)", callback_data="upl:noop")
    builder.button(text="💾 Сохранить черновик", callback_data="upl:save")
    builder.button(text="➡️ К предпросмотру", callback_data="upl:preview")
    builder.add(cancel_btn())
    builder.adjust(1)
    await show(
        message,
        "Шаг 6/7. <b>Параметры публикации</b>\n\nНастройте параметры:",
        builder.as_markup(),
    )


@router.callback_query(F.data.startswith("upl:t:"))
async def cb_param_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    key = {"comments": "allow_comments", "duet": "allow_duet", "stitch": "allow_stitch"}[callback.data.split(":")[2]]
    data = await state.get_data()
    await state.update_data({key: not data.get(key, True)})
    await render_params(callback.message, state)
    await callback.answer()


@router.callback_query(F.data == "upl:noop")
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer("Обложка будет выбрана автоматически")


@router.callback_query(F.data == "upl:timebtn")
async def cb_time_btn(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Upload.time)
    builder = InlineKeyboardBuilder()
    builder.button(text="🕒 Опубликовать сейчас", callback_data="upl:timenow")
    builder.add(cancel_btn())
    await show(
        callback.message,
        "⏰ Отправьте время выхода в формате <code>ДД.ММ ЧЧ:ММ</code> или <code>ДД.ММ.ГГГГ ЧЧ:ММ</code>:",
        builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data == "upl:timenow")
async def cb_time_now(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Upload.sound)  # мастер активен
    await state.update_data(scheduled_at="")
    await cb_params(callback, state)


@router.message(Upload.time)
async def time_message(message: Message, state: FSMContext) -> None:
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
        await message.answer("Не могу разобрать время или оно в прошлом. Формат: <code>ДД.ММ ЧЧ:ММ</code>")
        return
    await state.update_data(scheduled_at=parsed.isoformat())
    await state.set_state(Upload.sound)  # мастер активен
    builder = InlineKeyboardBuilder()
    builder.button(text="➡️ К параметрам", callback_data="upl:params")
    await message.answer(f"✅ Публикация запланирована на {fmt_dt(parsed)}", reply_markup=builder.as_markup())


# ---------------------------------------------------------------- предпросмотр

@router.callback_query(F.data == "upl:preview")
async def cb_preview(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("video_id"):
        await callback.answer("Сначала выберите видео", show_alert=True)
        return
    async with session_scope() as session:
        accounts = []
        for acc_id in data.get("accounts", []):
            acc = await session.get(Account, acc_id)
            if acc:
                accounts.append(acc.username)
    scheduled = data.get("scheduled_at", "")
    lines = [
        "👀 <b>Предпросмотр публикации</b>",
        "",
        f"👤 Аккаунты: {', '.join('@' + esc(u) for u in accounts)}",
        f"🎬 Видео: #{data.get('video_id')}",
        f"📝 Описание: {esc((data.get('description') or '—')[:150])}",
        f"#️⃣ Хештеги: {esc((data.get('hashtags') or '—')[:100])}",
        f"🎵 Звук: {esc(data.get('sound') or 'оригинальный')}",
        f"🕒 Время: {scheduled.replace('T', ' ') if scheduled else 'сейчас'}",
        f"💬 Комментарии: {'разрешены' if data.get('allow_comments', True) else 'запрещены'}",
        f"🤝 Duet: {'да' if data.get('allow_duet', True) else 'нет'} | ✂️ Stitch: {'да' if data.get('allow_stitch', True) else 'нет'}",
        "🖼 Обложка: авто",
    ]
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Подтвердить и опубликовать", callback_data="upl:run")
    builder.button(text="⬅️ К параметрам", callback_data="upl:params")
    builder.add(cancel_btn())
    builder.adjust(1)
    await show(callback.message, "\n".join(lines), builder.as_markup())
    await callback.answer()


# ---------------------------------------------------------------- запуск

@router.callback_query(F.data == "upl:run")
async def cb_run(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    video_id = data.get("video_id")
    account_ids = data.get("accounts", [])
    if not video_id or not account_ids:
        await callback.answer("Недостаточно данных", show_alert=True)
        return
    await callback.answer("Запускаю публикацию…")
    scheduled_iso = data.get("scheduled_at", "")

    results: list[str] = []
    async with session_scope() as session:
        video = await session.get(VideoAsset, video_id)
        st = await get_settings(session, callback.from_user.id)
        # последние использованные параметры становятся значениями по умолчанию
        if data.get("last_tpl_id"):
            st.last_template_id = data["last_tpl_id"]
        if data.get("last_hs_id"):
            st.last_hashtag_set_id = data["last_hs_id"]
        for acc_id in account_ids:
            account = await session.get(Account, acc_id)
            if account is None or video is None:
                continue
            if scheduled_iso:
                # отложенная публикация
                session.add(
                    Publication(
                        account_id=account.id,
                        video_id=video.id,
                        description=data.get("description", ""),
                        hashtags=data.get("hashtags", ""),
                        sound=data.get("sound", ""),
                        status="scheduled",
                        scheduled_at=datetime.fromisoformat(scheduled_iso),
                        allow_comments=data.get("allow_comments", True),
                        allow_duet=data.get("allow_duet", True),
                        allow_stitch=data.get("allow_stitch", True),
                    )
                )
                results.append(f"⏰ @{esc(account.username)}: запланировано на {scheduled_iso.replace('T', ' ')}")
                continue
            ok, reason = await safety.can_publish(session, account, st)
            if not ok:
                results.append(f"⚠️ @{esc(account.username)}: {reason}")
                continue
            try:
                await publishing.execute_publish(
                    session,
                    provider,
                    account,
                    video,
                    st,
                    description=data.get("description", ""),
                    hashtags=data.get("hashtags", ""),
                    sound=data.get("sound", ""),
                    allow_comments=data.get("allow_comments", True),
                    allow_duet=data.get("allow_duet", True),
                    allow_stitch=data.get("allow_stitch", True),
                )
                results.append(f"✅ @{esc(account.username)}: опубликовано, сбор метрик запущен")
            except Exception as exc:
                results.append(f"❌ @{esc(account.username)}: {exc}")
        await _delete_draft(session, callback.from_user.id)

    await state.clear()
    builder = InlineKeyboardBuilder()
    builder.button(text="🔁 Создать цикл с этим видео", callback_data=f"upl:tocycle:{video_id}")
    builder.button(text="📥 Добавить в очередь", callback_data=f"upl:toqueue:{video_id}")
    builder.button(text="🏠 Главное меню", callback_data="back:menu")
    builder.adjust(1)
    await show(
        callback.message,
        "📤 <b>Результат публикации</b>\n\n" + "\n".join(results) + "\n\nМожно сразу добавить видео в цикл или очередь:",
        builder.as_markup(),
    )
    await action_log.log(callback.from_user.id, "upload_run", f"video={video_id}, accounts={len(account_ids)}")


@router.callback_query(F.data.startswith("upl:tocycle:"))
async def cb_to_cycle(callback: CallbackQuery, state: FSMContext) -> None:
    video_id = int(callback.data.split(":")[2])
    async with session_scope() as session:
        cycles = list(
            (
                await session.execute(
                    Cycle.__table__.select()
                    .where(Cycle.user_id == callback.from_user.id, Cycle.status.in_(["active", "paused"]))
                    .order_by(Cycle.id.desc())
                )
            ).mappings().all()
        )
    builder = InlineKeyboardBuilder()
    lines = [f"🔁 <b>Куда добавить видео #{video_id}?</b>", ""]
    for cycle in cycles[:10]:
        lines.append(f"• {esc(cycle['name'])}")
        builder.button(text=f"➕ В «{cycle['name'][:36]}»", callback_data=f"upl:intoc:{video_id}:{cycle['id']}")
    builder.button(text="🆕 Создать новый цикл", callback_data=f"upl:newcyc:{video_id}")
    builder.adjust(1)
    await show(callback.message, "\n".join(lines), builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("upl:intoc:"))
async def cb_into_cycle(callback: CallbackQuery) -> None:
    _, _, video_raw, cycle_raw = callback.data.split(":")
    video_id, cycle_id = int(video_raw), int(cycle_raw)
    cycle_name = ""
    async with session_scope() as session:
        cycle = await session.get(Cycle, cycle_id)
        if cycle is None or cycle.user_id != callback.from_user.id:
            await callback.answer("Цикл не найден", show_alert=True)
            return
        cycle_name = cycle.name
        session.add(CycleItem(cycle_id=cycle_id, video_id=video_id))
    await callback.message.answer(f"🎬 Видео #{video_id} добавлено в цикл «{esc(cycle_name)}».")
    await action_log.log(callback.from_user.id, "video_to_cycle", f"video={video_id}, cycle={cycle_id}")
    await callback.answer()


@router.callback_query(F.data.startswith("upl:newcyc:"))
async def cb_new_cycle_from_upload(callback: CallbackQuery, state: FSMContext) -> None:
    from .autoload import start_cycle_wizard

    video_id = int(callback.data.split(":")[2])
    await start_cycle_wizard(callback, state, prefilled_videos=[video_id])


@router.callback_query(F.data.startswith("upl:toqueue:"))
async def cb_to_queue(callback: CallbackQuery) -> None:
    video_id = int(callback.data.split(":")[2])
    added = 0
    async with session_scope() as session:
        accounts = list(
            (await session.execute(Account.__table__.select().where(Account.user_id == callback.from_user.id))).mappings().all()
        )
        for acc in accounts:
            if acc["status"] in ("banned", "shadow"):
                continue
            session.add(QueueItem(user_id=callback.from_user.id, video_id=video_id, account_id=acc["id"]))
            added += 1
    await callback.message.answer(f"📥 Видео добавлено в очередь для {added} аккаунтов. Бот опубликует его с учётом лимитов.")
    await callback.answer()
