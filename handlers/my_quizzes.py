from __future__ import annotations

import html
import math

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from handlers.common import format_quiz_card
from keyboards import (
    confirm_delete_kb,
    my_quizzes_list_kb,
    part_actions_kb,
    question_count_kb,
    question_creation_kb,
    quiz_actions_kb,
    quiz_parts_kb,
    quiz_settings_kb,
    time_limit_kb,
)
from states import CreateQuizStates, EditQuizStates
from utils.text_utils import format_leaderboard, format_time_limit_label

router = Router(name="my_quizzes")


@router.message(Command("quizzes"))
@router.message(F.text == "📋 Mening testlarim")
async def cmd_my_quizzes(message: Message, db: Database, state: FSMContext) -> None:
    await state.clear()
    if not message.from_user:
        return
    quizzes = await db.list_user_quizzes(message.from_user.id)
    if not quizzes:
        await message.answer(
            "📭 Sizda hali birorta ham test yo'q.\n"
            "<b>«📝 Yangi test yaratish»</b> tugmasini bosing yoki fayl/rasm yuboring!",
            parse_mode="HTML",
        )
        return

    await message.answer(
        f"📋 <b>Mening testlarim</b> ({len(quizzes)} ta):",
        parse_mode="HTML",
        reply_markup=my_quizzes_list_kb(quizzes),
    )


@router.callback_query(F.data == "myq:list")
async def cb_my_quizzes_list(callback: CallbackQuery, db: Database) -> None:
    quizzes = await db.list_user_quizzes(callback.from_user.id)
    if not quizzes:
        await callback.message.edit_text("📭 Sizda hali test yo'q.")  # type: ignore[union-attr]
        await callback.answer()
        return
    await callback.message.edit_text(  # type: ignore[union-attr]
        f"📋 <b>Mening testlarim</b> ({len(quizzes)} ta):",
        parse_mode="HTML",
        reply_markup=my_quizzes_list_kb(quizzes),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("view:"))
