from __future__ import annotations

import re

from reqcheck import prompts
from reqcheck.ingest.document import Document
from reqcheck.schemas import Requirement, SegmentationResult


def assign_ids(res: SegmentationResult) -> SegmentationResult:
    """Normalize report IDs to R-001.. in order; keep source IDs, drop duplicates of the same quote."""
    seen: set[str] = set()
    out: list[Requirement] = []
    for r in res.requirements:
        key = re.sub(r"\s+", " ", r.quote).strip().lower() + "|" + (r.source_id or "")
        if key in seen:
            continue
        seen.add(key)
        r.report_id = f"R-{len(out) + 1:03d}"
        if r.source_id is not None and not r.source_id.strip():
            r.source_id = None
        out.append(r)
    res.requirements = out
    return res


def segment(doc: Document, llm) -> SegmentationResult:
    prompt = "ДОКУМЕНТ (с якорями):\n\n" + doc.anchored_text() + "\n\nВыполни разрезание документа на атомарные требования."
    res = llm.generate(system=prompts.system("segment"), prompt=prompt, schema=SegmentationResult, tag="segment")
    return assign_ids(res)
