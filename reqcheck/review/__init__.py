from __future__ import annotations

import json
from typing import Callable

from reqcheck import prompts
from reqcheck.ingest.document import Document
from reqcheck.schemas import (ChecklistResult, Finding, Requirement, ReqReviewBatch, SetReview)

BATCH = 10


def _batches(items: list, n: int):
    for i in range(0, len(items), n):
        yield items[i:i + n]


def review_requirements(doc: Document, reqs: list[Requirement], llm, on_fail: Callable[[str], None]) -> list[Finding]:
    """Stage 4: per-requirement review in batches of ~10 with the full document in context."""
    findings: list[Finding] = []
    by_id = {r.report_id: r for r in reqs}
    for b in _batches(reqs, BATCH):
        listing = json.dumps(
            [{"report_id": r.report_id, "source_id": r.source_id, "type": r.type, "anchor": r.anchor, "quote": r.quote}
             for r in b], ensure_ascii=False, indent=1)
        prompt = (f"ДОКУМЕНТ (с якорями):\n\n{doc.anchored_text()}\n\n"
                  f"ПАКЕТ ТРЕБОВАНИЙ ДЛЯ ПРОВЕРКИ ({len(b)} шт.):\n{listing}")
        try:
            res = llm.generate(system=prompts.system("review_requirements"), prompt=prompt,
                               schema=ReqReviewBatch, tag="review_requirements")
        except Exception as e:  # graceful degradation
            on_fail(f"Проверка требований {b[0].report_id}–{b[-1].report_id}: {type(e).__name__}")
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
