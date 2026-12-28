from __future__ import annotations

import base64
import io
import json
import logging
import mimetypes
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

from config import Config

logger = logging.getLogger(__name__)

# Register HEIC/HEIF opener for Pillow if available
try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:
    pass


@dataclass
class AIParseResponse:
    ok: bool
    questions: list[dict[str, Any]] = field(default_factory=list)
    missing_answers: bool = False
    unreadable: bool = False
    message: str = ""


SYSTEM_PROMPT = """Sen test va viktorina savollarini fayl yoki rasmdan aniq ajratib oluvchi yordamchisan.
QAT'IY QOIDALAR:
1. Berilgan fayl yoki rasmdagi barcha test savollarini, variantlarini va ko'rsatilgan to'g'ri javoblarini ajratib ol.
2. O'ZINGDAN javob o'ylab topma! Agar rasmdagi yoki fayldagi savollarda to'g'ri javob ko'rsatilmagan bo'lsa, "missing_answers": true qilib qaytar.
3. Agar rasm xira, qorong'i, juda kichik yoki o'qib bo'lmasa (tushunarsiz bo'lsa), "unreadable": true qilib qaytar.
4. Har bir savol uchun:
   - "text": savol matni (raqamini olib tashla)
   - "options": variantlar ro'yxati (A), B) kabi prefikslarni olib tashla, kamida 2 ta variant)
   - "correct_indices": to'g'ri javob(lar)ning 0-based indeks ro'yxati (masalan A=0, B=1, C=2, D=3)
   - "explanation": agar faylda izoh/tushuntirish bo'lsa yoz, bo'lmasa ""
5. Faqat va faqat toza JSON qaytar (hech qanday markdown, izoh yoki ortiqcha so'zsiz):
{
  "unreadable": false,
  "missing_answers": false,
  "message": "",
  "questions": [
    {
      "text": "...",
      "options": ["...", "...", "...", "..."],
      "correct_indices": [0],
      "explanation": ""
    }
  ]
}
"""


def guess_mime(filename: str, fallback: str = "application/octet-stream") -> str:
    ext_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".jfif": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
        ".heic": "image/heic",
        ".heif": "image/heif",
        ".avif": "image/avif",
        ".pdf": "application/pdf",
        ".txt": "text/plain",
        ".csv": "text/csv",
        ".json": "application/json",
    }
    lower = (filename or "").lower()
    for ext, mime in ext_map.items():
        if lower.endswith(ext):
            return mime
    guessed, _ = mimetypes.guess_type(filename or "")
    return guessed or fallback


def convert_image_to_png_bytes(data: bytes) -> bytes:
    """Convert any supported image format (HEIC, BMP, TIFF, WebP, etc.) into PNG bytes."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()


def local_ocr_image(data: bytes) -> tuple[bool, str]:
    """Local Tesseract OCR fallback if GEMINI_API_KEY is not configured."""
    try:
        from PIL import Image
        import pytesseract
    except ImportError:
        return False, "pytesseract o'rnatilmagan"

    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            # Try uzb+rus+eng if available, else eng
            try:
                text = pytesseract.image_to_string(img, lang="uzb+rus+eng")
            except pytesseract.TesseractError:
                text = pytesseract.image_to_string(img)
        return True, (text or "").strip()
    except Exception as exc:
        logger.warning("Local OCR failed: %s", exc)
        return False, str(exc)


def _strip_code_fences(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    return raw


def _validate_ai_questions(raw_questions: Any) -> list[dict[str, Any]]:
    valid: list[dict[str, Any]] = []
    if not isinstance(raw_questions, list):
        return valid
    for item in raw_questions:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        opts = [str(o).strip() for o in (item.get("options") or []) if str(o).strip()]
        ci_raw = item.get("correct_indices") or []
        ci = [int(i) for i in ci_raw if isinstance(i, int) and 0 <= i < len(opts)]
        if not text or len(opts) < 2 or not ci:
            continue
        valid.append(
            {
                "text": text,
                "options": opts,
                "correct_indices": sorted(set(ci)),
                "explanation": str(item.get("explanation") or "").strip(),
            }
        )
    return valid


async def parse_with_gemini(
    config: Config,
    filename: str,
    data: Optional[bytes] = None,
    text_content: Optional[str] = None,
    mime_type: Optional[str] = None,
) -> AIParseResponse:
    """Use Google Gemini REST API to extract structured quiz questions from images, PDFs, or raw text."""
    if not config.gemini_api_key:
        return AIParseResponse(
            ok=False,
            message="GEMINI_API_KEY sozlanmagan.",
        )

    parts: list[dict[str, Any]] = [{"text": SYSTEM_PROMPT}]

    if text_content:
        parts.append({"text": f"Fayl nomi: {filename}\nMatn:\n{text_content[:180000]}"})
    elif data is not None:
        resolved_mime = mime_type or guess_mime(filename)
        payload_bytes = data
        # Convert exotic image formats so Gemini always accepts them cleanly
        if resolved_mime.startswith("image/") and resolved_mime not in (
            "image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"
        ):
            try:
                payload_bytes = convert_image_to_png_bytes(data)
                resolved_mime = "image/png"
            except Exception as exc:
                return AIParseResponse(ok=False, unreadable=True, message=f"Rasmni ochib bo'lmadi: {exc}")

        parts.append(
            {
                "inline_data": {
                    "mime_type": resolved_mime,
                    "data": base64.b64encode(payload_bytes).decode("ascii"),
                }
            }
        )
        parts.append({"text": f"Fayl nomi: {filename}. Undagi barcha savol va to'g'ri javoblarni ajratib ol."})
    else:
        return AIParseResponse(ok=False, message="Ma'lumot berilmadi.")

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{config.gemini_model}:generateContent?key={config.gemini_api_key}"
    )
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }

    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(url, json=body)
        if resp.status_code != 200:
            logger.error("Gemini HTTP %s: %s", resp.status_code, resp.text[:400])
            return AIParseResponse(
                ok=False,
                message=f"AI xizmati xatosi (HTTP {resp.status_code}).",
            )
        payload = resp.json()
        candidates = payload.get("candidates") or []
        if not candidates:
            return AIParseResponse(ok=False, message="AI javob qaytarmadi.")
        content_parts = candidates[0].get("content", {}).get("parts") or []
        raw_text = "".join(p.get("text", "") for p in content_parts)
        parsed = json.loads(_strip_code_fences(raw_text))
    except Exception as exc:
        logger.exception("Gemini parsing failed")
        return AIParseResponse(ok=False, message=f"AI tahlil xatosi: {exc}")

    if parsed.get("unreadable"):
        return AIParseResponse(
            ok=False,
            unreadable=True,
            message=parsed.get("message") or "Rasm/fayl matni tushunarsiz yoki xira.",
        )

    valid = _validate_ai_questions(parsed.get("questions"))
    if parsed.get("missing_answers") and not valid:
        return AIParseResponse(
            ok=False,
            missing_answers=True,
            message=parsed.get("message") or "Faylda to'g'ri javoblar ko'rsatilmagan.",
        )

    if not valid:
        return AIParseResponse(
            ok=False,
            missing_answers=bool(parsed.get("missing_answers")),
            message=parsed.get("message") or "Savollar va to'g'ri javoblar topilmadi.",
        )

    return AIParseResponse(
        ok=True,
        questions=valid,
        missing_answers=bool(parsed.get("missing_answers")),
        message=str(parsed.get("message") or ""),
    )
