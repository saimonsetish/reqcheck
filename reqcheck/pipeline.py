"""Explicit, testable stages. Each stage degrades gracefully: failures are recorded as «не проверено»."""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Callable, Optional

from reqcheck import __version__  # noqa: F401
from reqcheck.config import Settings, agent_version
from reqcheck.ingest import ingest, transcribe_pdf_with_llm
from reqcheck.lint import run_lint
from reqcheck.llm import CachedClient, LLMClient, make_client
from reqcheck.render import compute_verdict, markdown_to_docx, render_markdown
from reqcheck.review import fill_checklist, review_requirements, review_set, set_findings
from reqcheck.schemas import Finding, Passport, Report, Requirement, SegmentationResult
from reqcheck.segment import segment
from reqcheck.verify import assign_finding_ids, critic_pass, dedupe, verify_quotes

CHECKLIST_HINT = re.compile(r"ревью\s+требований|чек-?лист", re.I)


def _line_of(anchor: str) -> int:
    m = re.search(r"L(\d+)", anchor or "")
    return int(m.group(1)) if m else -1


def attach_req_ids(findings: list[Finding], reqs: list[Requirement]) -> None:
    """Link line-level (lint) findings to the requirement(s) that live on the same source line."""
    by_line: dict[int, list[str]] = {}
    for r in reqs:
        by_line.setdefault(_line_of(r.anchor), []).append(r.report_id)
    for f in findings:
        if f.origin == "lint" and not f.req_ids:
            ids = by_line.get(_line_of(f.location))
            if ids:
                f.req_ids = ids[:1]
                f.scope = "requirement"


def run(input_path: str | Path, report_path: str | Path, settings: Optional[Settings] = None,
        provider: Optional[str] = None, use_critic: bool = True, use_cache: bool = True,
        write_docx: bool = True, write_json: bool = True, llm: Optional[LLMClient] = None,
        log: Callable[[str], None] = lambda s: None) -> Report:
    settings = settings or Settings.load()
    unchecked: list[str] = []
    fail = unchecked.append

    # 1. INGEST
    log("1/8 ingest…")
    doc = ingest(input_path)
    base = llm or make_client(settings, provider)
    client: LLMClient = CachedClient(base, settings.cache_dir, doc.raw_hash) if use_cache else base
    if doc.source_format == "pdf" and doc.poor_text and base.model != "mock-offline":
        log("   PDF: слабое извлечение текста → транскрибация через модель")
        native = transcribe_pdf_with_llm(input_path, client)
        if native is not None:
            doc = native
        else:
            fail("Извлечение текста из PDF (транскрибация не удалась)")

    # 2. SEGMENT
    log("2/8 segment…")
    try:
        seg = segment(doc, client)
    except Exception as e:
        fail(f"Нарезка на требования: {type(e).__name__}")
        seg = SegmentationResult(requirements=[])
    reqs = seg.requirements

    # 3. LINT
    log("3/8 lint…")
    lint_findings = run_lint(doc)
    attach_req_ids(lint_findings, reqs)

    # 4–6. LLM reviews
    llm_findings: list[Finding] = []
    sr = None
    checklist = []
    if reqs:
        log("4/8 per-requirement review…")
        llm_findings += review_requirements(doc, reqs, client, fail)
    else:
        fail("Проверка требований (нет выделенных требований)")
    log("5/8 set-level review…")
    try:
        sr = review_set(doc, reqs, client)
        llm_findings += set_findings(sr)
    except Exception as e:
        fail(f"Проверка набора требований: {type(e).__name__}")
    if CHECKLIST_HINT.search(doc.plain_text()):
        log("6/8 checklist autofill…")
        try:
            checklist = fill_checklist(doc, client).rows
        except Exception as e:
            fail(f"Автозаполнение чек-листа: {type(e).__name__}")
    else:
        log("6/8 checklist: в документе не найден, пропуск")

    # 7. VERIFY
    log("7/8 verify (quotes → dedupe → critic)…")
    merged = lint_findings + llm_findings
    kept, dropped = verify_quotes(doc, merged)
    kept = assign_finding_ids(dedupe(kept))
    if use_critic:
        kept = critic_pass(doc, kept, client, fail)
        kept = assign_finding_ids(dedupe(kept))
    attach_req_ids(kept, reqs)

    # 8. RENDER
    log("8/8 render…")
    report = Report(
        passport=Passport(document=doc.name, date=dt.date.today().isoformat(), model=client.model,
                          agent_version=agent_version(), doc_hash=doc.raw_hash),
        requirements=reqs, glossary=seg.glossary, quantities=seg.quantities, empty_sections=seg.empty_sections,
        findings=kept, set_review=sr, checklist=checklist, unchecked=unchecked, stats=client.stats,
    )
    report.verdict, report.verdict_reason = compute_verdict(report)
    md = render_markdown(report, mock=(client.model == "mock-offline"), dropped=len(dropped))
    out = Path(report_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    if write_json:
        out.with_suffix(".json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    if write_docx:
        try:
            markdown_to_docx(md, out.with_suffix(".docx"))
        except Exception as e:  # DOCX is a convenience copy; never block the main report
            log(f"   DOCX не создан: {e}")
    return report
