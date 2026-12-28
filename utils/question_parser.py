from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

# Letter mapping supporting Latin A-J and Cyrillic lookalikes commonly typed in Uzbek/Russian tests
LETTER_TO_INDEX: dict[str, int] = {
    "A": 0, "А": 0,
    "B": 1, "В": 1, "Б": 1,
    "C": 2, "С": 2,
    "D": 3, "Д": 3,
    "E": 4, "Е": 4,
    "F": 5, "Ф": 5,
    "G": 6, "Г": 6,
    "H": 7, "Х": 7,
    "I": 8,
    "J": 9,
}

# Standard numbered question start:
#   "1. Savol", "30.C++ tilida...", "40 Quyidagilardan...", "61Haqiqiy turdagi..."
QUESTION_START_PUNCT_RE = re.compile(
    r"^\s*(?:savol\s*|q\s*)?(\d{1,4})\s*[\.\)\-:]\s*(.+?)\s*$",
    re.IGNORECASE,
)
# Missing punctuation (e.g. "40 Quyidagilardan..." or "61Haqiqiy turdagi...")
QUESTION_START_NOPUNCT_RE = re.compile(
    r"^\s*(\d{1,4})\s*([A-ZА-ЯЁO'G'][^\n]{8,})\s*$"
)

# Uppercase option line: allows optional space after marker AND optional space after ')'/'.'
# Matches: "*A)8", "* A) 26 kesma", "B)Kichik", "+C) Toshkent", "A) ..."
UPPER_OPTION_RE = re.compile(
    r"^\s*([+\*✅✓☑]?)\s*([A-JА-Е])\s*([\)\.\-:])\s*(.+?)\s*$"
)
# Lowercase option line (handled carefully so Q11's "a. int main()" code lists don't pollute options)
LOWER_OPTION_RE = re.compile(
    r"^\s*([+\*✅✓☑]?)\s*([a-jа-е])\s*([\)\.\-:])\s+(.+?)\s*$"
)

# Inline correct marker (does NOT eat pure asterisk options like "*", "***", "****", "*****")
INLINE_CORRECT_MARKER_RE = re.compile(
    r"(?:\(\s*(?:to['‘’`ʼʻ]?g['‘’`ʼʻ]?ri|correct|right|javob)\s*\)|\[(?:to['‘’`ʼʻ]?g['‘’`ʼʻ]?ri|correct|\+)\]|✅|✓|☑)",
    re.IGNORECASE,
)
TRAILING_STAR_RE = re.compile(r"^(.*\w[^\s*]*)\s*\*+\s*$")

ANSWER_LINE_RE = re.compile(
    r"^\s*(?:to['‘’`ʼʻ]?g['‘’`ʼʻ]?ri\s+javob|javob|answer|ans|ответ|правильный\s+ответ)\s*[:=\-]\s*(.+?)\s*$",
    re.IGNORECASE,
)
EXPLANATION_LINE_RE = re.compile(
    r"^\s*(?:izoh|tushuntirish|explanation|comment|пояснение|комментарий)\s*[:=\-]\s*(.+?)\s*$",
    re.IGNORECASE,
)
ANSWER_KEY_HEADER_RE = re.compile(
    r"^\s*(?:javoblar(?:\s+kaliti)?|answers|answer\s+key|ключи|ответы)\s*[:=\-]?\s*$",
    re.IGNORECASE,
)
ANSWER_KEY_PAIR_RE = re.compile(
    r"(\d{1,4})\s*[\.\-:\)\s]\s*([A-Ja-jА-Еа-е])(?:\b|(?=[,;.\s]|$))"
)
SEPARATOR_RE = re.compile(r"^\s*(?:={3,}|-{3,}|_{3,}|\*{3,})\s*$")
QUESTION_DELIM_RE = re.compile(r"^\s*\+{3,}\s*$")

