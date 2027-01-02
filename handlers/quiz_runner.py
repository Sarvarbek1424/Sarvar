from __future__ import annotations

import asyncio
import html
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message, PollAnswer

from config import Config
from database import Database
from keyboards import inline_question_kb, run_control_kb
from utils.text_utils import (
    format_leaderboard,
    format_time_limit_label,
    prepare_run_questions,
    truncate_text,
)

logger = logging.getLogger(__name__)
router = Router(name="quiz_runner")


@dataclass
class PlayerScore:
    user_id: int
    full_name: str
    username: str = ""
    correct_count: int = 0
    answered_count: int = 0
    total_time_sec: float = 0.0
    # Track per-question state for inline revote / multi-answer
    q_correct: dict[int, bool] = field(default_factory=dict)
    q_time: dict[int, float] = field(default_factory=dict)
    q_selections: dict[int, set[int]] = field(default_factory=dict)


@dataclass
class ActiveRun:
    run_id: int
    quiz: dict[str, Any]
    chat_id: int
    started_by: int
    is_group: bool
    questions: list[dict[str, Any]]
    part_num: int = 0
    display_title: str = ""
    current_idx: int = -1
    current_q_sent_at: float = 0.0
    current_q_mode: str = "poll"  # 'poll' or 'inline'
    current_message_id: Optional[int] = None
    current_poll_id: Optional[str] = None
    poll_ids: dict[str, int] = field(default_factory=dict)  # poll_id -> q_idx
    poll_sent_at: dict[int, float] = field(default_factory=dict)  # q_idx -> monotonic timestamp
    players: dict[int, PlayerScore] = field(default_factory=dict)
    answered_current: set[int] = field(default_factory=set)
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    advance_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: Optional[asyncio.Task] = None


# In-memory registry of active quiz runs (keyed by chat_id) and poll mappings
ACTIVE_RUNS: dict[int, ActiveRun] = {}
POLL_TO_CHAT: dict[str, int] = {}
RUN_ID_TO_CHAT: dict[int, int] = {}


def _can_use_native_poll(quiz: dict[str, Any], question: dict[str, Any], config: Config) -> bool:
    if quiz["mode"] != "poll":
        return False
    if quiz["allow_multiple_answers"] or quiz["allow_revote"]:
        return False
    if len(question["correct_indices"]) != 1:
        return False
    opts = question["options"]
    if len(opts) < 2 or len(opts) > config.poll_max_options:
        return False
    if len(question["text"]) > config.poll_question_max_len:
        return False
    if any(len(o) > config.poll_option_max_len for o in opts):
        return False
    return True


async def _send_pre_media(bot: Bot, chat_id: int, q: dict[str, Any]) -> None:
    pre_text = (q.get("pre_text") or "").strip()
    media_type = (q.get("pre_media_type") or "").strip()
    media_id = (q.get("pre_media_id") or "").strip()
    caption = pre_text[:1024] if pre_text else None

    if not media_type and not pre_text:
        return

    try:
        if media_type == "photo" and media_id:
            await bot.send_photo(chat_id, media_id, caption=caption)
        elif media_type == "video" and media_id:
            await bot.send_video(chat_id, media_id, caption=caption)
        elif media_type == "audio" and media_id:
            await bot.send_audio(chat_id, media_id, caption=caption)
        elif media_type == "voice" and media_id:
            await bot.send_voice(chat_id, media_id, caption=caption)
        elif media_type == "animation" and media_id:
            await bot.send_animation(chat_id, media_id, caption=caption)
        elif pre_text:
            await bot.send_message(chat_id, html.escape(pre_text), parse_mode="HTML")
    except Exception as exc:
        logger.warning("Failed to send pre-media for chat %s: %s", chat_id, exc)


