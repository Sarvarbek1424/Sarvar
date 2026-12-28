from __future__ import annotations

import asyncio
import html
import io
import logging
import math
import os
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import Config
from database import Database
from handlers.common import format_quiz_card
from keyboards import (
    cancel_only_kb,
    main_menu_kb,
    question_count_kb,
    quiz_actions_kb,
    skip_or_cancel_kb,
    time_limit_kb,
)
from states import CreateQuizStates, FileImportStates
from utils.ai_parser import guess_mime, local_ocr_image, parse_with_gemini
from utils.file_parser import extract_content, is_image_file
from utils.question_parser import parse_extracted_content, parse_text_questions
from utils.text_utils import deduplicate_questions, format_time_limit_label

logger = logging.getLogger(__name__)
router = Router(name="file_upload")


def _clean_title_from_filename(filename: str) -> str:
    base = os.path.splitext(filename or "Test")[0]
    cleaned = base.replace("_", " ").replace("-", " ").strip()
    return (cleaned[:80] or "Yangi test").strip()


async def _parse_uploaded_bytes(
    config: Config,
    filename: str,
    data: bytes,
    mime_type: str | None = None,
) -> tuple[bool, list[dict[str, Any]], int, str, str]:
    """Parse any uploaded document or image into validated, deduplicated questions.

    Returns:
        (ok, unique_questions, removed_duplicates, source_type, error_or_warning_message)
    """
    is_img = is_image_file(filename, mime_type)

    # ---------- IMAGE FLOW ----------
    if is_img:
        resolved_mime = guess_mime(filename, mime_type or "image/jpeg")

        if config.gemini_api_key:
            ai_res = await parse_with_gemini(
                config=config,
                filename=filename,
                data=data,
                mime_type=resolved_mime,
            )
            if ai_res.ok and ai_res.questions:
                unique, removed = deduplicate_questions(ai_res.questions)
                note = ""
                if ai_res.missing_answers:
                    note = "⚠️ Ba'zi savollarda to'g'ri javob topilmadi — ular o'tkazib yuborildi."
                return True, unique, removed, "image", note
            if ai_res.unreadable:
                return (
                    False,
                    [],
                    0,
                    "image",
                    f"❌ Rasm matni tushunarsiz yoki xira: {html.escape(ai_res.message)}\n"
                    "Iltimos, aniqroq va yorug'roq rasm yuboring.",
                )
            if ai_res.missing_answers:
                return (
                    False,
                    [],
                    0,
                    "image",
                    "⚠️ Rasmdagi savollarda <b>to'g'ri javoblar ko'rsatilmagan</b>!\n"
                    "Talabga ko'ra, yuborilgan rasm/faylda savollar bilan birga javoblar ham bo'lishi shart.",
                )

        # Fallback: local Tesseract OCR (runs in threadpool so event loop stays responsive)
        ocr_ok, ocr_text = await asyncio.to_thread(local_ocr_image, data)
        if not ocr_ok:
            if not config.gemini_api_key:
                return (
                    False,
                    [],
                    0,
                    "image",
                    "❌ Rasmni o'qish uchun <code>GEMINI_API_KEY</code> (tavsiya etiladi) "
                    "yoki lokal <b>Tesseract OCR</b> o'rnatilgan bo'lishi kerak.\n"
                    f"<i>Texnik tafsilot: {html.escape(ocr_text)}</i>",
                )
            return (
                False,
                [],
                0,
                "image",
                "❌ Rasmdagi matnni o'qib bo'lmadi. Iltimos, aniqroq rasm yoki matnli fayl yuboring.",
            )

        if len(ocr_text.strip()) < 15:
            return (
                False,
                [],
                0,
                "image",
                "❌ Rasmdagi matn tushunarsiz yoki juda kam. Iltimos, aniqroq rasm yuboring.",
            )

        parsed = parse_text_questions(ocr_text)
        if parsed.questions:
            unique, removed = deduplicate_questions(parsed.questions)
            note = ""
            if parsed.missing_answer_count:
                note = f"⚠️ {parsed.missing_answer_count} ta savolda javob topilmadi — tashlab ketildi."
            return True, unique, removed, "image", note

        if parsed.missing_answer_count > 0:
            return (
                False,
                [],
                0,
                "image",
                f"⚠️ Rasmdan {parsed.missing_answer_count} ta savol aniqlandi, "
                "lekin <b>to'g'ri javoblar ko'rsatilmagan</b>!",
            )

        return (
            False,
            [],
            0,
            "image",
            "❌ Rasmdagi matndan savol-javoblar tuzib bo'lmadi.\n"
            "Rasm aniq, sifatli ekanligiga va unda <b>to'g'ri javoblar</b> belgilanganligiga ishonch hosil qiling.",
        )

    # ---------- DOCUMENT FLOW (ALL FORMATS) ----------
    extracted = await asyncio.to_thread(extract_content, filename, data)
    parsed = parse_extracted_content(extracted)
    raw_len = len(str(extracted.get("value") or ""))
    logger.info(
        "File parsed: name=%s size=%d kind=%s raw_len=%d ok=%d missing=%d invalid=%d warn=%s",
        filename,
        len(data),
        extracted.get("kind"),
        raw_len,
        len(parsed.questions),
        parsed.missing_answer_count,
        parsed.invalid_count,
        extracted.get("warning") or "",
    )

    if parsed.questions:
        unique, removed = deduplicate_questions(parsed.questions)
        notes: list[str] = []
        if extracted.get("warning"):
            notes.append(f"ℹ️ {html.escape(extracted['warning'])}")
        if parsed.missing_answer_count:
            notes.append(
                f"⚠️ {parsed.missing_answer_count} ta savolda to'g'ri javob topilmadi — tashlab ketildi."
            )
        return True, unique, removed, "file", "\n".join(notes)

    # If structured parser didn't find questions, try Gemini AI (handles scanned PDFs, messy DOCX, exotic formats)
    if config.gemini_api_key:
        text_val = extracted.get("value") if extracted.get("kind") == "text" else ""
        if isinstance(text_val, str) and len(text_val.strip()) > 30:
            ai_res = await parse_with_gemini(
                config=config,
                filename=filename,
                text_content=text_val,
            )
        else:
            ai_res = await parse_with_gemini(
                config=config,
                filename=filename,
                data=data,
                mime_type=guess_mime(filename, mime_type or "application/octet-stream"),
            )
        if ai_res.ok and ai_res.questions:
            unique, removed = deduplicate_questions(ai_res.questions)
            note = "⚠️ Ba'zi savollarda to'g'ri javob topilmadi." if ai_res.missing_answers else ""
            return True, unique, removed, "file", note
        if ai_res.missing_answers:
            return (
                False,
                [],
                0,
                "file",
                "⚠️ Fayl ichidagi savollarda <b>to'g'ri javoblar ko'rsatilmagan</b>!\n"
                "Talabga ko'ra, savollar bilan birga javoblar ham bo'lishi shart.",
            )
        if ai_res.unreadable:
            return (
                False,
                [],
                0,
                "file",
                f"❌ Faylni o'qib bo'lmadi: {html.escape(ai_res.message)}",
            )

    if parsed.missing_answer_count > 0:
        return (
            False,
            [],
            0,
            "file",
            f"⚠️ Faylda <b>{parsed.missing_answer_count}</b> ta savol topildi, "
            "lekin ularning <b>to'g'ri javoblari ko'rsatilmagan</b>!\n\n"
            "Javobni belgilash usullari:\n"
            "• Variant oldiga <code>+</code> yoki <code>*</code> qo'ying (masalan: <code>+B) Toshkent</code>)\n"
            "• Har savol ostiga <code>Javob: B</code> yozing\n"
            "• Yoki fayl oxiriga <code>Javoblar: 1-B, 2-A, ...</code> ro'yxatini kiriting.",
        )

    warn = f"\n<i>{html.escape(extracted['warning'])}</i>" if extracted.get("warning") else ""
    return (
        False,
        [],
        0,
        "file",
        "❌ Fayldan test savollari topilmadi. Iltimos, faylda savollar, variantlar va "
        f"<b>to'g'ri javoblar</b> aniq yozilganligiga ishonch hosil qiling.{warn}",
    )