# Inline multi-option line splitter: e.g. "* A) 1   B) 0   C) true   D) false"
INLINE_OPT_SPLIT_CHECK_RE = re.compile(r"(?:^|\s)(?:[+\*]\s*)?[A-FА-Е]\)\s*")
INLINE_OPT_SPLIT_RE = re.compile(r"(?<![+\*])\s+(?=(?:[+\*]\s*)?[A-FА-Е]\)\s*)")

# Code-like snippets used inside question bodies (e.g. C++/Python ordering questions)
CODE_LINE_HINT_RE = re.compile(
    r"(?:#include|using\s+namespace|int\s+main|void\s+main|cout\s*<<|cin\s*>>|"
    r"return\s+0\s*;|print\s*\(|def\s+\w+\s*\(|for\s*\(|while\s*\(|if\s*\(|else\s*\{?|"
    r"^\s*[\{\}]\s*$|;\s*$)",
    re.IGNORECASE,
)


@dataclass
class ParseResult:
    questions: list[dict[str, Any]] = field(default_factory=list)
    missing_answer_count: int = 0
    invalid_count: int = 0
    notes: list[str] = field(default_factory=list)


def _letter_to_idx(token: str) -> Optional[int]:
    token = token.strip().upper()
    if len(token) == 1 and token in LETTER_TO_INDEX:
        return LETTER_TO_INDEX[token]
    return None


def _match_answer_to_indices(answer_raw: str, options: list[str], opt_letters: list[str]) -> list[int]:
    """Match an answer token (like 'A', 'B, D', '2', or exact option text) to option indices."""
    ans = answer_raw.strip()
    if not ans:
        return []

    ans_lower = ans.lower()
    for idx, opt in enumerate(options):
        if opt.strip().lower() == ans_lower:
            return [idx]

    parts = [p.strip(" .);:") for p in re.split(r"[,;/\s]+", ans) if p.strip(" .);:")]
    if parts:
        found: list[int] = []
        all_mapped = True
        for p in parts:
            if p.isdigit():
                num_idx = int(p) - 1
                if 0 <= num_idx < len(options):
                    found.append(num_idx)
                else:
                    all_mapped = False
            else:
                letter_upper = p.upper()
                if letter_upper in opt_letters:
                    found.append(opt_letters.index(letter_upper))
                else:
                    mapped = _letter_to_idx(letter_upper)
                    if mapped is not None and 0 <= mapped < len(options):
                        found.append(mapped)
                    else:
                        all_mapped = False
        if all_mapped and found:
            return sorted(set(found))

    m = re.match(r"^([A-Ja-jА-Еа-е])\s*[\)\.\-:]\s*", ans)
    if m:
        mapped = _letter_to_idx(m.group(1))
        if mapped is not None and 0 <= mapped < len(options):
            return [mapped]

    return []


def _extract_trailing_answer_key(lines: list[str]) -> tuple[list[str], dict[int, str]]:
    """Find and strip an answer key block at the end of a document (e.g. 'Javoblar:\\n1-A, 2-C')."""
    key_map: dict[int, str] = {}
    for idx in range(len(lines) - 1, max(-1, len(lines) - 80), -1):
        if ANSWER_KEY_HEADER_RE.match(lines[idx]):
            tail = "\n".join(lines[idx + 1 :])
            pairs = ANSWER_KEY_PAIR_RE.findall(tail)
            if len(pairs) >= 2:
                for num_s, letter in pairs:
                    key_map[int(num_s)] = letter.upper()
                return lines[:idx], key_map
    return lines, key_map


def _clean_option_and_flag(prefix_marker: str, opt_text: str) -> tuple[str, bool]:
    is_correct = bool(prefix_marker)
    text = opt_text.strip()
    if INLINE_CORRECT_MARKER_RE.search(text):
        is_correct = True
        text = INLINE_CORRECT_MARKER_RE.sub("", text).strip()
    elif not is_correct:
        m = TRAILING_STAR_RE.match(text)
        if m and m.group(1).strip():
            # Preserve pure math/star strings like "*", "***", "*****"
            candidate = m.group(1).strip()
            if candidate and not set(text) <= {"*", " "}:
                is_correct = True
                text = candidate
    return text or opt_text.strip(), is_correct