def _format_inline_question(q_idx: int, total: int, q: dict[str, Any], time_limit: int, allow_multiple: bool) -> str:
    letters = "ABCDEFGHIJKL"
    header = f"❓ <b>Savol {q_idx + 1}/{total}</b> • ⏱ {format_time_limit_label(time_limit)}"
    if allow_multiple:
        header += " • <i>(bir nechta javob tanlash mumkin)</i>"
    body = html.escape(q["text"])
    opts_text = "\n".join(
        f"<b>{letters[i] if i < len(letters) else i + 1})</b> {html.escape(opt)}"
        for i, opt in enumerate(q["options"])
    )
    return f"{header}\n\n{body}\n\n{opts_text}"


def _recompute_player_totals(player: PlayerScore) -> None:
    player.correct_count = sum(1 for v in player.q_correct.values() if v)
    player.answered_count = len(player.q_correct)
    player.total_time_sec = sum(player.q_time.values())


async def _wait_for_question_timer(run: ActiveRun, seconds: int) -> bool:
    """Wait until timer ends, everyone in solo chat answers, or run is stopped.

    Returns True if the timer expired (timed out), False if stopped or answered early.
    """
    deadline = time.monotonic() + max(5, seconds)
    while not run.stop_event.is_set() and not run.advance_event.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        stop_task = asyncio.create_task(run.stop_event.wait())
        adv_task = asyncio.create_task(run.advance_event.wait())
        try:
            await asyncio.wait(
                {stop_task, adv_task},
                timeout=remaining,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for t in (stop_task, adv_task):
                if not t.done():
                    t.cancel()
    return False


async def _run_quiz_loop(bot: Bot, db: Database, config: Config, run: ActiveRun) -> None:
    quiz = run.quiz
    total = len(run.questions)
    time_limit = max(config.poll_min_open_period, min(int(quiz["time_limit"]), config.poll_max_open_period))
    is_anonymous_poll = bool(quiz["is_anonymous"])

    try:
        shown_title = run.display_title or quiz["title"]
        intro = (
            f"🏁 <b>«{html.escape(shown_title)}»</b> testi boshlanmoqda!\n"
            f"❓ Savollar: <b>{total}</b> ta\n"
            f"⏱ Har bir savolga: <b>{format_time_limit_label(time_limit)}</b>\n"
            f"🔀 Savollar va variantlar aralashtirilgan."
        )
        if is_anonymous_poll and quiz["mode"] == "poll":
            intro += (
                "\n\n<i>⚠️ Eslatma: anonim so'rovnomada Telegram ishtirokchilarning "
                "shaxsiy natijalarini botga yubormaydi.</i>"
            )
        await bot.send_message(
            run.chat_id,
            intro,
            parse_mode="HTML",
            reply_markup=run_control_kb(run.run_id),
        )
        await asyncio.sleep(2.5)

        for idx, q in enumerate(run.questions):
            if run.stop_event.is_set():
                break

            run.current_idx = idx
            run.answered_current.clear()
            run.advance_event.clear()

            await _send_pre_media(bot, run.chat_id, q)

            use_poll = _can_use_native_poll(quiz, q, config)
            if use_poll:
                run.current_q_mode = "poll"
                explanation = truncate_text(q.get("explanation") or "", config.poll_explanation_max_len) or None
                try:
                    sent = await bot.send_poll(
                        chat_id=run.chat_id,
                        question=f"[{idx + 1}/{total}] {q['text']}"[: config.poll_question_max_len],
                        options=[truncate_text(o, config.poll_option_max_len) for o in q["options"]],
                        type="quiz",
                        correct_option_id=int(q["correct_indices"][0]),
                        is_anonymous=is_anonymous_poll,
                        explanation=explanation,
                        explanation_parse_mode=None,
                        open_period=time_limit,
                    )
                    run.current_message_id = sent.message_id
                    run.current_q_sent_at = time.monotonic()
                    if sent.poll:
                        run.current_poll_id = sent.poll.id
                        run.poll_ids[sent.poll.id] = idx
                        run.poll_sent_at[idx] = run.current_q_sent_at
                        POLL_TO_CHAT[sent.poll.id] = run.chat_id
                except TelegramRetryAfter as exc:
                    await asyncio.sleep(exc.retry_after + 1)
                    continue
                except TelegramBadRequest as exc:
                    logger.warning("send_poll failed (%s), falling back to inline mode", exc)
                    use_poll = False

            inline_text: Optional[str] = None
            if not use_poll:
                run.current_q_mode = "inline"
                run.current_poll_id = None
                allow_multi = bool(quiz["allow_multiple_answers"])
                inline_text = _format_inline_question(idx, total, q, time_limit, allow_multi)
                sent = await bot.send_message(
                    chat_id=run.chat_id,
                    text=inline_text,
                    parse_mode="HTML",
                    reply_markup=inline_question_kb(
                        run.run_id,
                        idx,
                        q["options"],
                        allow_multiple=allow_multi,
                    ),
                )
                run.current_message_id = sent.message_id
                run.current_q_sent_at = time.monotonic()

            timed_out = await _wait_for_question_timer(run, time_limit)

            # Lock inline question message after answer or timer expiry and show result
            if run.current_q_mode == "inline" and run.current_message_id:
                letters = "ABCDEFGHIJKL"
                correct_labels = ", ".join(
                    f"<b>{letters[i] if i < len(letters) else i + 1}) {html.escape(q['options'][i])}</b>"
                    for i in q["correct_indices"]
                    if 0 <= i < len(q["options"])
                )
                if run.stop_event.is_set():
                    try:
                        await bot.edit_message_reply_markup(
                            chat_id=run.chat_id,
                            message_id=run.current_message_id,
                            reply_markup=None,
                        )
                    except TelegramBadRequest:
                        pass
                elif timed_out:
                    try:
                        await bot.edit_message_reply_markup(
                            chat_id=run.chat_id,
                            message_id=run.current_message_id,
                            reply_markup=None,
                        )
                    except TelegramBadRequest:
                        pass
                    summary = f"⏰ Vaqt tugadi! To'g'ri javob: {correct_labels}"
                    if q.get("explanation"):
                        summary += f"\n💡 <i>{html.escape(q['explanation'])}</i>"
                    await bot.send_message(run.chat_id, summary, parse_mode="HTML")
                else:
                    # User answered in time (solo chat): show result without "Vaqt tugadi!"
                    player = run.players.get(run.started_by) or next(iter(run.players.values()), None)
                    is_right = bool(player and player.q_correct.get(idx))
                    if is_right:
                        result_line = "✅ <b>To'g'ri javob!</b>"
                    else:
                        result_line = f"❌ <b>Noto'g'ri!</b> To'g'ri javob: {correct_labels}"
                    if q.get("explanation"):
                        result_line += f"\n💡 <i>{html.escape(q['explanation'])}</i>"

                    edited = False
                    if inline_text and len(inline_text) + len(result_line) + 2 <= 4096:
                        try:
                            await bot.edit_message_text(
                                chat_id=run.chat_id,
                                message_id=run.current_message_id,
                                text=f"{inline_text}\n\n{result_line}",
                                parse_mode="HTML",
                                reply_markup=None,
                            )
                            edited = True
                        except TelegramBadRequest:
                            pass
                    if not edited:
                        try:
                            await bot.edit_message_reply_markup(
                                chat_id=run.chat_id,
                                message_id=run.current_message_id,
                                reply_markup=None,
                            )
                        except TelegramBadRequest:
                            pass
                        await bot.send_message(run.chat_id, result_line, parse_mode="HTML")

            if idx + 1 < total and not run.stop_event.is_set():
                await asyncio.sleep(1.5)

        # Save all participant results and show leaderboard
        status = "stopped" if run.stop_event.is_set() else "finished"
        await db.finish_run(run.run_id, time.time(), status=status)

        for player in run.players.values():
            _recompute_player_totals(player)
            await db.save_run_result(
                run_id=run.run_id,
                quiz_id=quiz["id"],
                user_id=player.user_id,
                full_name=player.full_name,
                username=player.username,
                correct_count=player.correct_count,
                answered_count=player.answered_count,
                total_questions=total,
                total_time_sec=player.total_time_sec,
                part_index=run.part_num,
            )

        leaders = await db.get_run_leaderboard(run.run_id, limit=20)
        header_note = "⏹ Test to'xtatildi.\n\n" if run.stop_event.is_set() else "🎉 Test yakunlandi!\n\n"
        lb_text = header_note + format_leaderboard(run.display_title or quiz["title"], leaders, limit=20)
        await bot.send_message(run.chat_id, lb_text, parse_mode="HTML")

    except asyncio.CancelledError:
        logger.info("Quiz run %s cancelled", run.run_id)
    except Exception:
        logger.exception("Quiz run %s crashed", run.run_id)
        try:
            await bot.send_message(run.chat_id, "❌ Testni yurgizishda kutilmagan xatolik yuz berdi.")
        except Exception:
            pass
    finally:
        # Clean up registries
        ACTIVE_RUNS.pop(run.chat_id, None)
        RUN_ID_TO_CHAT.pop(run.run_id, None)
        for pid in list(run.poll_ids.keys()):
            POLL_TO_CHAT.pop(pid, None)


async def start_quiz_run(
    bot: Bot,
    db: Database,
    chat_id: int,
    started_by: int,
    quiz: dict[str, Any],
    is_group: bool,
    config: Config | None = None,
    part_num: int = 0,
) -> None:
    if config is None:
        from config import load_config

        config = load_config()

    if chat_id in ACTIVE_RUNS:
        await bot.send_message(
            chat_id,
            "⚠️ Bu chatda hozir boshqa test ketyapti! Uni to'xtatish uchun /stop bosing.",
        )
        return

    raw_questions = await db.get_questions(quiz["id"])
    if not raw_questions:
        await bot.send_message(chat_id, "❌ Bu testda hali savollar yo'q.")
        return

    chunk_size = int(quiz.get("chunk_size") or 0)
    display_title = quiz["title"]
    if part_num >= 1 and chunk_size > 0:
        # Strictly partition BEFORE shuffling so parts NEVER overlap!
        start_i = (part_num - 1) * chunk_size
        end_i = start_i + chunk_size
        sliced = raw_questions[start_i:end_i]
        if not sliced:
            await bot.send_message(chat_id, f"❌ {part_num}-qism topilmadi.")
            return
        real_end = start_i + len(sliced)
        display_title = f"{quiz['title']} — {part_num}-qism ({start_i + 1}–{real_end})"
        prepared = prepare_run_questions(
            questions=sliced,
            question_limit=0,
            shuffle_questions=bool(quiz.get("shuffle_questions", 1)),
            shuffle_options=bool(quiz.get("shuffle_options", 1)),
        )
    else:
        part_num = 0
        prepared = prepare_run_questions(
            questions=raw_questions,
            question_limit=int(quiz.get("question_limit") or 0),
            shuffle_questions=bool(quiz.get("shuffle_questions", 1)),
            shuffle_options=bool(quiz.get("shuffle_options", 1)),
        )

    run_id = await db.create_run(
        quiz_id=quiz["id"],
        chat_id=chat_id,
        started_by=started_by,
        is_group=is_group,
        total_questions=len(prepared),
        started_at=time.time(),
        part_index=part_num,
    )

    run = ActiveRun(
        run_id=run_id,
        quiz=quiz,
        chat_id=chat_id,
        started_by=started_by,
        is_group=is_group,
        questions=prepared,
        part_num=part_num,
        display_title=display_title,
    )
    ACTIVE_RUNS[chat_id] = run
    RUN_ID_TO_CHAT[run_id] = chat_id
    run.task = asyncio.create_task(_run_quiz_loop(bot, db, config, run))


@router.callback_query(F.data.startswith("runpart:"))
async def cb_start_quiz_part(callback: CallbackQuery, bot: Bot, db: Database, config: Config) -> None:
    _, qid_s, part_s = callback.data.split(":", 2)  # type: ignore[union-attr]
    quiz_id, part_num = int(qid_s), int(part_s)
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz:
        await callback.answer("Test topilmadi", show_alert=True)
        return
    if not callback.message:
        await callback.answer()
        return

    chat = callback.message.chat
    is_group = chat.type in ("group", "supergroup")
    await callback.answer(f"{part_num}-qism boshlanmoqda... ▶️")
    await start_quiz_run(
        bot=bot,
        db=db,
        chat_id=chat.id,
        started_by=callback.from_user.id,
        quiz=quiz,
        is_group=is_group,
        config=config,
        part_num=part_num,
    )


@router.callback_query(F.data.startswith("run:"))
async def cb_start_quiz(callback: CallbackQuery, bot: Bot, db: Database, config: Config) -> None:
    quiz_id = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    quiz = await db.get_quiz_by_id(quiz_id)
    if not quiz:
        await callback.answer("Test topilmadi", show_alert=True)
        return
    if not callback.message:
        await callback.answer()
        return

    chat = callback.message.chat
    is_group = chat.type in ("group", "supergroup")
    await callback.answer("Boshlanmoqda... ▶️")
    await start_quiz_run(
        bot=bot,
        db=db,
        chat_id=chat.id,
        started_by=callback.from_user.id,
        quiz=quiz,
        is_group=is_group,
        config=config,
    )


@router.message(Command("stop"))
async def cmd_stop_run(message: Message) -> None:
    run = ACTIVE_RUNS.get(message.chat.id)
    if not run:
        await message.answer("Hozir faol test yo'q.")
        return
    run.stop_event.set()
    await message.answer("⏹ Test to'xtatilmoqda, natijalar tayyorlanmoqda...")


@router.callback_query(F.data.startswith("stoprun:"))
async def cb_stop_run(callback: CallbackQuery) -> None:
    run_id = int(callback.data.split(":", 1)[1])  # type: ignore[union-attr]
    chat_id = RUN_ID_TO_CHAT.get(run_id)
    run = ACTIVE_RUNS.get(chat_id) if chat_id is not None else None
    if not run:
        await callback.answer("Test allaqachon tugagan.", show_alert=True)
        return
    run.stop_event.set()
    await callback.answer("To'xtatilmoqda... ⏹")


# -------------------- Native Telegram Poll Answers --------------------

@router.poll_answer()
async def handle_poll_answer(poll_answer: PollAnswer) -> None:
    poll_id = poll_answer.poll_id
    chat_id = POLL_TO_CHAT.get(poll_id)
    if chat_id is None:
        return
    run = ACTIVE_RUNS.get(chat_id)
    if run is None or poll_id not in run.poll_ids:
        return

    q_idx = run.poll_ids[poll_id]
    q = run.questions[q_idx]
    user = poll_answer.user
    voter_chat = poll_answer.voter_chat
    if user is not None:
        voter_id = user.id
        voter_name = user.full_name
        voter_username = user.username or ""
    elif voter_chat is not None:
        voter_id = voter_chat.id
        voter_name = voter_chat.title or "Anonim admin"
        voter_username = voter_chat.username or ""
    else:
        return

    elapsed = max(0.1, time.monotonic() - run.poll_sent_at.get(q_idx, run.current_q_sent_at))
    elapsed = min(elapsed, float(run.quiz["time_limit"]))

    player = run.players.get(voter_id)
    if player is None:
        player = PlayerScore(
            user_id=voter_id,
            full_name=voter_name,
            username=voter_username,
        )
        run.players[voter_id] = player

    chosen = sorted(poll_answer.option_ids)
    correct = sorted(q["correct_indices"])
    player.q_correct[q_idx] = (chosen == correct)
    player.q_time[q_idx] = elapsed
    _recompute_player_totals(player)

    # In solo chat, advance right away after a short pause so the user sees explanation!
    if not run.is_group and q_idx == run.current_idx:
        run.answered_current.add(voter_id)

        async def _delayed_advance() -> None:
            await asyncio.sleep(1.5)
            if run.current_idx == q_idx:
                run.advance_event.set()

        asyncio.create_task(_delayed_advance())


# -------------------- Inline Quiz Mode Answers --------------------

@router.callback_query(F.data.startswith("ians:"))
async def cb_inline_answer(callback: CallbackQuery) -> None:
    _, run_id_s, q_idx_s, opt_idx_s = callback.data.split(":", 3)  # type: ignore[union-attr]
    run_id, q_idx, opt_idx = int(run_id_s), int(q_idx_s), int(opt_idx_s)

    chat_id = RUN_ID_TO_CHAT.get(run_id)
    run = ACTIVE_RUNS.get(chat_id) if chat_id is not None else None
    if not run or q_idx != run.current_idx:
        await callback.answer("⏰ Bu savol uchun vaqt tugagan.", show_alert=True)
        return

    q = run.questions[q_idx]
    user = callback.from_user
    allow_multi = bool(run.quiz["allow_multiple_answers"])
    allow_revote = bool(run.quiz["allow_revote"])

    player = run.players.get(user.id)
    if player is None:
        player = PlayerScore(
            user_id=user.id,
            full_name=user.full_name,
            username=user.username or "",
        )
        run.players[user.id] = player

    if not allow_multi:
        if q_idx in player.q_correct and not allow_revote:
            await callback.answer("Siz allaqachon javob bergansiz!", show_alert=True)
            return
        elapsed = max(0.1, min(time.monotonic() - run.current_q_sent_at, float(run.quiz["time_limit"])))
        is_right = opt_idx in q["correct_indices"]
        player.q_correct[q_idx] = is_right
        player.q_time[q_idx] = elapsed
        _recompute_player_totals(player)

        if is_right:
            await callback.answer("✅ To'g'ri javob!", show_alert=False)
        else:
            exp = f"\n💡 {q['explanation']}" if q.get("explanation") else ""
            await callback.answer(f"❌ Noto'g'ri!{exp}"[:200], show_alert=bool(exp))

        if not run.is_group and not allow_revote:
            run.advance_event.set()
        return

    # Multi-answer selection toggle
    sel = player.q_selections.setdefault(q_idx, set())
    if q_idx in player.q_correct and not allow_revote:
        await callback.answer("Siz javobni tasdiqlagansiz!", show_alert=True)
        return
    if opt_idx in sel:
        sel.remove(opt_idx)
        await callback.answer("Belgi olindi")
    else:
        sel.add(opt_idx)
        await callback.answer("Belgilandi — «Javobni tasdiqlash» ni bosing")

    # Update keyboard selection ticks in solo chat cleanly
    if not run.is_group and callback.message:
        try:
            await callback.message.edit_reply_markup(
                reply_markup=inline_question_kb(
                    run.run_id,
                    q_idx,
                    q["options"],
                    selected=sel,
                    allow_multiple=True,
                )
            )
        except TelegramBadRequest:
            pass


@router.callback_query(F.data.startswith("isub:"))
async def cb_inline_submit(callback: CallbackQuery) -> None:
    _, run_id_s, q_idx_s = callback.data.split(":", 2)  # type: ignore[union-attr]
    run_id, q_idx = int(run_id_s), int(q_idx_s)
    chat_id = RUN_ID_TO_CHAT.get(run_id)
    run = ACTIVE_RUNS.get(chat_id) if chat_id is not None else None
    if not run or q_idx != run.current_idx:
        await callback.answer("⏰ Vaqt tugagan.", show_alert=True)
        return

    user = callback.from_user
    player = run.players.get(user.id)
    if not player or not player.q_selections.get(q_idx):
        await callback.answer("Avval kamida 1 ta variant tanlang!", show_alert=True)
        return

    q = run.questions[q_idx]
    elapsed = max(0.1, min(time.monotonic() - run.current_q_sent_at, float(run.quiz["time_limit"])))
    is_right = sorted(player.q_selections[q_idx]) == sorted(q["correct_indices"])
    player.q_correct[q_idx] = is_right
    player.q_time[q_idx] = elapsed
    _recompute_player_totals(player)

    await callback.answer(
        "✅ To'g'ri!" if is_right else "❌ Noto'g'ri!",
        show_alert=False,
    )
    if not run.is_group and not bool(run.quiz["allow_revote"]):
        run.advance_event.set()
