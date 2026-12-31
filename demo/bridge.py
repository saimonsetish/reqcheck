"""What the browser demo calls. Same rules and quote check as the command-line tool, no LLM and no network."""
from __future__ import annotations

import json

from reqcheck.ingest.document import MISQUOTE, THRESHOLD, build_document
from reqcheck.ingest.parsers import parse_text
from reqcheck.lint import run_lint
from reqcheck.verify import assign_finding_ids, dedupe, verify_quotes

MAX_CHARS = 60_000


def _doc(text: str):
    return build_document("demo.md", parse_text(text), "", "md")


def _line(location: str) -> int:
    return int(location.rsplit("L", 1)[1].rstrip("]"))


def review(text: str) -> str:
    if not text.strip():
        return json.dumps({"error": "Вставьте текст ТЗ: проверять пока нечего."}, ensure_ascii=False)
    if len(text) > MAX_CHARS:
        return json.dumps({"error": f"Текст длиннее {MAX_CHARS} знаков. Для больших документов используйте reqcheck "
                                    "на своём компьютере."}, ensure_ascii=False)
    doc = _doc(text)
    kept, _ = verify_quotes(doc, run_lint(doc))
    kept = assign_finding_ids(dedupe(kept))
    return json.dumps({"findings": [{"id": f.id, "severity": f.severity, "type": f.category, "line": _line(f.location),
                                     "quote": f.quote, "why": f.why, "fix": f.fix, "rule": f.rule} for f in kept]},
                      ensure_ascii=False)


def check_quote(text: str, quote: str) -> str:
    if not quote.strip() or not text.strip():
        return json.dumps({"status": "empty"})
    score, anchor, matched = _doc(text).locate(quote, strict=True)
    status = "found" if score >= THRESHOLD else "misquote" if score == MISQUOTE else "missing"
    shown = matched if status != "missing" else ""
    return json.dumps({"status": status, "source": shown, "line": _line(anchor) if anchor and shown else 0}, ensure_ascii=False)