def parse_json_questions(data: Any) -> ParseResult:
    """Parse common JSON quiz schemas."""
    result = ParseResult()
    if isinstance(data, dict):
        items = data.get("questions") or data.get("items") or data.get("tests") or data.get("data")
        if not isinstance(items, list):
            result.notes.append("JSON ichida savollar ro'yxati topilmadi.")
            return result
    elif isinstance(data, list):
        items = data
    else:
        result.notes.append("JSON formati noto'g'ri.")
        return result

    for item in items:
        if not isinstance(item, dict):
            result.invalid_count += 1
            continue
        q_text = str(item.get("question") or item.get("text") or item.get("savol") or "").strip()
        raw_opts = item.get("options") or item.get("variants") or item.get("choices") or item.get("variantlar")
        if not q_text or not isinstance(raw_opts, list) or len(raw_opts) < 2:
            result.invalid_count += 1
            continue
        options = [str(o).strip() for o in raw_opts if str(o).strip()]
        if len(options) < 2:
            result.invalid_count += 1
            continue

        correct_indices: list[int] = []
        if isinstance(item.get("correct_indices"), list):
            correct_indices = [int(i) for i in item["correct_indices"] if isinstance(i, int) and 0 <= i < len(options)]
        elif item.get("correct_index") is not None and str(item["correct_index"]).isdigit():
            ci = int(item["correct_index"])
            if 0 <= ci < len(options):
                correct_indices = [ci]
        elif item.get("correct_option_id") is not None and str(item["correct_option_id"]).isdigit():
            ci = int(item["correct_option_id"])
            if 0 <= ci < len(options):
                correct_indices = [ci]
        else:
            ans_raw = item.get("answer") or item.get("correct") or item.get("javob") or item.get("correct_answer")
            if ans_raw is not None:
                opt_letters = [chr(ord("A") + i) for i in range(len(options))]
                correct_indices = _match_answer_to_indices(str(ans_raw), options, opt_letters)

        if not correct_indices:
            result.missing_answer_count += 1
            continue

        explanation = str(item.get("explanation") or item.get("izoh") or "").strip()
        result.questions.append(
            {
                "text": q_text,
                "options": options,
                "correct_indices": sorted(set(correct_indices)),
                "explanation": explanation,
            }
        )
    return result