async def _handle_parsed_result(
    message: Message,
    state: FSMContext,
    db: Database,
    config: Config,
    filename: str,
    ok: bool,
    unique_questions: list[dict[str, Any]],
    removed_dups: int,
    source_type: str,
    note: str,
    append_quiz_id: int | None = None,
) -> None:
    if not ok:
        await message.answer(note, parse_mode="HTML")
        return

    # Enforce hard max 800 questions per file
    if len(unique_questions) > config.max_questions_per_file:
        await message.answer(
            f"❌ Faylda <b>{len(unique_questions)}</b> ta noyob savol topildi.\n"
            f"Cheklovga ko'ra, bitta faylda eng ko'pi bilan <b>{config.max_questions_per_file} ta</b> "
            "savol bo'lishi kerak! Iltimos, faylni qisqartirib qayta yuboring.",
            parse_mode="HTML",
        )
        return

    # Appending directly into an existing quiz during manual creation/edit
    if append_quiz_id is not None:
        existing = await db.get_questions(append_quiz_id)
        if len(existing) >= config.max_questions_per_file:
            await message.answer(
                f"⚠️ Testda allaqachon maksimal <b>{config.max_questions_per_file}</b> ta savol bor.",
                parse_mode="HTML",
            )
            return
        unique_all, cross_removed = deduplicate_questions(existing + unique_questions)
        to_add = unique_all[len(existing) :]
        allowed = config.max_questions_per_file - len(existing)
        if len(to_add) > allowed:
            await message.answer(
                f"⚠️ Faqat yana <b>{allowed}</b> ta savol qo'shish mumkin (jami limit: {config.max_questions_per_file}).",
                parse_mode="HTML",
            )
            to_add = to_add[:allowed]
        if to_add:
            await db.add_questions_bulk(append_quiz_id, to_add)

        total_removed = removed_dups + cross_removed
        dup_txt = f"\n♻️ Takroriy savollar olib tashlandi: <b>{total_removed}</b> ta" if total_removed else ""
        note_txt = f"\n{note}" if note else ""
        await message.answer(
            f"✅ Testga <b>{len(to_add)}</b> ta yangi savol qo'shildi!{dup_txt}{note_txt}\n"
            f"Jami savollar: <b>{len(existing) + len(to_add)}</b> ta.",
            parse_mode="HTML",
        )
        return

    # Fresh import wizard
    await state.update_data(
        import_questions=unique_questions,
        import_filename=filename,
        import_source_type=source_type,
        import_removed_dups=removed_dups,
        import_suggested_title=_clean_title_from_filename(filename),
    )
    await state.set_state(FileImportStates.choosing_count)

    total = len(unique_questions)
    lines = [
        f"✅ <b>{html.escape(filename)}</b> muvaffaqiyatli o'qildi!",
        f"📊 Noyob savollar: <b>{total}</b> ta",
    ]
    if removed_dups > 0:
        lines.append(f"♻️ Bir xil savol va javobli takrorlardan olib tashlandi: <b>{removed_dups}</b> ta")
    if note:
        lines.append(note)
    lines.append("")
    lines.append(
        "📦 Barcha savollarni nechta savoldan <b>alohida qismlarga (takrorlanmas bloklarga)</b> bo'laylik?\n"
        "<i>Masalan, 400 ta savolni 25 tadan bo'lsangiz — 16 ta alohida qism chiqadi. "
        "1-qismdagi savollar boshqa qismlarga aralashmaydi!</i>"
    )
    await message.answer(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=question_count_kb(total, prefix="imp_cnt"),
    )