async def cb_view_quiz(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    quiz_id = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz:
        await callback.answer("Test topilmadi", show_alert=True)
        return
    me = await bot.get_me()
    stats = await db.get_quiz_stats(quiz_id)
    is_owner = callback.from_user.id == quiz["creator_id"]
    await callback.message.edit_text(  # type: ignore[union-attr]
        format_quiz_card(quiz, me.username or "", stats),
        parse_mode="HTML",
        reply_markup=quiz_actions_kb(
            quiz["id"],
            quiz["share_code"],
            me.username or "",
            quiz["question_count"],
            include_edit=is_owner,
            chunk_size=int(quiz.get("chunk_size") or 0),
        ),
    )
    await callback.answer()


@router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(F.data.startswith("parts:"))
async def cb_list_parts(callback: CallbackQuery, db: Database) -> None:
    _, qid_s, page_s = callback.data.split(":", 2)  # type: ignore[union-attr]
    quiz_id, page = int(qid_s), int(page_s)
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz:
        await callback.answer("Test topilmadi", show_alert=True)
        return
    total = int(quiz["question_count"])
    chunk = int(quiz.get("chunk_size") or 0)
    if chunk <= 0 or total <= chunk:
        await callback.answer("Bu test qismlarga bo'linmagan.", show_alert=True)
        return
    total_parts = math.ceil(total / chunk)
    await callback.message.edit_text(  # type: ignore[union-attr]
        f"📚 <b>«{html.escape(quiz['title'])}» — Qismlar ({total_parts} ta)</b>\n\n"
        f"Jami <b>{total}</b> ta savol <b>{chunk} tadan</b> takrorlanmas qismlarga bo'lingan.\n"
        "Xohlagan qismingizni tanlang — har bir qism ichida savollar va javoblar aralash keladi, "
        "boshqa qismlardagi savollar esa <b>aralashmaydi</b>!",
        parse_mode="HTML",
        reply_markup=quiz_parts_kb(quiz_id, total, chunk, page=page),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("partview:"))
async def cb_view_part(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    _, qid_s, part_s = callback.data.split(":", 2)  # type: ignore[union-attr]
    quiz_id, part_num = int(qid_s), int(part_s)
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz:
        await callback.answer("Test topilmadi", show_alert=True)
        return
    total = int(quiz["question_count"])
    chunk = int(quiz.get("chunk_size") or 0)
    if chunk <= 0:
        await callback.answer("Bo'lak hajmi belgilanmagan", show_alert=True)
        return
    total_parts = math.ceil(total / chunk)
    if part_num < 1 or part_num > total_parts:
        await callback.answer("Bunday qism yo'q", show_alert=True)
        return

    s_idx = (part_num - 1) * chunk + 1
    e_idx = min(total, part_num * chunk)
    page = (part_num - 1) // 16
    me = await bot.get_me()
    text = (
        f"🧩 <b>«{html.escape(quiz['title'])}» — {part_num}-qism</b>\n\n"
        f"❓ Savollar: <b>{s_idx}–{e_idx}</b> ({e_idx - s_idx + 1} ta)\n"
        f"⏱ Har bir savolga: <b>{format_time_limit_label(int(quiz['time_limit']))}</b>\n"
        f"🔀 Bu qism ichidagi savollar va variantlar aralashtiriladi.\n"
        f"🔒 Boshqa qismlardagi savollar tushmaydi!"
    )
    await callback.message.edit_text(  # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=part_actions_kb(quiz_id, quiz["share_code"], me.username or "", part_num, page=page),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("partlb:"))
async def cb_part_leaderboard(callback: CallbackQuery, db: Database) -> None:
    _, qid_s, part_s = callback.data.split(":", 2)  # type: ignore[union-attr]
    quiz_id, part_num = int(qid_s), int(part_s)
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz:
        await callback.answer("Test topilmadi", show_alert=True)
        return
    leaders = await db.get_quiz_leaderboard(quiz_id, limit=20, part_index=part_num)
    text = format_leaderboard(f"{quiz['title']} ({part_num}-qism)", leaders, limit=20)
    await callback.message.answer(text, parse_mode="HTML")  # type: ignore[union-attr]
    await callback.answer()


@router.callback_query(F.data.startswith("lb:"))
async def cb_leaderboard(callback: CallbackQuery, db: Database) -> None:
    quiz_id = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz:
        await callback.answer("Test topilmadi", show_alert=True)
        return
    leaders = await db.get_quiz_leaderboard(quiz_id, limit=20)
    text = format_leaderboard(quiz["title"], leaders, limit=20)
    await callback.message.answer(text, parse_mode="HTML")  # type: ignore[union-attr]
    await callback.answer()


@router.callback_query(F.data.startswith("cfg:"))
async def cb_settings(callback: CallbackQuery, db: Database) -> None:
    quiz_id = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz or quiz["creator_id"] != callback.from_user.id:
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    await callback.message.edit_text(  # type: ignore[union-attr]
        f"⚙️ <b>«{html.escape(quiz['title'])}» — Sozlamalar</b>\n\n"
        "<i>Eslatma: «Bir nechta javob» yoki «Qayta ovoz berish» yoqilsa, "
        "test avtomatik Inline tugmalar rejimida ishlaydi.</i>",
        parse_mode="HTML",
        reply_markup=quiz_settings_kb(quiz),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("tog:"))
async def cb_toggle_setting(callback: CallbackQuery, db: Database) -> None:
    _, qid_s, field = callback.data.split(":", 2)  # type: ignore[union-attr]
    quiz_id = int(qid_s)
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz or quiz["creator_id"] != callback.from_user.id:
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return

    if field == "mode":
        new_val = "inline" if quiz["mode"] == "poll" else "poll"
        await db.update_quiz_field(quiz_id, "mode", new_val)
    else:
        new_val = 0 if quiz[field] else 1
        await db.update_quiz_field(quiz_id, field, new_val)
        # Multi-answer and revote require Inline mode
        if field in ("allow_multiple_answers", "allow_revote") and new_val == 1:
            await db.update_quiz_field(quiz_id, "mode", "inline")

    updated = await db.get_quiz_by_id(quiz_id)
    await callback.message.edit_reply_markup(reply_markup=quiz_settings_kb(updated))  # type: ignore[union-attr,arg-type]
    await callback.answer("Saqlandi ✅")


@router.callback_query(F.data.startswith("cfg_time:"))
async def cb_cfg_time(callback: CallbackQuery, db: Database) -> None:
    quiz_id = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz or quiz["creator_id"] != callback.from_user.id:
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    await callback.message.edit_text(  # type: ignore[union-attr]
        "⏱ Har bir savol uchun <b>vaqt chegarasini</b> tanlang:",
        parse_mode="HTML",
        reply_markup=time_limit_kb(prefix=f"settime_{quiz_id}", current=quiz["time_limit"]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("settime_"))
async def cb_set_time(callback: CallbackQuery, db: Database) -> None:
    left, sec_s = callback.data.split(":", 1)  # type: ignore[union-attr]
    quiz_id = int(left.replace("settime_", ""))
    sec = int(sec_s)
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz or quiz["creator_id"] != callback.from_user.id:
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    await db.update_quiz_field(quiz_id, "time_limit", sec)
    updated = await db.get_quiz_by_id(quiz_id)
    await callback.message.edit_text(  # type: ignore[union-attr]
        f"⚙️ <b>«{html.escape(updated['title'])}» — Sozlamalar</b>",  # type: ignore[index]
        parse_mode="HTML",
        reply_markup=quiz_settings_kb(updated),  # type: ignore[arg-type]
    )
    await callback.answer(f"Vaqt: {format_time_limit_label(sec)} ✅")


@router.callback_query(F.data.startswith("cfg_cnt:"))
async def cb_cfg_cnt(callback: CallbackQuery, db: Database) -> None:
    quiz_id = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz or quiz["creator_id"] != callback.from_user.id:
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    total = int(quiz["question_count"])
    if total < 1:
        await callback.answer("Testda savol yo'q", show_alert=True)
        return
    await callback.message.edit_text(  # type: ignore[union-attr]
        f"📦 Savollarni nechta savoldan <b>alohida qismlarga</b> bo'laylik? (jami bazada: <b>{total}</b> ta):",
        parse_mode="HTML",
        reply_markup=question_count_kb(total, prefix=f"setcnt_{quiz_id}"),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("setcnt_"))
async def cb_set_cnt(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    left, val = callback.data.split(":", 1)  # type: ignore[union-attr]
    quiz_id = int(left.replace("setcnt_", ""))
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz or quiz["creator_id"] != callback.from_user.id:
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return

    if val == "cancel":
        await callback.message.edit_text(  # type: ignore[union-attr]
            f"⚙️ <b>«{html.escape(quiz['title'])}» — Sozlamalar</b>",
            parse_mode="HTML",
            reply_markup=quiz_settings_kb(quiz),
        )
        await callback.answer()
        return

    if val == "custom":
        await state.set_state(EditQuizStates.waiting_custom_count)
        await state.update_data(edit_quiz_id=quiz_id)
        await callback.message.edit_text(  # type: ignore[union-attr]
            f"✏️ Nechta savol chiqishini kiriting (1 dan {quiz['question_count']} gacha):"
        )
        await callback.answer()
        return

    cnt = int(val)
    total = int(quiz["question_count"])
    chunk_size = 0 if (cnt <= 0 or cnt >= total) else cnt
    await db.update_quiz_field(quiz_id, "chunk_size", chunk_size)
    await db.update_quiz_field(quiz_id, "question_limit", 0)
    updated = await db.get_quiz_by_id(quiz_id)
    await callback.message.edit_text(  # type: ignore[union-attr]
        f"⚙️ <b>«{html.escape(updated['title'])}» — Sozlamalar</b>",  # type: ignore[index]
        parse_mode="HTML",
        reply_markup=quiz_settings_kb(updated),  # type: ignore[arg-type]
    )
    await callback.answer("Bo'laklar yangilandi ✅")


@router.message(EditQuizStates.waiting_custom_count, F.text)
async def edit_custom_count_msg(message: Message, state: FSMContext, db: Database) -> None:
    data = await state.get_data()
    quiz_id = data.get("edit_quiz_id")
    if not quiz_id or not (message.text or "").strip().isdigit():
        await message.answer("❗️ Iltimos, butun son kiriting.")
        return
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz:
        await state.clear()
        return
    total = int(quiz["question_count"])
    num = int(message.text.strip())
    if num < 1 or num > total:
        await message.answer(f"❗️ 1 dan {total} gacha son kiriting.")
        return
    chunk_size = 0 if num >= total else num
    await db.update_quiz_field(quiz_id, "chunk_size", chunk_size)
    await db.update_quiz_field(quiz_id, "question_limit", 0)
    await state.clear()
    updated = await db.get_quiz_by_id(quiz_id)
    if chunk_size > 0:
        parts = math.ceil(total / chunk_size)
        msg = f"✅ Saqlandi! <b>{total}</b> ta savol <b>{chunk_size} tadan {parts} ta alohida qismga</b> bo'lindi."
    else:
        msg = f"✅ Saqlandi! Barcha <b>{total}</b> ta savol bitta testda chiqadi."
    await message.answer(
        msg,
        parse_mode="HTML",
        reply_markup=quiz_settings_kb(updated),  # type: ignore[arg-type]
    )


@router.callback_query(F.data.startswith("addq:"))
async def cb_add_question(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    quiz_id = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz or quiz["creator_id"] != callback.from_user.id:
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    await state.set_state(CreateQuizStates.adding_questions)
    await state.update_data(quiz_id=quiz_id, pre_text="", pre_media_type="", pre_media_id="")
    await callback.message.answer(  # type: ignore[union-attr]
        f"➕ <b>«{html.escape(quiz['title'])}»</b> testiga savol qo'shish.\n"
        "<b>«Savol tuzish»</b> tugmasini bosing, qo'lda yozing yoki fayl/rasm yuboring.\n"
        "Tugatish uchun <b>«✅ Yakunlash»</b> tugmasini bosing.",
        parse_mode="HTML",
        reply_markup=question_creation_kb(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("del_ask:"))
async def cb_del_ask(callback: CallbackQuery, db: Database) -> None:
    quiz_id = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz or quiz["creator_id"] != callback.from_user.id:
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    await callback.message.edit_text(  # type: ignore[union-attr]
        f"🗑 <b>«{html.escape(quiz['title'])}»</b> testini rostdan ham o'chirmoqchimisiz?",
        parse_mode="HTML",
        reply_markup=confirm_delete_kb(quiz_id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("del_yes:"))
async def cb_del_yes(callback: CallbackQuery, db: Database) -> None:
    quiz_id = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    deleted = await db.delete_quiz(quiz_id, callback.from_user.id)
    if deleted:
        await callback.message.edit_text("✅ Test o'chirildi.")  # type: ignore[union-attr]
    else:
        await callback.answer("O'chirib bo'lmadi", show_alert=True)
        return
    await callback.answer()
