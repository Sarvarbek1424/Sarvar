from __future__ import annotations

import html
import random
import re
from typing import Any

# Common apostrophe variants used in Uzbek Latin text
APOSTROPHE_RE = re.compile(r"[‘’`´ʼʻʹ]")
WHITESPACE_RE = re.compile(r"\s+")
PUNCT_STRIP_RE = re.compile(r"[^\w\s]+", re.UNICODE)


def normalize_text(text: str) -> str:
    """Normalize text for reliable duplicate comparison (Uzbek/Cyrillic/English safe)."""
    if not text:
        return ""
    s = APOSTROPHE_RE.sub("'", text.lower())
    s = WHITESPACE_RE.sub(" ", s).strip()
    return s


def question_dedup_key(question_text: str, options: list[str], correct_indices: list[int]) -> tuple[str, tuple[str, ...]]:
    """Build a key combining normalized question text and normalized correct answer text(s).

    If two questions have the same question text AND the same correct answer(s),
    they produce the exact same key and only the first one is kept.
    """
    q_norm = PUNCT_STRIP_RE.sub(" ", normalize_text(question_text))
    q_norm = WHITESPACE_RE.sub(" ", q_norm).strip()

    correct_texts: list[str] = []
    for idx in correct_indices:
        if 0 <= idx < len(options):
            a_norm = PUNCT_STRIP_RE.sub(" ", normalize_text(options[idx]))
            a_norm = WHITESPACE_RE.sub(" ", a_norm).strip()
            correct_texts.append(a_norm)
    correct_texts.sort()
    return (q_norm, tuple(correct_texts))


def deduplicate_questions(questions: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Remove duplicate questions where both the question text and correct answer match.

    Returns (unique_questions, removed_count).
    """
    seen: set[tuple[str, tuple[str, ...]]] = set()
    unique: list[dict[str, Any]] = []
    removed = 0
    for q in questions:
        key = question_dedup_key(q["text"], q["options"], q["correct_indices"])
        if key in seen:
            removed += 1
            continue
        seen.add(key)
        unique.append(q)
    return unique, removed


def shuffle_question_options(question: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of the question with options shuffled and correct_indices remapped.

    Example: if the correct answer was at index 0 (A) in the file,
    after shuffling it may move to index 3 (D) with correct_indices updated to [3].
    """
    options: list[str] = list(question["options"])
    correct_set: set[int] = set(question["correct_indices"])

    indexed = list(enumerate(options))
    random.shuffle(indexed)

    new_options: list[str] = []
    new_correct_indices: list[int] = []
    for new_idx, (old_idx, opt_text) in enumerate(indexed):
        new_options.append(opt_text)
        if old_idx in correct_set:
            new_correct_indices.append(new_idx)

    shuffled = dict(question)
    shuffled["options"] = new_options
    shuffled["correct_indices"] = sorted(new_correct_indices)
    return shuffled


def prepare_run_questions(
    questions: list[dict[str, Any]],
    question_limit: int = 0,
    shuffle_questions: bool = True,
    shuffle_options: bool = True,
) -> list[dict[str, Any]]:
    """Select, optionally shuffle questions, and optionally shuffle every question's options."""
    pool = [dict(q) for q in questions]
    if shuffle_questions:
        random.shuffle(pool)
    if question_limit and 0 < question_limit < len(pool):
        pool = pool[:question_limit]
    if shuffle_options:
        pool = [shuffle_question_options(q) for q in pool]
    return pool


def format_duration(seconds: float) -> str:
    """Format duration cleanly in Uzbek (e.g., '30 soniya', '1 daq 15 son')."""
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"{total} son"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} daq {secs} son" if secs else f"{minutes} daq"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} soat {minutes} daq"


def format_time_limit_label(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    if seconds % 60 == 0:
        return f"{seconds // 60} min"
    return f"{seconds // 60}m {seconds % 60}s"


def format_leaderboard(title: str, results: list[dict[str, Any]], limit: int = 20) -> str:
    """Render an HTML-formatted leaderboard matching @QuizBot's style."""
    safe_title = html.escape(title)
    if not results:
        return f"🏆 <b>{safe_title}</b>\n\nHozircha natijalar yo'q."

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = [f"🏆 <b>«{safe_title}» — G'oliblar ro'yxati</b>\n"]
    for idx, row in enumerate(results[:limit], start=1):
        badge = medals.get(idx, f"{idx}.")
        name = html.escape(row.get("full_name") or "Foydalanuvchi")
        correct = int(row.get("correct_count", 0))
        total = max(1, int(row.get("total_questions", 1)))
        pct = int(round((correct / total) * 100))
        elapsed = format_duration(float(row.get("total_time_sec", 0.0)))
        lines.append(f"{badge} <b>{name}</b> — {correct}/{total} ({pct}%) • ⏱ {elapsed}")

    return "\n".join(lines)


def truncate_text(text: str, max_len: int) -> str:
    text = text.strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"
