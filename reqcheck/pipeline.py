"""Explicit, testable stages. Each stage degrades gracefully: failures are recorded as «не проверено»."""
from __future__ import annotations

import datetime as dt
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from reqcheck import __version__  # noqa: F401
from reqcheck.config import Settings, agent_version
from reqcheck.ingest import ingest, transcribe_pdf_with_llm
from reqcheck.checks import attach_fact_status, check_glossary, extract_facts, facts_sheet, split_glossary
from reqcheck.lint import run_lint
from reqcheck.lint.rules import find_empty_sections
from reqcheck.llm import CachedClient, LLMClient, make_client, make_second_client
from reqcheck.render import compute_verdict, markdown_to_docx, render_markdown
from reqcheck.render.score import quality_score
from reqcheck.review import fill_checklist, review_requirements, review_set, set_findings, suspicious
from reqcheck.schemas import (EmptySection, Finding, Passport, Report, Requirement, RunStats, SegmentationResult)
from reqcheck.segment import segment
from reqcheck.verify import assign_finding_ids, critic_pass, dedupe, verify_checklist, verify_quotes, verify_requirements
from reqcheck.verify.cross import cross_check

WORKERS = int(os.getenv("REQCHECK_WORKERS", "3"))  # parallel LLM stages; the shared RateLimiter still caps RPM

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
        log: Callable[[str], None] = lambda s: None, fast: bool = False,
        second_llm: Optional[LLMClient] = None, use_second: bool = True) -> Report:
    settings = settings or Settings.load()
    unchecked: list[str] = []
    fail = unchecked.append

    # 1. INGEST
    log("1/8 ingest…")
    doc = ingest(input_path)
    base = llm or make_client(settings, provider)
    client: LLMClient = CachedClient(base, settings.cache_dir, doc.raw_hash) if use_cache else base
    if second_llm is None and use_second and llm is None and base.model != "mock-offline":
        second_llm = make_second_client(settings)
    second = CachedClient(second_llm, settings.cache_dir, doc.raw_hash) if second_llm and use_cache else second_llm
    name1 = client.model
    name2 = "" if second is None else second.model if second.model != name1 else f"{second.model} (2)"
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
        fail(f"Нарезка на требования: {type(e).__name__}: {str(e)[:500]}")
        seg = SegmentationResult(requirements=[])
    reqs = seg.requirements
    unverified = verify_requirements(doc, reqs)  # segmentation quotes must exist in the source, like findings
    if unverified:
        log(f"   отброшено требований с невалидной цитатой: {len(unverified)}")
        reqs = [r for r in reqs if r.report_id not in set(unverified)]
    glossary, identifiers = split_glossary([g for g in seg.glossary if doc.locate(g.term)[0] >= 85])  # verified terms

    # 3. LINT + entity checks (deterministic)
    log("3/8 lint + проверки сущностей…")
    lint_findings = run_lint(doc) + check_glossary(doc, glossary)
    for f in lint_findings:
        f.found_by = ["код"]
    attach_req_ids(lint_findings, reqs)
    facts = extract_facts(doc)
    sheet = facts_sheet(facts)

    # 4–6. LLM reviews (independent → run in parallel; the rate limiter is shared and thread-safe)
    llm_findings: list[Finding] = []
    sr = None
    checklist = []
    to_review, skipped = (suspicious(reqs, lint_findings) if fast else (reqs, []))
    if skipped:
        log(f"   --fast: в LLM уходит {len(to_review)} из {len(reqs)} требований")
    log("4–6/8 LLM: требования · набор · чек-лист…")
    with ThreadPoolExecutor(max_workers=max(1, WORKERS)) as pool:
        fut_req = pool.submit(review_requirements, doc, to_review, client, fail, sheet) if to_review else None
        fut_set = pool.submit(review_set, doc, reqs, client)
        # the second reviewer gets the same material and never sees the first one's findings
        fut_req2 = pool.submit(review_requirements, doc, to_review, second, fail, sheet) if second and to_review else None
        fut_set2 = pool.submit(review_set, doc, reqs, second) if second else None
        fut_chk = pool.submit(fill_checklist, doc, client) if CHECKLIST_HINT.search(doc.plain_text()) else None
        if fut_req is not None:
            llm_findings += fut_req.result()
        elif not reqs:
            fail("Проверка требований (нет выделенных требований)")
        try:
            sr = fut_set.result()
            llm_findings += set_findings(sr)
        except Exception as e:
            fail(f"Проверка набора требований: {type(e).__name__}: {str(e)[:500]}")
        for f in llm_findings:
            f.found_by = [name1]
        findings2: list[Finding] = []
        if fut_req2 is not None:
            findings2 += fut_req2.result()
        if fut_set2 is not None:
            try:
                findings2 += set_findings(fut_set2.result())
            except Exception as e:
                fail(f"Проверка набора требований ({name2}): {type(e).__name__}: {str(e)[:500]}")
        for f in findings2:
            f.found_by = [name2]
        llm_findings += findings2
        if fut_chk is not None:
            try:
                checklist = fut_chk.result().rows
            except Exception as e:
                fail(f"Автозаполнение чек-листа: {type(e).__name__}: {str(e)[:500]}")

    # 7. VERIFY
    log("7/8 verify (quotes → dedupe → critic)…")
    verify_checklist(doc, checklist)
    merged = lint_findings + llm_findings
    kept, dropped = verify_quotes(doc, merged)
    kept = assign_finding_ids(dedupe(kept))
    if second is not None:  # the other model replaces the critic: nobody reviews its own findings
        kept = assign_finding_ids(cross_check(doc, kept, {name1: client, name2: second}, fail))
    elif use_critic:
        kept = critic_pass(doc, kept, client, fail)
        kept = assign_finding_ids(dedupe(kept))
    attach_req_ids(kept, reqs)

    # 8. RENDER
    log("8/8 render…")
    attach_fact_status(facts, kept)
    by_loc = {(f.rule, f.location): f.id for f in kept}
    empties = [EmptySection(title=ln.text.strip(), anchor=ln.anchor(), severity=sev, reason=reason, fix=fix,  # type: ignore[arg-type]
                            finding_id=by_loc.get(("L-EMPTY-SECTION", ln.anchor()), ""))
               for ln, sev, reason, fix, _ in find_empty_sections(doc)]
    quantities = [q for q in seg.quantities if doc.locate(q.quote)[0] >= 90]  # LLM entities: verified too
    stats = client.stats
    if second is not None:
        stats = RunStats(**{k: getattr(client.stats, k) + getattr(second.stats, k) for k in RunStats.model_fields})
    report = Report(
        passport=Passport(document=doc.name, date=dt.date.today().isoformat(),
                          model=f"{name1} + {name2}" if second else name1,
                          agent_version=agent_version(), doc_hash=doc.raw_hash),
        requirements=reqs, glossary=glossary, identifiers=[g.term for g in identifiers], quantities=quantities,
        empty_sections=empties, facts=facts,
        findings=kept, set_review=sr, checklist=checklist, unchecked=unchecked, stats=stats,
        unverified_requirements=unverified, llm_skipped=[r.report_id for r in skipped],
    )
    report.score = quality_score([f for f in kept if f.review != "disputed"], len(reqs))  # before the verdict: the verdict uses it
    report.verdict, report.verdict_reason = compute_verdict(report)
    md = render_markdown(report, mock=(client.model == "mock-offline"), dropped=len(dropped))
    out = Path(report_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    if write_json:
        import json
        data = report.model_dump(mode="json")
        data["findings_unified"] = [f.to_public() for f in kept]  # {type, severity, quote, location, reason, fix}
        out.with_suffix(".json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if write_docx:
        try:
            markdown_to_docx(md, out.with_suffix(".docx"))
        except Exception as e:  # DOCX is a convenience copy; never block the main report
            log(f"   DOCX не создан: {e}")
    return report
