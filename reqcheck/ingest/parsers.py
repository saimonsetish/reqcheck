from __future__ import annotations

import re
from pathlib import Path

TextLine = tuple[str, bool, int]  # text, is_heading, level

_MD_H = re.compile(r"^(#{1,6})\s+(.*)$")
_NUM_H = re.compile(r"^(\d+(?:\.\d+)*)[.)]?\s+[A-ZА-ЯЁ\"«]")


def parse_text(raw: str) -> list[TextLine]:
    out: list[TextLine] = []
    for line in raw.splitlines():
        m = _MD_H.match(line)
        if m:
            out.append((m.group(2).strip(), True, len(m.group(1))))
        else:
            out.append((line.rstrip(), False, 0))
    return out


def _md_table(rows: list[list[str]]) -> list[str]:
    rows = [[(c or "").replace("\n", " ").strip() for c in r] for r in rows if any((c or "").strip() for c in r)]
    if not rows:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return out


def parse_docx(path: Path) -> list[TextLine]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = docx.Document(str(path))
    out: list[TextLine] = []
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            text = p.text.strip()
            if not text:
                out.append(("", False, 0))
                continue
            style = (p.style.name or "").lower() if p.style is not None else ""
            m = re.search(r"(heading|заголовок)\s*(\d)", style)
            if m:
                out.append((text, True, int(m.group(2))))
            else:
                if style.startswith("list"):
                    text = "- " + text
                out.append((text, False, 0))
        elif tag == "tbl":
            t = Table(child, d)
            rows = [[c.text for c in r.cells] for r in t.rows]
            out.extend((ln, False, 0) for ln in _md_table(rows))
            out.append(("", False, 0))
    return out


def parse_pdf(path: Path) -> tuple[list[TextLine], bool]:
    """PyMuPDF text + pdfplumber tables. Returns (lines, poor_text)."""
    import pymupdf as fitz

    doc = fitz.open(str(path))
    tables_by_page: dict[int, list[tuple[tuple, list[list[str]]]]] = {}
    try:
        import pdfplumber

        with pdfplumber.open(str(path)) as pl:
            for pno, page in enumerate(pl.pages):
                found = []
                for t in page.find_tables():
                    found.append((t.bbox, t.extract()))
                if found:
                    tables_by_page[pno] = found
    except Exception:
        tables_by_page = {}

    out: list[TextLine] = []
    total_chars = 0
    for pno, page in enumerate(doc):
        items: list[tuple[float, str, object]] = []
        tbls = tables_by_page.get(pno, [])
        for b in page.get_text("blocks"):
            x0, y0, x1, y1, text = b[0], b[1], b[2], b[3], b[4]
            if b[6] != 0 or not text.strip():
                continue
            inside = any(x0 >= tb[0] - 2 and x1 <= tb[2] + 2 and y0 >= tb[1] - 2 and y1 <= tb[3] + 2
                         for tb, _ in tbls)
            if not inside:
                items.append((y0, "text", text))
        for tb, rows in tbls:
            items.append((tb[1], "table", rows))
        items.sort(key=lambda it: it[0])
        for _, kind, payload in items:
            if kind == "text":
                for ln in str(payload).splitlines():
                    ln = ln.strip()
                    if not ln:
                        continue
                    total_chars += len(ln)
                    is_h = bool(_NUM_H.match(ln)) and len(ln) < 90 and not ln.endswith(".")
                    level = ln.split(" ")[0].count(".") + 1 if is_h else 0
                    out.append((ln, is_h, level))
            else:
                out.extend((ln, False, 0) for ln in _md_table(payload))  # type: ignore[arg-type]
                out.append(("", False, 0))
    pages = max(len(doc), 1)
    return out, (total_chars / pages) < 200