@router.message(F.text == "📂 Fayl/Rasm orqali test")
async def prompt_file_upload(message: Message, state: FSMContext, config: Config) -> None:
    if message.chat.type != "private":
        await message.answer("📂 Fayl yoki rasmni botga shaxsiy xabarda yuboring.")
        return
    await state.clear()
    await state.set_state(FileImportStates.waiting_file)
    await message.answer(
        "📂 Savol va javoblar yozilgan <b>istalgan formatdagi fayl</b> yoki <b>rasmni</b> yuboring!\n\n"
        "• Fayllar: <code>.txt, .docx, .doc, .pdf, .xlsx, .xls, .csv, .json, .pptx, .odt, .rtf, .html</code> va b.\n"
        "• Rasmlar: Telegram rasmlari, <code>.jpg, .jpeg, .png, .webp, .heic, .bmp, .tiff, .gif</code> va b.\n\n"
        f"📌 Cheklovlar: maksimal hajm <b>{config.max_file_size_mb} MB</b>, "
        f"maksimal savollar soni <b>{config.max_questions_per_file} ta</b>.\n"
        "⚠️ Fayl/rasmda savollar bilan birga <b>to'g'ri javoblar</b> bo'lishi shart.",
        parse_mode="HTML",
        reply_markup=cancel_only_kb(),
    )