def parse_tabular_rows(rows: list[list[str]]) -> ParseResult:
    """Parse CSV/TSV/Excel rows. Supports header-driven or positional formats."""
    result = ParseResult()
    if not rows:
        return result

    header = [c.lower().strip() for c in rows[0]]
    has_header = any(
        k in h
        for h in header
        for k in ("savol", "question", "variant", "option", "javob", "answer")
    )

    if has_header:
        q_col = next((i for i, h in enumerate(header) if "savol" in h or "question" in h), None)
        ans_col = next(
            (i for i, h in enumerate(header) if "javob" in h or "answer" in h or "correct" in h or "ответ" in h),
            None,
        )
        exp_col = next((i for i, h in enumerate(header) if "izoh" in h or "tushuntirish" in h or "expl" in h), None)
        opt_cols = [
            i for i, h in enumerate(header)
            if i not in (q_col, ans_col, exp_col)
            and (
                re.fullmatch(r"[a-j]", h)
                or h.startswith("opt")
                or h.startswith("var")
                or "option" in h
                or "variant" in h
            )
        ]
        if q_col is not None and len(opt_cols) >= 2:
            for row in rows[1:]:
                if q_col >= len(row) or not row[q_col].strip():
                    continue
                q_text = row[q_col].strip()
                options: list[str] = []
                correct_indices: list[int] = []
                for col_i in opt_cols:
                    if col_i < len(row) and row[col_i].strip():
                        raw_opt = row[col_i].strip()
                        prefix = raw_opt[0] if raw_opt.startswith(("+", "*")) else ""
                        if prefix:
                            raw_opt = raw_opt[1:].strip()
                        cleaned, is_corr = _clean_option_and_flag(prefix, raw_opt)
                        if is_corr:
                            correct_indices.append(len(options))
                        options.append(cleaned)
                if len(options) < 2:
                    result.invalid_count += 1
                    continue
                if ans_col is not None and ans_col < len(row) and row[ans_col].strip():
                    opt_letters = [chr(ord("A") + i) for i in range(len(options))]
                    matched = _match_answer_to_indices(row[ans_col], options, opt_letters)
                    if matched:
                        correct_indices = matched
                if not correct_indices:
                    result.missing_answer_count += 1
                    continue
                exp = row[exp_col].strip() if (exp_col is not None and exp_col < len(row)) else ""
                result.questions.append(
                    {
                        "text": q_text,
                        "options": options,
                        "correct_indices": sorted(set(correct_indices)),
                        "explanation": exp,
                    }
                )
            if result.questions or result.missing_answer_count:
                return result

    multi_col_rows = [r for r in rows if len([c for c in r if c.strip()]) >= 4]
    if len(multi_col_rows) >= max(1, int(len(rows) * 0.5)):
        for row in multi_col_rows:
            cleaned_cells = [c.strip() for c in row if c.strip()]
            if len(cleaned_cells) < 4:
                continue
            q_text = cleaned_cells[0]
            possible_ans = cleaned_cells[-1]
            options = cleaned_cells[1:-1]
            opt_letters = [chr(ord("A") + i) for i in range(len(options))]
            matched = _match_answer_to_indices(possible_ans, options, opt_letters)
            exp = ""
            if not matched and len(cleaned_cells) >= 5:
                possible_ans2 = cleaned_cells[-2]
                opts2 = cleaned_cells[1:-2]
                letters2 = [chr(ord("A") + i) for i in range(len(opts2))]
                matched2 = _match_answer_to_indices(possible_ans2, opts2, letters2)
                if matched2:
                    options = opts2
                    matched = matched2
                    exp = cleaned_cells[-1]

            if not matched:
                inline_correct: list[int] = []
                stripped_opts: list[str] = []
                for opt in cleaned_cells[1:]:
                    prefix = opt[0] if opt.startswith(("+", "*")) else ""
                    body = opt[1:].strip() if prefix else opt
                    c_opt, is_corr = _clean_option_and_flag(prefix, body)
                    if is_corr:
                        inline_correct.append(len(stripped_opts))
                    stripped_opts.append(c_opt)
                if inline_correct and len(stripped_opts) >= 2:
                    result.questions.append(
                        {
                            "text": q_text,
                            "options": stripped_opts,
                            "correct_indices": sorted(set(inline_correct)),
                            "explanation": "",
                        }
                    )
                else:
                    result.missing_answer_count += 1
                continue

            if len(options) >= 2:
                result.questions.append(
                    {
                        "text": q_text,
                        "options": options,
                        "correct_indices": matched,
                        "explanation": exp,
                    }
                )
        if result.questions or result.missing_answer_count:
            return result

    text_blob = "\n".join(" ".join(c for c in r if c) for r in rows)
    return parse_text_questions(text_blob)


def _finalize_block(
    result: ParseResult,
    q_num: Optional[int],
    q_lines: list[str],
    options: list[str],
    opt_letters: list[str],
    correct_indices: list[int],
    answer_raw: str,
    explanation: str,
    answer_key: dict[int, str],
) -> None:
    q_text = "\n".join(line.strip() for line in q_lines if line.strip()).strip()
    if not q_text:
        return
    if len(options) < 2:
        result.invalid_count += 1
        return

    final_correct = list(correct_indices)
    if not final_correct and answer_raw:
        final_correct = _match_answer_to_indices(answer_raw, options, opt_letters)
    if not final_correct and q_num is not None and q_num in answer_key:
        final_correct = _match_answer_to_indices(answer_key[q_num], options, opt_letters)

    if not final_correct:
        result.missing_answer_count += 1
        return

    result.questions.append(
        {
            "text": q_text,
            "options": [o.strip() for o in options],
            "correct_indices": sorted(set(final_correct)),
            "explanation": explanation.strip(),
        }
    )


