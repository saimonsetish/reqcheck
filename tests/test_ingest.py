import pymupdf as fitz
import docx
import pytest

from reqcheck.ingest import ingest
from tests.conftest import SAMPLE


def test_md_anchors_and_sections():
    d = ingest(SAMPLE)
    anchors = [ln.anchor() for ln in d.lines if ln.text.strip()]
    assert "[§2 L11]" in anchors
    ln = next(l for l in d.lines if l.text.startswith("Ф-1."))
    assert ln.section == "2" and ln.no == 11


def test_md_tables_preserved():
    d = ingest(SAMPLE)
    assert any(l.text.startswith("| branchId |") for l in d.lines)


def test_txt(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("# 1. Цель\nСистема должна работать.\n", encoding="utf-8")
    d = ingest(p)
    assert d.lines[1].section == "1"


def test_docx_with_table(tmp_path):
    p = tmp_path / "a.docx"
    d = docx.Document()
    d.add_heading("1. Введение", level=1)
    d.add_paragraph("Система должна хранить данные.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Поле", "Тип"
    t.cell(1, 0).text, t.cell(1, 1).text = "id", "string"
    d.save(str(p))
    doc = ingest(p)
    assert any(l.text.startswith("| Поле | Тип |") for l in doc.lines)
    assert next(l for l in doc.lines if "хранить" in l.text).section == "1"


def test_pdf_text_and_headings(tmp_path):
    p = tmp_path / "a.pdf"
    pdf = fitz.open()
    page = pdf.new_page()
    text = "1. Цель\nСистема должна отправлять уведомление клиенту.\n" * 1
    page.insert_text((72, 72), "1. Goal", fontsize=14)
    page.insert_text((72, 100), "The system shall notify the customer.", fontsize=11)
    pdf.save(str(p))
    doc = ingest(p)
    assert doc.source_format == "pdf"
    assert any("shall notify" in l.text for l in doc.lines)
    assert doc.poor_text  # almost no text → triggers native fallback


def test_unsupported_and_missing(tmp_path):
    with pytest.raises(FileNotFoundError):
        ingest(tmp_path / "nope.md")
    p = tmp_path / "a.xyz"
    p.write_text("x")
    with pytest.raises(ValueError):
        ingest(p)