@router.message(F.document)
async def handle_document_upload(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    config: Config,
) -> None:
    if message.chat.type != "private":
        return

    doc = message.document
    if doc is None:
        return

    filename = doc.file_name or "fayl"
    file_size = doc.file_size or 0

    if file_size > config.max_file_size_bytes:
        mb = file_size / (1024 * 1024)
        await message.answer(
            f"❌ Fayl hajmi <b>{mb:.1f} MB</b> — bu ruxsat etilgan maksimal "
            f"<b>{config.max_file_size_mb} MB</b> chegarasidan katta!\n"
            "Iltimos, kichikroq fayl yuboring.",
            parse_mode="HTML",
        )
        return

    current_state = await state.get_state()
    data = await state.get_data()
    append_quiz_id = (
        data.get("quiz_id") if current_state == CreateQuizStates.adding_questions.state else None
    )

    status_msg = await message.answer("⏳ Fayl o'qilmoqda va savollar tekshirilmoqda...")
    buf = io.BytesIO()
    try:
        tg_file = await bot.get_file(doc.file_id)
        await bot.download_file(tg_file.file_path, destination=buf)  # type: ignore[arg-type]
        raw_bytes = buf.getvalue()
    except Exception as exc:
        logger.exception("Document download failed")
        await status_msg.edit_text(f"❌ Faylni yuklab bo'lmadi: {exc}")
        return

    ok, unique_qs, removed, src_type, note = await _parse_uploaded_bytes(
        config=config,
        filename=filename,
        data=raw_bytes,
        mime_type=doc.mime_type,
    )
    await status_msg.delete()
    await _handle_parsed_result(
        message, state, db, config, filename, ok, unique_qs, removed, src_type, note, append_quiz_id
    )


@router.message(F.photo, ~StateFilter(CreateQuizStates.adding_questions))
async def handle_photo_upload(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    config: Config,
) -> None:
    if message.chat.type != "private":
        return

    photo = message.photo[-1]
    file_size = photo.file_size or 0
    if file_size > config.max_file_size_bytes:
        await message.answer(
            f"❌ Rasm hajmi maksimal <b>{config.max_file_size_mb} MB</b> dan oshib ketdi!",
            parse_mode="HTML",
        )
        return

    status_msg = await message.answer("⏳ Rasm tahlil qilinmoqda...")
    buf = io.BytesIO()
    try:
        tg_file = await bot.get_file(photo.file_id)
        await bot.download_file(tg_file.file_path, destination=buf)  # type: ignore[arg-type]
        raw_bytes = buf.getvalue()
    except Exception as exc:
        logger.exception("Photo download failed")
        await status_msg.edit_text(f"❌ Rasmni yuklab bo'lmadi: {exc}")
        return

    ok, unique_qs, removed, src_type, note = await _parse_uploaded_bytes(
        config=config,
        filename="rasm.jpg",
        data=raw_bytes,
        mime_type="image/jpeg",
    )
    await status_msg.delete()
    await _handle_parsed_result(
        message, state, db, config, "Rasm testi", ok, unique_qs, removed, src_type, note, None
    )


# -------------------- File import wizard callbacks --------------------

