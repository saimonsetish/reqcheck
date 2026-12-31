"""Two independent reviewers check each other.

Both models review the document without seeing each other's findings. What only one of them found is then handed to
the other, whose job is to refute it. Nothing is deleted by a vote: a rare but real defect is often seen by one model
only. A refutation has to follow the same rule as a finding: no valid quote from the document, no refutation.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from reqcheck import prompts
from reqcheck.ingest.document import THRESHOLD, Document
from reqcheck.llm.base import LLMClient
from reqcheck.schemas import CrossResult, Finding

SEV_RANK = {"critical": 0, "major": 1, "minor": 2}


def _listing(findings: list[Finding]) -> str:
    return json.dumps([{"finding_id": f.id, "criterion": f.criterion, "severity": f.severity, "location": f.location,
                        "quote": f.quote, "why": f.why[:400]} for f in findings], ensure_ascii=False, indent=1)


def _merge(into: Finding, dup: Finding) -> None:
    into.found_by = sorted(set(into.found_by) | set(dup.found_by))
    into.req_ids = sorted(set(into.req_ids) | set(dup.req_ids))
    if SEV_RANK[dup.severity] < SEV_RANK[into.severity]:
        into.severity = dup.severity
    into.fix = into.fix or dup.fix
    into.rewrite = into.rewrite or dup.rewrite


def mark_agreement(findings: list[Finding]) -> None:
    """Found by both models, or by the rules and a model: independent sources agree."""
    for f in findings:
        if len(f.found_by) > 1:
            f.review = "confirmed"
            f.confidence = max(f.confidence, 0.95)


def cross_check(doc: Document, findings: list[Finding], reviewers: dict[str, LLMClient],
                on_fail: Callable[[str], None]) -> list[Finding]:
    """`reviewers`: name -> client, the names are the ones used in Finding.found_by."""
    mark_agreement(findings)

    def ask(name: str, client: LLMClient):
        foreign = [f for f in findings if len(f.found_by) == 1 and f.found_by[0] in reviewers and f.found_by[0] != name]
        if not foreign:
            return []
        own = [f for f in findings if f not in foreign]
        prompt = (f"ДОКУМЕНТ (с якорями):\n\n{doc.anchored_text()}\n\nПРОВЕРИТЬ:\n{_listing(foreign)}\n\n"
                  f"ОСТАЛЬНЫЕ ЗАМЕЧАНИЯ (только для поиска дубликатов):\n{_listing(own)}")
        try:
            res = client.generate(system=prompts.system("crosscheck"), prompt=prompt, schema=CrossResult, tag="crosscheck")
        except Exception as e:
            on_fail(f"Перекрёстная проверка ({name}): {type(e).__name__}: {str(e)[:500]}")
            return []
        allowed = {f.id for f in foreign}
        return [v for v in res.verdicts if v.finding_id in allowed]

    with ThreadPoolExecutor(max_workers=max(1, len(reviewers))) as pool:
        verdicts = [v for vs in pool.map(lambda kv: ask(*kv), reviewers.items()) for v in vs]

    by_id = {f.id: f for f in findings}
    merged: set[str] = set()
    for v in verdicts:
        f = by_id[v.finding_id]
        if v.verdict == "confirmed":
            f.review, f.confidence = "confirmed", max(f.confidence, 0.85)
        elif v.verdict == "refuted":
            score, anchor, quote = doc.locate(v.counter_quote, strict=True)
            if score >= THRESHOLD:
                f.review, f.confidence = "disputed", min(f.confidence, 0.3)
                f.objection = f"{v.reason.strip()} («{quote}» {anchor})"
    for v in verdicts:
        f, target = by_id[v.finding_id], by_id.get(v.duplicate_of)
        # the pair may name each other as duplicates: only the first one is folded
        if target is None or target is f or v.verdict == "refuted" or {f.id, target.id} & merged:
            continue
        _merge(target, f)
        merged.add(f.id)
    out = [f for f in findings if f.id not in merged]
    mark_agreement([f for f in out if f.review != "disputed"])
    for f in out:
        if not f.review and f.found_by[0] in reviewers:
            f.review = "single"
    return out