def _parse_plus_minus_blocks(text: str) -> ParseResult:
    """Parse '++++' separated blocks where '====' separates question/options and '#opt' marks correct."""
    result = ParseResult()
    chunks = re.split(r"(?m)^\s*\+{3,}\s*$", text)
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = [p.strip() for p in re.split(r"(?m)^\s*={3,}\s*$", chunk) if p.strip()]
        if len(parts) < 3:
            continue
        q_text = parts[0]
        options: list[str] = []
        correct_indices: list[int] = []
        for p in parts[1:]:
            if p.startswith("#"):
                correct_indices.append(len(options))
                options.append(p[1:].strip())
            else:
                options.append(p)
        if len(options) < 2:
            result.invalid_count += 1
            continue
        if not correct_indices:
            result.missing_answer_count += 1
            continue
        result.questions.append(
            {
                "text": q_text,
                "options": options,
                "correct_indices": sorted(set(correct_indices)),
                "explanation": "",
            }
        )
    return result


def _match_question_start(
    line: str,
    current_q_num: Optional[int],
    has_options: bool,
    current_q_lines: list[str],
) -> Optional[tuple[int, str]]:
    """Detect a real numbered question start while ignoring numbered code lists inside a question."""
    m = QUESTION_START_PUNCT_RE.match(line)
    has_punct = True
    if not m:
        # Try missing punctuation only when previous question already has options OR no question started yet
        if has_options or current_q_num is None:
            m = QUESTION_START_NOPUNCT_RE.match(line)
            has_punct = False
        if not m:
            return None

    num = int(m.group(1))
    body = m.group(2).strip()
    if not body:
        return None

    # Ignore plain numbered sub-lists inside a question BEFORE options appear (like Q25's "1) int main() {")
    if current_q_num is not None and not has_options:
        # Sub-list starting at 1 or code lines inside a question without options
        if CODE_LINE_HINT_RE.search(body):
            return None
        if ")" in line[:8] and num <= current_q_num and num <= 15:
            return None
        # Also if previous lines contain "tartib bilan joylashtiring" / "ketma ketligini"
        joined_q = " ".join(current_q_lines).lower()
        if num <= 15 and ("ketma" in joined_q and "tartib" in joined_q):
            return None

    # Avoid mistaking things like "1. 2" or "2024-2025 O'quv yili..." header for a question
    if not has_punct and num >= 1900:
        return None
    if not has_punct and current_q_num is not None and not (current_q_num - 50 <= num <= current_q_num + 200):
        return None
    if re.match(r"^\d{4}\s*-\s*\d{4}", line):
        return None

    return num, body


