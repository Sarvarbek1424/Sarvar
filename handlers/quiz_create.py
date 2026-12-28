from __future__ import annotations

import html
import re

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import Config
from database import Database
from handlers.common import format_quiz_card
from keyboards import (
    cancel_only_kb,
    main_menu_kb,
    question_count_kb,
    question_creation_kb,
    quiz_actions_kb,
    skip_or_cancel_kb,
    time_limit_kb,
)
from states import CreateQuizStates
from utils.text_utils import deduplicate_questions, format_time_limit_label

router = Router(name="quiz_create")


async def _start_new_quiz(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(CreateQuizStates.waiting_title)
    await message.answer(
        "Keling, yangi test tuzamiz. Dastlab, menga testingiz <b>sarlavhasini</b> "
        '(masalan, <i>«Qobiliyatni aniqlash testi»</i> yoki <i>«Geografiya»</i>) yuboring.',
        parse_mode="HTML",
        reply_markup=cancel_only_kb(),
    )


@router.message(Command("newquiz"))
@router.message(F.text == "📝 Yangi test yaratish")
async def cmd_new_quiz(message: Message, state: FSMContext) -> None:
    if message.chat.type != "private":
        await message.answer("📝 Test yaratish uchun botga shaxsiy xabarda yozing.")
        return
    await _start_new_quiz(message, state)


@router.message(CreateQuizStates.waiting_title, F.text)
async def process_title(message: Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if len(title) < 2 or len(title) > 120:
        await message.answer("❗️ Sarlavha 2 dan 120 belgigacha bo'lsin. Qaytadan kiriting:")
        return

    await state.update_data(title=title, description="", quiz_id=None, pre_text="", pre_media_type="", pre_media_id="")
    await state.set_state(CreateQuizStates.waiting_description)
    await message.answer(
        "Yaxshi. Endi menga testingiz <b>tavsifini</b> yuboring. "
        "Bu ixtiyoriy, bu bosqichni tashlab ketishingiz mumkin: /skip.",
        parse_mode="HTML",
        reply_markup=skip_or_cancel_kb(),
    )


@router.message(CreateQuizStates.waiting_description, F.text)
async def process_description(message: Message, state: FSMContext, db: Database) -> None:
    text = (message.text or "").strip()
    description = "" if text.lower() == "/skip" else text[:500]
    data = await state.get_data()

    quiz = await db.create_quiz(
        creator_id=message.from_user.id,  # type: ignore[union-attr]
        title=data["title"],
        description=description,
        source_type="manual",
    )
    await state.update_data(quiz_id=quiz["id"], description=description, pre_text="", pre_media_type="", pre_media_id="")
    await state.set_state(CreateQuizStates.adding_questions)

    await message.answer(
        "Yaxshi. Endi menga birinchi savolingiz bilan <b>so'rovnoma</b> yuboring "
        "(pastdagi <b>«Savol tuzish»</b> tugmasini bosing). Bunga muqobil ravishda, "
        "bu savoldan oldin ko'rsatiladigan <b>matn</b> yoki <b>mediafayl</b> bilan xabar yuborishingiz mumkin.\n\n"
        "Shuningdek, <b>«✍️ Qo'lda yozish»</b> orqali matn ko'rinishida kiritishingiz yoki "
        "savollar faylini tashlashingiz mumkin.\n\n"
        "<i>Diqqat: guruhlarda g'oliblarni hisoblash uchun so'rovnomada "
        "«Kimlar ovoz berganini ko'rsatish» yoqilgan (anonim bo'lmagan) bo'lishi kerak.</i>",
        parse_mode="HTML",
        reply_markup=question_creation_kb(),
    )


# -------------------- Native Telegram Poll ("Savol tuzish") --------------------

@router.message(CreateQuizStates.adding_questions, F.poll)
async def handle_native_poll(message: Message, state: FSMContext, db: Database, config: Config) -> None:
    poll = message.poll
    if poll is None:
        return

    if poll.type != "quiz" or poll.correct_option_id is None:
        await message.answer(
            "⚠️ Faqat <b>viktorina (quiz)</b> turidagi va to'g'ri javobi belgilangan "
            "so'rovnoma qabul qilinadi! Pastdagi <b>«Savol tuzish»</b> tugmasidan foydalaning.",
            parse_mode="HTML",
        )
        return

    if poll.is_anonymous:
        await message.answer(
            "⚠️ Diqqat: siz <b>anonim</b> so'rovnoma yubordingiz.\n"
            "Natijalar va g'oliblar ro'yxatini aniqlash uchun "
            "<b>«Kimlar ovoz berganini ko'rsatish»</b> sozlamasini yoqing va qayta yuboring."
        )
        return

    data = await state.get_data()
    quiz_id = data.get("quiz_id")
    if not quiz_id:
        await message.answer("❌ Test sessiyasi topilmadi. /newquiz dan boshlang.")
        await state.clear()
        return

    current_count = await db.count_questions(quiz_id)
    if current_count >= config.max_questions_per_file:
        await message.answer(
            f"⚠️ Maksimal savollar soni <b>{config.max_questions_per_file}</b> taga yetdi! "
            "«✅ Yakunlash» tugmasini bosing.",
            parse_mode="HTML",
        )
        return

    options = [opt.text.strip() for opt in poll.options if opt.text.strip()]
    if len(options) < 2:
        await message.answer("❗️ Kamida 2 ta javob varianti bo'lishi kerak.")
        return

    # Deduplication check against already added questions
    existing = await db.get_questions(quiz_id)
    candidate = {
        "text": poll.question.strip(),
        "options": options,
        "correct_indices": [int(poll.correct_option_id)],
        "explanation": (poll.explanation or "").strip(),
    }
    _, removed = deduplicate_questions(existing + [candidate])
    if removed > 0:
        await message.answer("♻️ Bu savol (va to'g'ri javobi) allaqachon testda bor — takror qo'shilmadi.")
        return

    await db.add_question(
        quiz_id=quiz_id,
        text=candidate["text"],
        options=candidate["options"],
        correct_indices=candidate["correct_indices"],
        explanation=candidate["explanation"],
        pre_text=data.get("pre_text", ""),
        pre_media_type=data.get("pre_media_type", ""),
        pre_media_id=data.get("pre_media_id", ""),
    )
    await state.update_data(pre_text="", pre_media_type="", pre_media_id="")

    new_count = current_count + 1
    await message.answer(
        f"✅ <b>{new_count}-savol</b> qo'shildi!\n"
        "Yana savol yuboring yoki tugatish uchun <b>«✅ Yakunlash»</b> (/done) tugmasini bosing.",
        parse_mode="HTML",
        reply_markup=question_creation_kb(),
    )


# -------------------- Manual step-by-step text entry --------------------

@router.message(CreateQuizStates.adding_questions, F.text == "✍️ Qo'lda yozish")
async def start_manual_entry(message: Message, state: FSMContext) -> None:
    await state.set_state(CreateQuizStates.manual_question_text)
    await message.answer(
        "✍️ <b>Savol matnini</b> yozib yuboring:",
        parse_mode="HTML",
        reply_markup=cancel_only_kb(),
    )


@router.message(CreateQuizStates.manual_question_text, F.text)
async def manual_got_question(message: Message, state: FSMContext) -> None:
    q_text = (message.text or "").strip()
    if len(q_text) < 2:
        await message.answer("❗️ Savol matni juda qisqa. Qaytadan kiriting:")
        return
    await state.update_data(draft_q=q_text)
    await state.set_state(CreateQuizStates.manual_options)
    await message.answer(
        "Endi <b>javob variantlarini</b> har birini alohida qatorda yuboring (kamida 2 ta).\n\n"
        "Masalan:\n<pre>Samarqand\nToshkent\nBuxoro\nXiva</pre>\n"
        "<i>Yoki to'g'ri javob oldiga + qo'ysangiz ham bo'ladi (masalan: +Toshkent).</i>",
        parse_mode="HTML",
    )


@router.message(CreateQuizStates.manual_options, F.text)
async def manual_got_options(message: Message, state: FSMContext) -> None:
    raw_lines = [l.strip() for l in (message.text or "").splitlines() if l.strip()]
    if len(raw_lines) < 2:
        await message.answer("❗️ Kamida 2 ta variantni alohida qatorlarda yuboring:")
        return

    options: list[str] = []
    inline_correct: list[int] = []
    for line in raw_lines[:12]:
        cleaned = re.sub(r"^[A-La-l]\s*[\)\.\-:]\s*", "", line).strip()
        if cleaned.startswith(("+", "*")):
            inline_correct.append(len(options))
            cleaned = cleaned.lstrip("+* ").strip()
        if cleaned:
            options.append(cleaned)

    if len(options) < 2:
        await message.answer("❗️ Kamida 2 ta bo'sh bo'lmagan variant kiriting:")
        return

    await state.update_data(draft_opts=options)
    if inline_correct:
        await state.update_data(draft_correct=inline_correct)
        await state.set_state(CreateQuizStates.manual_explanation)
        await message.answer(
            "Ixtiyoriy: <b>izoh (tushuntirish)</b> yozing — xato javob berganda ko'rsatiladi.\n"
            "O'tkazib yuborish uchun /skip bosing.",
            parse_mode="HTML",
            reply_markup=skip_or_cancel_kb(),
        )
        return

    letters = "ABCDEFGHIJKL"
    preview = "\n".join(f"<b>{letters[i]})</b> {html.escape(opt)}" for i, opt in enumerate(options))
    await state.set_state(CreateQuizStates.manual_correct)
    await message.answer(
        f"To'g'ri javob qaysi? Harfini (masalan <code>B</code>) yoki raqamini (<code>2</code>) yozing:\n\n{preview}",
        parse_mode="HTML",
    )


@router.message(CreateQuizStates.manual_correct, F.text)
async def manual_got_correct(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    options: list[str] = data.get("draft_opts", [])
    tokens = [t.strip(" .);:").upper() for t in re.split(r"[,;/\s]+", message.text or "") if t.strip()]
    letters = "ABCDEFGHIJKL"
    indices: list[int] = []
    for tok in tokens:
        if tok.isdigit():
            idx = int(tok) - 1
            if 0 <= idx < len(options):
                indices.append(idx)
        elif tok in letters:
            idx = letters.index(tok)
            if 0 <= idx < len(options):
                indices.append(idx)
    if not indices:
        await message.answer("❗️ Noto'g'ri javob belgisi. Masalan: <code>A</code>, <code>B</code> yoki <code>2</code>.", parse_mode="HTML")
        return

    await state.update_data(draft_correct=sorted(set(indices)))
    await state.set_state(CreateQuizStates.manual_explanation)
    await message.answer(
        "Ixtiyoriy: <b>izoh (tushuntirish)</b> yozing — xato javob berganda ko'rsatiladi.\n"
        "O'tkazib yuborish uchun /skip bosing.",
        parse_mode="HTML",
        reply_markup=skip_or_cancel_kb(),
    )


@router.message(CreateQuizStates.manual_explanation, F.text)
async def manual_got_explanation(message: Message, state: FSMContext, db: Database, config: Config) -> None:
    text = (message.text or "").strip()
    explanation = "" if text.lower() == "/skip" else text[:400]
    data = await state.get_data()
    quiz_id = data.get("quiz_id")
    if not quiz_id:
        await state.clear()
        await message.answer("❌ Test topilmadi. /newquiz dan boshlang.", reply_markup=main_menu_kb())
        return

    existing = await db.get_questions(quiz_id)
    if len(existing) >= config.max_questions_per_file:
        await state.set_state(CreateQuizStates.adding_questions)
        await message.answer(f"⚠️ Maksimal limit ({config.max_questions_per_file} ta) ga yetdi.", reply_markup=question_creation_kb())
        return

    candidate = {
        "text": data["draft_q"],
        "options": data["draft_opts"],
        "correct_indices": data["draft_correct"],
        "explanation": explanation,
    }
    _, removed = deduplicate_questions(existing + [candidate])
    if removed > 0:
        await state.set_state(CreateQuizStates.adding_questions)
        await message.answer("♻️ Bu savol (javobi bilan bir xil) allaqachon mavjud — qo'shilmadi.", reply_markup=question_creation_kb())
        return

    await db.add_question(
        quiz_id=quiz_id,
        text=candidate["text"],
        options=candidate["options"],
        correct_indices=candidate["correct_indices"],
        explanation=candidate["explanation"],
        pre_text=data.get("pre_text", ""),
        pre_media_type=data.get("pre_media_type", ""),
        pre_media_id=data.get("pre_media_id", ""),
    )
    await state.update_data(pre_text="", pre_media_type="", pre_media_id="", draft_q="", draft_opts=[], draft_correct=[])
    await state.set_state(CreateQuizStates.adding_questions)

    count = len(existing) + 1
    await message.answer(
        f"✅ <b>{count}-savol</b> saqlandi!\n"
        "Yana savol qo'shishingiz yoki <b>«✅ Yakunlash»</b> tugmasini bosishingiz mumkin.",
        parse_mode="HTML",
        reply_markup=question_creation_kb(),
    )


# -------------------- Bulk text/file hint inside creation --------------------

@router.message(CreateQuizStates.adding_questions, F.text == "📄 Matn/Fayldan qo'shish")
async def prompt_bulk_in_create(message: Message) -> None:
    await message.answer(
        "Shu yerga savollar yozilgan <b>fayl</b>, <b>rasm</b> yoki <b>ko'p savolli matnni</b> "
        "to'g'ridan-to'g'ri yuborishingiz mumkin — men ularni avtomatik shu testga qo'shib qo'yaman!\n\n"
        "<i>Eslatma: to'g'ri javoblar ko'rsatilgan bo'lishi shart.</i>",
        parse_mode="HTML",
    )


# -------------------- Finish creation --------------------

@router.message(CreateQuizStates.adding_questions, Command("done"))
@router.message(CreateQuizStates.adding_questions, F.text == "✅ Yakunlash")
async def finish_adding_questions(message: Message, state: FSMContext, db: Database) -> None:
    data = await state.get_data()
    quiz_id = data.get("quiz_id")
    if not quiz_id:
        await state.clear()
        await message.answer("❌ Test topilmadi.", reply_markup=main_menu_kb())
        return

    total = await db.count_questions(quiz_id)
    if total == 0:
        await message.answer("⚠️ Hali birorta ham savol qo'shilmadi! Kamida 1 ta savol qo'shing yoki /cancel bosing.")
        return

    await state.set_state(CreateQuizStates.choosing_question_count)
    await message.answer(
        f"🎉 Jami <b>{total}</b> ta savol qo'shildi!\n\n"
        "Savollarni nechta savoldan <b>alohida qismlarga (takrorlanmas bloklarga)</b> bo'laylik?",
        parse_mode="HTML",
        reply_markup=question_count_kb(total, prefix="cr_cnt"),
    )


@router.callback_query(CreateQuizStates.choosing_question_count, F.data.startswith("cr_cnt:"))
async def create_pick_count(callback: CallbackQuery, state: FSMContext, db: Database) -> None:
    val = callback.data.split(":", 1)[1]  # type: ignore[union-attr]
    data = await state.get_data()
    quiz_id = data.get("quiz_id")
    if not quiz_id:
        await callback.answer("Sessiya tugagan", show_alert=True)
        return

    if val == "cancel":
        await state.clear()
        await callback.message.edit_text("❌ Bekor qilindi.")  # type: ignore[union-attr]
        await callback.answer()
        return

    if val == "custom":
        await state.set_state(CreateQuizStates.waiting_custom_count)
        total = await db.count_questions(quiz_id)
        await callback.message.edit_text(  # type: ignore[union-attr]
            f"✏️ Nechta savol chiqishini kiriting (1 dan {total} gacha):"
        )
        await callback.answer()
        return

    count = int(val)
    total = await db.count_questions(quiz_id)
    chunk_size = 0 if (count <= 0 or count >= total) else count
    await db.update_quiz_field(quiz_id, "chunk_size", chunk_size)
    await db.update_quiz_field(quiz_id, "question_limit", 0)
    await state.set_state(CreateQuizStates.choosing_time_limit)
    await callback.message.edit_text(  # type: ignore[union-attr]
        "⏱ Har bir savol uchun <b>vaqt chegarasini</b> tanlang:",
        parse_mode="HTML",
        reply_markup=time_limit_kb(prefix="cr_time", current=30),
    )
    await callback.answer()


@router.message(CreateQuizStates.waiting_custom_count, F.text)
async def create_custom_count(message: Message, state: FSMContext, db: Database) -> None:
    data = await state.get_data()
    quiz_id = data.get("quiz_id")
    if not quiz_id or not (message.text or "").strip().isdigit():
        await message.answer("❗️ Iltimos, butun son kiriting.")
        return

    total = await db.count_questions(quiz_id)
    num = int(message.text.strip())
    if num < 1 or num > total:
        await message.answer(f"❗️ 1 dan {total} gacha son kiriting.")
        return

    chunk_size = 0 if num >= total else num
    await db.update_quiz_field(quiz_id, "chunk_size", chunk_size)
    await db.update_quiz_field(quiz_id, "question_limit", 0)
    await state.set_state(CreateQuizStates.choosing_time_limit)
    await message.answer(
        "⏱ Har bir savol uchun <b>vaqt chegarasini</b> tanlang:",
        parse_mode="HTML",
        reply_markup=time_limit_kb(prefix="cr_time", current=30),
    )


@router.callback_query(CreateQuizStates.choosing_time_limit, F.data.startswith("cr_time:"))
async def create_pick_time(callback: CallbackQuery, state: FSMContext, db: Database, bot: Bot) -> None:
    sec = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    data = await state.get_data()
    quiz_id = data.get("quiz_id")
    await state.clear()
    if not quiz_id:
        await callback.answer("Sessiya tugagan", show_alert=True)
        return

    await db.update_quiz_field(quiz_id, "time_limit", sec)
    quiz = await db.get_quiz_by_id(quiz_id)
    me = await bot.get_me()
    await callback.message.edit_text(  # type: ignore[union-attr]
        f"✅ Test tayyor! Vaqt chegarasi: <b>{format_time_limit_label(sec)}</b>\n\n"
        + format_quiz_card(quiz, me.username or ""),  # type: ignore[arg-type]
        parse_mode="HTML",
        reply_markup=quiz_actions_kb(
            quiz["id"],  # type: ignore[index]
            quiz["share_code"],  # type: ignore[index]
            me.username or "",
            quiz["question_count"],  # type: ignore[index]
            include_edit=True,
            chunk_size=int(quiz.get("chunk_size") or 0),  # type: ignore[union-attr]
        ),
    )
    await callback.message.answer(  # type: ignore[union-attr]
        "Bosh menyuga qaytdingiz.",
        reply_markup=main_menu_kb(),
    )
    await callback.answer()


# -------------------- Pre-question media / text --------------------

@router.message(
    CreateQuizStates.adding_questions,
    F.photo | F.video | F.audio | F.voice | F.animation,
)
async def capture_pre_media(message: Message, state: FSMContext) -> None:
    media_type = ""
    media_id = ""
    caption = (message.caption or "").strip()

    if message.photo:
        media_type = "photo"
        media_id = message.photo[-1].file_id
    elif message.video:
        media_type = "video"
        media_id = message.video.file_id
    elif message.audio:
        media_type = "audio"
        media_id = message.audio.file_id
    elif message.voice:
        media_type = "voice"
        media_id = message.voice.file_id
    elif message.animation:
        media_type = "animation"
        media_id = message.animation.file_id

    await state.update_data(pre_media_type=media_type, pre_media_id=media_id, pre_text=caption)
    await message.answer(
        "📎 Media biriktirildi — u keyingi yuboriladigan savoldan oldin ko'rsatiladi.\n"
        "Endi <b>«Savol tuzish»</b> tugmasi bilan savolni yuboring!",
        parse_mode="HTML",
    )


@router.message(
    CreateQuizStates.adding_questions,
    F.text,
    ~F.text.in_(
        {
            "📋 Mening testlarim",
            "📝 Yangi test yaratish",
            "📂 Fayl/Rasm orqali test",
            "ℹ️ Yordam",
        }
    ),
)
async def capture_pre_text_or_bulk(message: Message, state: FSMContext, db: Database, config: Config) -> None:
    text = (message.text or "").strip()
    if not text or text.startswith("/"):
        return

    # If the user pasted multiple questions with options, parse and add them right away!
    from utils.question_parser import parse_text_questions

    parsed = parse_text_questions(text)
    if parsed.questions:
        data = await state.get_data()
        quiz_id = data.get("quiz_id")
        if not quiz_id:
            return
        existing = await db.get_questions(quiz_id)
        remaining = config.max_questions_per_file - len(existing)
        if remaining <= 0:
            await message.answer(f"⚠️ Maksimal limit ({config.max_questions_per_file} ta) ga yetdi.")
            return
        unique_all, removed = deduplicate_questions(existing + parsed.questions)
        to_add = unique_all[len(existing) :][:remaining]
        if to_add:
            await db.add_questions_bulk(quiz_id, to_add)
        new_total = len(existing) + len(to_add)
        note = f" (♻️ {removed} ta takroriy olib tashlandi)" if removed else ""
        miss_note = f"\n⚠️ {parsed.missing_answer_count} ta savolda javob topilmadi — tashlab ketildi." if parsed.missing_answer_count else ""
        await message.answer(
            f"✅ Matndan <b>{len(to_add)}</b> ta savol qo'shildi!{note}{miss_note}\n"
            f"Jami: <b>{new_total}</b> ta savol.",
            parse_mode="HTML",
        )
        return

    # Otherwise store as pre-question context text (like @QuizBot!)
    await state.update_data(pre_text=text[:1000])
    await message.answer(
        "💬 Matn saqlandi — u keyingi savoldan oldin ko'rsatiladi.\n"
        "Endi <b>«Savol tuzish»</b> tugmasi bilan savolni yuboring!",
        parse_mode="HTML",
    )
