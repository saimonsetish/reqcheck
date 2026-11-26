"""Stage 7: anti-hallucination. Quote verification, dedupe, critic pass."""
from __future__ import annotations

import json
import re
from typing import Callable

from reqcheck import prompts
from reqcheck.ingest.document import Document
from reqcheck.schemas import CriticResult, Finding, SetFinding

THRESHOLD = 90.0
SEV_RANK = {"critical": 0, "major": 1, "minor": 2}


def verify_quotes(doc: Document, findings: list[Finding]) -> tuple[list[Finding], list[Finding]]:
    """Fuzzy-match each quote against the SourceMap. Repair the location, drop what can't be found."""
    kept, dropped = [], []
    for f in findings:
        score, anchor, matched = doc.locate(f.quote)
        f.match_score = round(score, 1)
        if score >= THRESHOLD:
            f.verified = True
            if anchor:
                f.location = anchor  # repair/standardize location from the SourceMap
            if score < 100 and matched:
                f.quote = matched.strip()  # normalized text actually found in the source
            kept.append(f)
        else:
            f.confidence = min(f.confidence, 0.3)
            dropped.append(f)
    return kept, dropped


def _line_no(loc: str) -> int:
    m = re.search(r"L(\d+)", loc)
    return int(m.group(1)) if m else -1


def dedupe(findings: list[Finding]) -> list[Finding]:
    """Merge near-duplicates by (location line, criterion); keep the highest severity, merge text."""
    groups: dict[tuple, Finding] = {}
    for f in findings:
        key = (_line_no(f.location), f.criterion if f.origin != "lint" else f.criterion)
        cur = groups.get(key)
        if cur is None:
            groups[key] = f
            continue
        if SEV_RANK[f.severity] < SEV_RANK[cur.severity]:
            cur.severity = f.severity
        if f.why and f.why not in cur.why and len(cur.why) < 700:
            cur.why = (cur.why + " " + f.why).strip()
        cur.fix = cur.fix or f.fix
        cur.rewrite = cur.rewrite or f.rewrite
        cur.req_ids = sorted(set(cur.req_ids) | set(f.req_ids))
        cur.confidence = min(0.95, max(cur.confidence, f.confidence) + 0.1)  # corroborated by 2 sources
        if f.origin != cur.origin and "lint" in (f.origin, cur.origin):
            cur.rule = cur.rule or f.rule
    return list(groups.values())


def assign_finding_ids(findings: list[Finding]) -> list[Finding]:
    findings.sort(key=lambda f: (SEV_RANK[f.severity], _line_no(f.location), f.criterion))
    for i, f in enumerate(findings, start=1):
        f.id = f"F-{i:03d}"
    return findings


def critic_pass(doc: Document, findings: list[Finding], llm, on_fail: Callable[[str], None]) -> list[Finding]:
    """Second LLM pass: remove false positives, recalibrate severity, recover missed critical defects."""
    if not findings:
        return findings
    listing = json.dumps(
        [{"finding_id": f.id, "criterion": f.criterion, "severity": f.severity, "location": f.location,
          "quote": f.quote, "why": f.why[:400]} for f in findings], ensure_ascii=False, indent=1)
    prompt = f"ДОКУМЕНТ (с якорями):\n\n{doc.anchored_text()}\n\nСПИСОК ЗАМЕЧАНИЙ ДЛЯ РЕЦЕНЗИИ:\n{listing}"
    try:
        res = llm.generate(system=prompts.system("critic"), prompt=prompt, schema=CriticResult, tag="critic")
    except Exception as e:
        on_fail(f"Критический проход (critic): {type(e).__name__}")
        return findings
    by_id = {f.id: f for f in findings}
    out: list[Finding] = []
    seen_ids = set()
    for v in res.verdicts:
        f = by_id.get(v.finding_id)
        if f is None:
            continue
        seen_ids.add(v.finding_id)
        if not v.keep:
            continue
        f.severity = v.severity
        f.confidence = max(0.0, min(1.0, v.confidence))
        out.append(f)
    out.extend(f for f in findings if f.id not in seen_ids)  # unreviewed findings stay
    missed = [Finding(origin="critic", scope="set", req_ids=m.related_ids, criterion=m.criterion,
                      severity=m.severity, quote=m.quote, location=m.anchor, why=m.why, fix=m.fix, confidence=0.6)
              for m in res.missed]
    missed, _ = verify_quotes(doc, missed)  # recall findings must pass the same quote check
    return out + missed
