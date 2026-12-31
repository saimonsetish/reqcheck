from __future__ import annotations

import json
from typing import Callable

from reqcheck import prompts
from reqcheck.ingest.document import Document
from reqcheck.schemas import (ChecklistResult, Finding, Requirement, ReqReviewBatch, SetReview)

import os
import re

BATCH = int(os.getenv("REQCHECK_BATCH", "20"))  # fewer, larger calls: free-tier quotas are low
# "sections": send only the sections of the batch + a facts sheet (default, ~3-5x fewer input tokens);
# "full": the whole document in every call (old behaviour, maximum context).
CONTEXT = os.getenv("REQCHECK_CONTEXT", "sections")


def _section_of(doc: Document, anchor: str) -> str | None:
    m = re.search(r"L(\d+)", anchor or "")
    ln = doc.line(int(m.group(1))) if m else None
    return ln.section if ln else None


def context_for(doc: Document, anchors: list[str], facts_sheet: str = "") -> str:
    """Relevant slice of the document for an LLM call: the sections the items live in, the table of contents
    (all headings) and a compact sheet of numeric facts from the whole document (cross-section consistency)."""
    if CONTEXT == "full":
        return doc.anchored_text()
    secs = {s for s in (_section_of(doc, a) for a in anchors) if s is not None}
    if not secs:
        return doc.anchored_text()
    text = doc.anchored_text(secs)
    if facts_sheet:
        text += "\n\nСПРАВКА: числа, диапазоны и временные правила из ВСЕГО документа (для проверки согласованности):\n" + facts_sheet
    return text


def suspicious(reqs: list[Requirement], lint: list[Finding]) -> tuple[list[Requirement], list[Requirement]]:
    """--fast triage: send to the LLM only requirements that lint already flagged or that carry numbers,
    conditions or modal verbs. The rest are listed in the report as "не проверено LLM" (never silently)."""
    flagged = {rid for f in lint for rid in f.req_ids}
    hot = re.compile(r"\d|если|когда|при\s|кроме|исключ|не\s+более|не\s+менее|до\s|после|должн|shall|must", re.I)
    picked, skipped = [], []
    for r in reqs:
        (picked if r.report_id in flagged or hot.search(r.quote) else skipped).append(r)
    return picked, skipped


def _batches(items: list, n: int):
    for i in range(0, len(items), n):
        yield items[i:i + n]


def review_requirements(doc: Document, reqs: list[Requirement], llm, on_fail: Callable[[str], None],
                        facts_sheet: str = "") -> list[Finding]:
    """Stage 4: per-requirement review in batches of BATCH; context = sections of the batch + facts sheet."""
    findings: list[Finding] = []
    by_id = {r.report_id: r for r in reqs}
    for b in _batches(reqs, BATCH):
        listing = json.dumps(
            [{"report_id": r.report_id, "source_id": r.source_id, "type": r.type, "anchor": r.anchor, "quote": r.quote}
             for r in b], ensure_ascii=False, indent=1)
        prompt = (f"ДОКУМЕНТ (с якорями):\n\n{context_for(doc, [r.anchor for r in b], facts_sheet)}\n\n"
                  f"ПАКЕТ ТРЕБОВАНИЙ ДЛЯ ПРОВЕРКИ ({len(b)} шт.):\n{listing}")
        try:
            res = llm.generate(system=prompts.system("review_requirements"), prompt=prompt,
                               schema=ReqReviewBatch, tag="review_requirements")
        except Exception as e:  # graceful degradation
            on_fail(f"Проверка требований {b[0].report_id}–{b[-1].report_id}: {type(e).__name__}: {str(e)[:500]}")
            continue
        for rv in res.reviews:
            req = by_id.get(rv.report_id)
            if req is None:
                continue
            for v in rv.verdicts:
                if v.verdict != "violation":
                    continue
                findings.append(Finding(
                    origin="req_review", scope="requirement", req_ids=[req.report_id], criterion=v.criterion,
                    severity=v.severity or "minor", quote=v.quote or req.quote, location=req.anchor,
                    why=v.why, fix=v.missing, rewrite=v.rewrite, confidence=0.7))
    return findings


def review_set(doc: Document, reqs: list[Requirement], llm) -> SetReview:
    listing = "\n".join(f"{r.report_id} ({r.source_id or '—'}, {r.type}) {r.anchor}: {r.quote}" for r in reqs)
    prompt = f"ДОКУМЕНТ (с якорями):\n\n{doc.anchored_text()}\n\nВЫДЕЛЕННЫЕ ТРЕБОВАНИЯ:\n{listing}"
    return llm.generate(system=prompts.system("review_set"), prompt=prompt, schema=SetReview, tag="review_set")


def set_findings(sr: SetReview) -> list[Finding]:
    return [Finding(origin="set_review", scope="set", req_ids=f.related_ids, criterion=f.criterion,
                    severity=f.severity, quote=f.quote, location=f.anchor, why=f.why, fix=f.fix, confidence=0.7)
            for f in sr.findings]


def fill_checklist(doc: Document, llm) -> ChecklistResult:
    prompt = f"ДОКУМЕНТ (с якорями):\n\n{doc.anchored_text()}\n\nЗаполни чек-лист «Ревью требований», если он есть в документе."
    return llm.generate(system=prompts.system("checklist"), prompt=prompt, schema=ChecklistResult, tag="checklist")
