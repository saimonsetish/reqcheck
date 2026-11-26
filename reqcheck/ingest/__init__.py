from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional

from reqcheck.ingest.document import Document, Line, build_document, norm  # noqa: F401
from reqcheck.ingest.parsers import parse_docx, parse_pdf, parse_text

SUPPORTED = {".pdf", ".md", ".markdown", ".docx", ".txt"}


def ingest(path: str | Path) -> Document:
    """Convert PDF/MD/DOCX/TXT into a normalized Document with stable anchors."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Файл не найден: {p}")
    ext = p.suffix.lower()
    if ext not in SUPPORTED:
        raise ValueError(f"Неподдерживаемый формат {ext}. Поддерживаются: {', '.join(sorted(SUPPORTED))}")
    raw_hash = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    poor = False
    if ext in (".md", ".markdown", ".txt"):
        lines = parse_text(p.read_text(encoding="utf-8", errors="replace"))
        fmt = ext.lstrip(".")
    elif ext == ".docx":
        lines, fmt = parse_docx(p), "docx"
    else:
        lines, poor = parse_pdf(p)
        fmt = "pdf"
    return build_document(p.name, lines, raw_hash, fmt, poor_text=poor)


def transcribe_pdf_with_llm(path: str | Path, llm) -> Optional[Document]:
    """Fallback for scanned / poorly extracted PDFs: send the PDF natively to the model."""
    from pydantic import BaseModel

    class Transcript(BaseModel):
        markdown: str

    p = Path(path)
    try:
        res = llm.generate(
            system="Ты точно транскрибируешь документ в Markdown. Сохраняй заголовки, нумерацию разделов и таблицы. Ничего не добавляй и не пересказывай.",
            prompt="Транскрибируй приложенный PDF-документ в Markdown дословно.",
            schema=Transcript, tag="transcribe", pdf_bytes=p.read_bytes(),
        )
    except Exception:
        return None
    lines = parse_text(res.markdown)
    return build_document(p.name, lines, hashlib.sha256(p.read_bytes()).hexdigest()[:16], "pdf-native")