@router.callback_query(FileImportStates.choosing_count, F.data.startswith("imp_cnt:"))
async def import_pick_count(callback: CallbackQuery, state: FSMContext) -> None:
    val = callback.data.split(":", 1)[1]  # type: ignore[union-attr]
    data = await state.get_data()
    questions: list[dict[str, Any]] = data.get("import_questions") or []
    total = len(questions)

    if val == "cancel":
        await state.clear()
        await callback.message.edit_text("❌ Bekor qilindi.")  # type: ignore[union-attr]
        await callback.message.answer("Bosh menyu:", reply_markup=main_menu_kb())  # type: ignore[union-attr]
        await callback.answer()
        return

    if val == "custom":
        await state.set_state(FileImportStates.waiting_custom_count)
        await callback.message.edit_text(  # type: ignore[union-attr]
            f"✏️ Testda nechta savol bo'lsin? (1 dan {total} gacha son yozing):"
        )
        await callback.answer()
        return

    count = int(val)
    if count <= 0 or count >= total:
        chunk_size = 0
        summary_txt = f"✅ Barchasi bitta testda: <b>{total}</b> ta savol."
    else:
        chunk_size = count
        parts_count = math.ceil(total / chunk_size)
        summary_txt = (
            f"✅ <b>{total}</b> ta savol <b>{chunk_size} tadan</b> "
            f"<b>{parts_count} ta alohida qismga</b> bo'lindi!\n"
            "<i>Har bir qismdagi savollar takrorlanmaydi va o'sha qism ichida aralash keladi.</i>"
        )
    await state.update_data(import_chunk_size=chunk_size, import_question_limit=0)
    await state.set_state(FileImportStates.waiting_title)
    suggested = html.escape(data.get("import_suggested_title") or "Yangi test")
    await callback.message.edit_text(  # type: ignore[union-attr]
        f"{summary_txt}\n\n"
        f"Endi test <b>sarlavhasini</b> yozing (yoki fayl nomidan foydalanish uchun /skip bosing: <i>{suggested}</i>):",
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(FileImportStates.waiting_custom_count, F.text)
async def import_custom_count(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    total = len(data.get("import_questions") or [])
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("❗️ Iltimos, butun son kiriting.")
        return
    num = int(raw)
    if num < 1 or num > total:
        await message.answer(f"❗️ 1 dan {total} gacha bo'lgan son kiriting.")
        return
    if num >= total:
        chunk_size = 0
        summary_txt = f"✅ Barchasi bitta testda: <b>{total}</b> ta savol."
    else:
        chunk_size = num
        parts_count = math.ceil(total / chunk_size)
        summary_txt = f"✅ <b>{total}</b> ta savol <b>{chunk_size} tadan</b> <b>{parts_count} ta alohida qismga</b> bo'lindi!"
    await state.update_data(import_chunk_size=chunk_size, import_question_limit=0)
    await state.set_state(FileImportStates.waiting_title)
    suggested = html.escape(data.get("import_suggested_title") or "Yangi test")
    await message.answer(
        f"{summary_txt}\n\n"
        f"Endi test <b>sarlavhasini</b> yozing (yoki /skip bosing: <i>{suggested}</i>):",
        parse_mode="HTML",
        reply_markup=skip_or_cancel_kb(),
    )


@router.message(FileImportStates.waiting_title, F.text)
async def import_got_title(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    raw = (message.text or "").strip()
    if raw.lower() == "/skip":
        title = data.get("import_suggested_title") or "Yangi test"
    else:
        if len(raw) < 2 or len(raw) > 120:
            await message.answer("❗️ Sarlavha 2 dan 120 belgigacha bo'lsin.")
            return
        title = raw
    await state.update_data(import_title=title)
    await state.set_state(FileImportStates.waiting_description)
    await message.answer(
        "Yaxshi. Endi test <b>tavsifini</b> yuboring (ixtiyoriy — /skip):",
        parse_mode="HTML",
        reply_markup=skip_or_cancel_kb(),
    )


@router.message(FileImportStates.waiting_description, F.text)
async def import_got_description(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    description = "" if raw.lower() == "/skip" else raw[:500]
    await state.update_data(import_description=description)
    await state.set_state(FileImportStates.choosing_time_limit)
    await message.answer(
        "⏱ Har bir savol uchun <b>vaqt chegarasini</b> tanlang:",
        parse_mode="HTML",
        reply_markup=time_limit_kb(prefix="imp_time", current=30),
    )


@router.callback_query(FileImportStates.choosing_time_limit, F.data.startswith("imp_time:"))
async def import_pick_time(callback: CallbackQuery, state: FSMContext, db: Database, bot: Bot) -> None:
    sec = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    data = await state.get_data()
    questions: list[dict[str, Any]] = data.get("import_questions") or []
    if not questions:
        await state.clear()
        await callback.answer("Sessiya tugagan", show_alert=True)
        return

    quiz = await db.create_quiz(
        creator_id=callback.from_user.id,
        title=data.get("import_title") or data.get("import_suggested_title") or "Yangi test",
        description=data.get("import_description") or "",
        time_limit=sec,
        question_limit=0,
        chunk_size=int(data.get("import_chunk_size") or 0),
        shuffle_questions=True,
        shuffle_options=True,
        is_anonymous=False,
        mode="poll",
        source_type=data.get("import_source_type") or "file",
    )
    await db.add_questions_bulk(quiz["id"], questions)
    quiz = await db.get_quiz_by_id(quiz["id"])
    await state.clear()

    me = await bot.get_me()
    chunk = int(quiz.get("chunk_size") or 0)  # type: ignore[union-attr]
    await callback.message.edit_text(  # type: ignore[union-attr]
        f"🎉 <b>Test muvaffaqiyatli yaratildi!</b>\n"
        f"⏱ Vaqt chegarasi: <b>{format_time_limit_label(sec)}</b>\n\n"
        + format_quiz_card(quiz, me.username or ""),  # type: ignore[arg-type]
        parse_mode="HTML",
        reply_markup=quiz_actions_kb(
            quiz["id"],  # type: ignore[index]
            quiz["share_code"],  # type: ignore[index]
            me.username or "",
            quiz["question_count"],  # type: ignore[index]
            include_edit=True,
            chunk_size=chunk,
        ),
    )
    await callback.message.answer("Bosh menyuga qaytdingiz.", reply_markup=main_menu_kb())  # type: ignore[union-attr]
    await callback.answer("Tayyor! ✅")
