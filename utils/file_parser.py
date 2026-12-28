from __future__ import annotations

import csv
import io
import json
import os
import re
from typing import Any, Optional

import chardet

IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".heic",
    ".heif",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
    ".jfif",
    ".avif",
}

DOC_EXTENSIONS = {
    ".txt",
    ".md",
    ".pdf",
    ".docx",
    ".doc",
    ".xlsx",
    ".xls",
    ".csv",
    ".tsv",
    ".json",
    ".pptx",
    ".odt",
    ".rtf",
    ".html",
    ".htm",
    ".xml",
}


def get_extension(filename: str) -> str:
    return os.path.splitext(filename or "")[1].lower()


def is_image_file(filename: str, mime_type: Optional[str] = None) -> bool:
    if mime_type and mime_type.startswith("image/"):
        return True
    return get_extension(filename) in IMAGE_EXTENSIONS


def decode_bytes(data: bytes) -> str:
    """Decode raw bytes safely across UTF-8, Windows-1251 (Cyrillic), CP1252, etc."""
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    detected = chardet.detect(data)
    enc = detected.get("encoding") or "latin-1"
    try:
        return data.decode(enc, errors="replace")
    except LookupError:
        return data.decode("latin-1", errors="replace")


def extract_json_data(data: bytes) -> Optional[Any]:
    try:
        return json.loads(decode_bytes(data))
    except (ValueError, TypeError):
        return None


def extract_csv_rows(data: bytes, delimiter: Optional[str] = None) -> list[list[str]]:
    text = decode_bytes(data)
    if delimiter is None:
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    return [[cell.strip() for cell in row] for row in reader if any(cell.strip() for cell in row)]


def extract_xlsx_rows(data: bytes) -> list[list[str]]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    rows: list[list[str]] = []
    try:
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v).strip() for v in row]
                if any(vals):
                    rows.append(vals)
    finally:
        wb.close()
    return rows


def extract_xls_rows(data: bytes) -> list[list[str]]:
    import xlrd

    wb = xlrd.open_workbook(file_contents=data)
    rows: list[list[str]] = []
    for sheet in wb.sheets():
        for r in range(sheet.nrows):
            vals = [str(sheet.cell_value(r, c)).strip() for c in range(sheet.ncols)]
            if any(vals):
                rows.append(vals)
    return rows


def extract_pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    parts: list[str] = []
    for page in reader.pages:
        txt = page.extract_text() or ""
        if txt.strip():
            parts.append(txt)
    return "\n\n".join(parts)


def extract_docx_text(data: bytes) -> str:
    from docx import Document

    doc = Document(io.BytesIO(data))
    parts: list[str] = []
    for p in doc.paragraphs:
        if p.text.strip():
            parts.append(p.text.strip())
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def extract_doc_text_fallback(data: bytes) -> str:
    """Best-effort extraction for legacy binary .doc files without LibreOffice.

    For full fidelity on legacy .doc files, AI parsing (Gemini) or LibreOffice conversion is recommended.
    """
    # Try UTF-16LE readable runs first (common inside OLE .doc streams)
    utf16_chunks = re.findall(rb"(?:[\x20-\x7e\x0a\x0d\t]\x00){4,}", data)
    if utf16_chunks:
        text = "\n".join(chunk.decode("utf-16le", errors="ignore") for chunk in utf16_chunks)
        if len(text.strip()) > 50:
            return text
    # Fallback to plain ASCII/Cyrillic runs
    ascii_chunks = re.findall(rb"[\x20-\x7e\xc0-\xff\r\n\t]{6,}", data)
    return "\n".join(chunk.decode("cp1251", errors="ignore") for chunk in ascii_chunks)


def extract_pptx_text(data: bytes) -> str:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    parts: list[str] = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                txt = shape.text_frame.text.strip()
                if txt:
                    parts.append(txt)
            if shape.has_table:
                for row in shape.table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        parts.append(" | ".join(cells))
    return "\n\n".join(parts)


def extract_odt_text(data: bytes) -> str:
    from odf import text as odf_text
    from odf import teletype
    from odf.opendocument import load as odf_load

    doc = odf_load(io.BytesIO(data))
    parts: list[str] = []
    for p in doc.getElementsByType(odf_text.P):
        txt = teletype.extractText(p).strip()
        if txt:
            parts.append(txt)
    return "\n".join(parts)


def extract_rtf_text(data: bytes) -> str:
    from striprtf.striprtf import rtf_to_text

    return rtf_to_text(decode_bytes(data))


def extract_html_text(data: bytes) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(decode_bytes(data), "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return soup.get_text("\n")


def extract_content(filename: str, data: bytes) -> dict[str, Any]:
    """Extract structured rows/json or plain text from almost any document format.

    Returns a dict with keys:
      - kind: 'json' | 'rows' | 'text'
      - value: parsed json object, list[list[str]], or str
      - warning: optional warning string
    """
    ext = get_extension(filename)

    try:
        if ext == ".json":
            parsed = extract_json_data(data)
            if parsed is not None:
                return {"kind": "json", "value": parsed, "warning": ""}

        if ext in (".csv", ".tsv"):
            delim = "\t" if ext == ".tsv" else None
            return {"kind": "rows", "value": extract_csv_rows(data, delim), "warning": ""}

        if ext == ".xlsx":
            return {"kind": "rows", "value": extract_xlsx_rows(data), "warning": ""}

        if ext == ".xls":
            return {"kind": "rows", "value": extract_xls_rows(data), "warning": ""}

        if ext == ".pdf":
            return {"kind": "text", "value": extract_pdf_text(data), "warning": ""}

        if ext == ".docx":
            return {"kind": "text", "value": extract_docx_text(data), "warning": ""}

        if ext == ".doc":
            return {
                "kind": "text",
                "value": extract_doc_text_fallback(data),
                "warning": "Eski .doc formati — natija to'liq chiqmasa, .docx ga o'girib yoki GEMINI_API_KEY bilan yuboring.",
            }

        if ext == ".pptx":
            return {"kind": "text", "value": extract_pptx_text(data), "warning": ""}

        if ext == ".odt":
            return {"kind": "text", "value": extract_odt_text(data), "warning": ""}

        if ext == ".rtf":
            return {"kind": "text", "value": extract_rtf_text(data), "warning": ""}

        if ext in (".html", ".htm", ".xml"):
            return {"kind": "text", "value": extract_html_text(data), "warning": ""}

        # Fallback: try decoding any unknown file extension as plain text
        return {"kind": "text", "value": decode_bytes(data), "warning": ""}
    except Exception as exc:
        ext_label = ext or "noma'lum"
        return {
            "kind": "text",
            "value": "",
            "warning": f"Faylni o'qishda xatolik ({ext_label}): {exc}",
        }