def parse_text_questions(text: str) -> ParseResult:
    """Parse questions from plain text in common Uzbek, Russian, and English test formats."""
    if not text or not text.strip():
        return ParseResult()

    # Clean invisible Unicode / non-breaking spaces commonly emitted by PDF extractors
    cleaned_text = (
        text.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\xa0", " ")
        .replace("\u200b", "")
        .replace("\ufeff", "")
    )

    if "++++" in cleaned_text and "====" in cleaned_text:
        pm = _parse_plus_minus_blocks(cleaned_text)
        if pm.questions or pm.missing_answer_count:
            return pm

    # Split inline options like "* A) 1   B) 0   C) true   D) false"
    expanded_lines: list[str] = []
    for raw_line in cleaned_text.splitlines():
        line = raw_line.strip()
        if not line:
            expanded_lines.append("")
            continue
        if len(INLINE_OPT_SPLIT_CHECK_RE.findall(line)) >= 2 and not re.match(r"^\s*D\)\s*\d", line):
            pieces = INLINE_OPT_SPLIT_RE.split(line)
            if len(pieces) >= 2:
                expanded_lines.extend(p.strip() for p in pieces if p.strip())
                continue
        expanded_lines.append(line)

    lines, answer_key = _extract_trailing_answer_key(expanded_lines)

    result = ParseResult()
    q_num: Optional[int] = None
    q_lines: list[str] = []
    options: list[str] = []
    opt_letters: list[str] = []
    opt_is_upper: bool = False
    raw_lower_lines: list[str] = []  # preserved so Q11's "a. int main()" restores back into q_lines!
    correct_indices: list[int] = []
    answer_raw = ""
    explanation = ""

    def flush() -> None:
        nonlocal q_num, q_lines, options, opt_letters, opt_is_upper, raw_lower_lines
        nonlocal correct_indices, answer_raw, explanation
        if q_lines:
            _finalize_block(
                result, q_num, q_lines, options, opt_letters,
                correct_indices, answer_raw, explanation, answer_key,
            )
        q_num = None
        q_lines = []
        options = []
        opt_letters = []
        opt_is_upper = False
        raw_lower_lines = []
        correct_indices = []
        answer_raw = ""
        explanation = ""

    for line in lines:
        if not line:
            continue

        if SEPARATOR_RE.match(line) or QUESTION_DELIM_RE.match(line):
            flush()
            continue

        ans_match = ANSWER_LINE_RE.match(line)
        if ans_match and q_lines:
            answer_raw = ans_match.group(1).strip()
            continue

        exp_match = EXPLANATION_LINE_RE.match(line)
        if exp_match and q_lines:
            explanation = exp_match.group(1).strip()
            continue

        # Check uppercase option first (preferred; handles "*A)8", "B)Katta", "* A) 26")
        u_match = UPPER_OPTION_RE.match(line)
        if u_match and q_lines:
            # Guard against false match like "C++ ..." (no ')'/'.' after C) — regex already enforces punct.
            prefix_marker, letter, punct, opt_text = u_match.groups()
            letter = letter.upper()

            # If previously we had lowercase "a. ... b. ..." lines (like Q11 code ordering),
            # restore those lines back into the question text and start real options cleanly!
            if options and not opt_is_upper:
                q_lines.extend(raw_lower_lines)
                options = []
                opt_letters = []
                raw_lower_lines = []
                correct_indices = []

            cleaned_opt, is_correct = _clean_option_and_flag(prefix_marker, opt_text)
            if is_correct:
                correct_indices.append(len(options))
            options.append(cleaned_opt)
            opt_letters.append(letter)
            opt_is_upper = True
            continue

        # Check lowercase option ONLY if we haven't started uppercase options yet
        l_match = LOWER_OPTION_RE.match(line)
        if l_match and q_lines and not opt_is_upper:
            prefix_marker, letter, punct, opt_text = l_match.groups()
            letter_up = letter.upper()
            cleaned_opt, is_correct = _clean_option_and_flag(prefix_marker, opt_text)
            if is_correct:
                correct_indices.append(len(options))
            options.append(cleaned_opt)
            opt_letters.append(letter_up)
            raw_lower_lines.append(line)
            continue

        # Bare "+Option" / "#Option" lines inside a question
        if q_lines and not CODE_LINE_HINT_RE.search(line) and re.match(r"^[+#]\s+\S+", line):
            opt_text = line[1:].strip()
            correct_indices.append(len(options))
            options.append(opt_text)
            opt_letters.append(chr(ord("A") + len(options) - 1))
            opt_is_upper = True
            continue

        # Numbered question start
        q_start = _match_question_start(line, q_num, bool(options), q_lines)
        if q_start is not None:
            new_num, new_body = q_start
            if q_lines:
                flush()
            q_num = new_num
            q_lines = [new_body]
            continue

        # Continuation line
        if not q_lines:
            # Skip title / cover-page lines before Question 1
            continue
        if not options:
            q_lines.append(line)
        else:
            # Continuation of the last option (handles multi-line outputs like Q151, Q154, Q157!)
            options[-1] = f"{options[-1]}\n{line}".strip()

    flush()
    return result


def parse_extracted_content(extracted: dict[str, Any]) -> ParseResult:
    kind = extracted.get("kind")
    val = extracted.get("value")
    if kind == "json":
        return parse_json_questions(val)
    if kind == "rows":
        return parse_tabular_rows(val)
    return parse_text_questions(str(val or ""))
