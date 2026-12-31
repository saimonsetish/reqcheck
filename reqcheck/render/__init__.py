"""Stage 8: render the report from structured data via Jinja2 so all sections are always present."""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from reqcheck.config import TEMPLATES_DIR
from reqcheck.schemas import REQ_CRITERIA, Finding, Report

SEV_ICON = {"critical": "🔴", "major": "🟠", "minor": "🟡"}
SEV_RU = {"critical": "критично", "major": "существенно", "minor": "незначительно"}
SEV_RANK = {"critical": 0, "major": 1, "minor": 2}
CRIT_RU = {
    "necessary": "необходимость", "appropriate": "уместность (без реализации)", "unambiguous": "однозначность",
    "complete": "полнота", "singular": "атомарность", "feasible": "реализуемость", "verifiable": "проверяемость",
    "correct": "корректность", "conforming": "соответствие стандарту", "consistent": "согласованность",
    "traceable": "прослеживаемость", "ranked": "приоритизация", "comprehensible": "понятность",
    "able_to_be_validated": "валидируемость",
}
CRIT_SHORT = {
    "necessary": "Необх.", "appropriate": "Умест.", "unambiguous": "Однозн.", "complete": "Полн.",
    "singular": "Атом.", "feasible": "Реализ.", "verifiable": "Провер.", "correct": "Корр.",
    "conforming": "Соотв.", "consistent": "Согл.", "traceable": "Прослеж.", "ranked": "Приор.",
}
OWNER_RU = {"business": "Бизнес", "architecture": "Архитектура", "security": "Безопасность", "qa": "QA"}
CRITICAL_GROUPS = [
    ("Непроверяемые (verifiable/unambiguous)", {"verifiable", "unambiguous"}),
    ("Противоречивые (consistent)", {"consistent"}),
    ("Неполные (complete)", {"complete"}),
    ("Прочие критичные", None),
]


def compute_verdict(report: Report) -> tuple[str, str]:
    agreed = [f for f in report.findings if f.review != "disputed"]  # a disputed finding is shown but does not decide
    crit = [f for f in agreed if f.severity == "critical"]
    major = [f for f in agreed if f.severity == "major"]
    contr = [f for f in crit if f.criterion == "consistent"]
    if not report.requirements:
        return "NO-GO", "Требования не были выделены из документа; оценить готовность к разработке невозможно. Повторите запуск (см. «Не проверено»)."
    tail = " Часть проверок не выполнена (см. «Не проверено»), вердикт предварительный." if report.unchecked else ""
    sc = report.score.total if report.score.formula else 100  # score not computed (old callers) → ignore it
    if contr or len(crit) >= 3 or sc < 40:
        why = (f"Выявлено критичных дефектов: {len(crit)} (из них противоречий: {len(contr)}), существенных: {len(major)}; "
               f"индекс качества {sc}/100. "
               "Начинать разработку и тестирование нельзя: сначала нужно устранить критичные дефекты из списка «Топ-5».")
        return "NO-GO", "**Разработка: нет. Тестирование: нет.** " + why + tail
    if crit or len(major) >= 5 or sc < 75:
        return "GO WITH CONDITIONS", ("**Разработка: частично (только по требованиям без критичных замечаний). Тестирование: после закрытия «Топ-5».** " + f"Критичных: {len(crit)}, существенных: {len(major)}. Разработку можно начинать только по "
                                      "требованиям без критичных замечаний; перед тестированием закрыть пункты «Топ-5».") + tail
    return "GO", ("**Разработка: да. Тестирование: да.** " + f"Критичных дефектов нет, существенных: {len(major)}. Разработку и тестирование начинать можно; "
                  "замечания минимальной критичности исправлять в рабочем порядке.") + tail


def _cell(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).replace("|", "\\|").strip()


def _oneline(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _trail(f: Finding) -> str:
    """Who found it and what the other model said. Empty in single-model runs."""
    if not f.review:
        return ""
    note = {"confirmed": "подтверждено", "disputed": "спорно", "single": "вторая модель не подтвердила"}[f.review]
    return f"; нашли: {', '.join(f.found_by)}; {note}"


def _trunc(s, n: int) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def render_markdown(report: Report, mock: bool = False, dropped: int = 0) -> str:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), trim_blocks=False, lstrip_blocks=False,
                      keep_trailing_newline=True)
    env.filters.update(cell=_cell, oneline=_oneline, trunc=_trunc, trail=_trail)
    tpl = env.get_template("report.md.j2")

    findings = report.findings
    by_req: dict[str, list[Finding]] = defaultdict(list)
    for f in findings:
        if f.scope == "requirement" or (f.origin == "lint" and f.req_ids):
            for rid in f.req_ids[:1]:
                by_req[rid].append(f)
    req_findings = [f for fs in by_req.values() for f in fs]
    ids_in_req = {id(f) for f in req_findings}
    set_findings = [f for f in findings if id(f) not in ids_in_req and f.origin != "lint"]
    lint_set = [f for f in findings if id(f) not in ids_in_req and f.origin == "lint"]
    ok_reqs = [r.report_id for r in report.requirements if r.report_id not in by_req]

    counts = {s: sum(1 for f in findings if f.severity == s and f.review != "disputed") for s in ("critical", "major", "minor")}
    crit = sorted([f for f in findings if f.severity == "critical" and f.review != "disputed"], key=lambda f: -f.confidence)
    used: set[int] = set()
    critical_groups = []
    for title, crits in CRITICAL_GROUPS:
        items = [f for f in crit if id(f) not in used and (crits is None or f.criterion in crits)]
        used.update(id(f) for f in items)
        if items:
            critical_groups.append((title, items))

    heat: dict[str, dict[str, str]] = defaultdict(dict)
    for f in findings:
        if f.criterion in REQ_CRITERIA:
            for rid in (f.req_ids or []):
                cur = heat[rid].get(f.criterion)
                if cur is None or SEV_RANK[f.severity] < SEV_RANK[next(k for k, v in SEV_ICON.items() if v == cur)]:
                    heat[rid][f.criterion] = SEV_ICON[f.severity]
    heat_rows = sorted(heat.items())
    top5 = sorted([f for f in findings if f.review != "disputed"], key=lambda f: (SEV_RANK[f.severity], -f.confidence))[:5]

    qs: dict[str, list] = defaultdict(list)
    tests = []
    if report.set_review:
        for q in report.set_review.questions:
            qs[q.owner].append(q)
        tests = report.set_review.test_cases

    return tpl.render(
        p=report.passport, stats=report.stats, reqs=report.requirements, findings=findings,
        by_req=by_req, req_findings=req_findings, set_findings=set_findings, lint_set=lint_set, ok_reqs=ok_reqs,
        set_review=report.set_review, counts=counts, dropped=dropped, disputed=sum(1 for f in findings if f.review == "disputed"), critical_groups=critical_groups,
        heat_rows=heat_rows, heat_cols=REQ_CRITERIA, crit_short=CRIT_SHORT, crit_ru=CRIT_RU, sev_icon=SEV_ICON,
        sev_ru=SEV_RU, owner_ru=OWNER_RU, heat_legend="🔴 критично · 🟠 существенно · 🟡 незначительно",
        top5=top5, verdict=report.verdict, verdict_reason=report.verdict_reason,
        questions=[(o, qs[o]) for o in ("business", "architecture", "security", "qa") if qs.get(o)],
        tests=tests, checklist=report.checklist, glossary=report.glossary, quantities=report.quantities,
        empty_sections=report.empty_sections, unchecked=report.unchecked, mock=mock,
        facts=report.facts, identifiers=report.identifiers, score=report.score,
        unverified_reqs=report.unverified_requirements, llm_skipped=report.llm_skipped,
    )


def markdown_to_docx(md: str, path: Path) -> None:
    """Minimal MD→DOCX (headings, tables, bullets, quotes, bold) so the DOCX mirrors the Markdown."""
    import docx
    from docx.shared import Pt

    d = docx.Document()
    d.styles["Normal"].font.name = "Calibri"
    d.styles["Normal"].font.size = Pt(10.5)

    def add_runs(par, text: str):
        for i, chunk in enumerate(re.split(r"\*\*", text)):
            if not chunk:
                continue
            run = par.add_run(chunk.replace("`", ""))
            run.bold = (i % 2 == 1)

    lines = md.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("|"):
            block = []
            while i < len(lines) and lines[i].startswith("|"):
                block.append(lines[i])
                i += 1
            rows = [[c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", r)[1:-1]] for r in block
                    if not re.match(r"^\|[\s:\-|]+\|$", r)]
            if rows:
                width = max(len(r) for r in rows)
                t = d.add_table(rows=len(rows), cols=width)
                t.style = "Table Grid"
                for ri, r in enumerate(rows):
                    for ci in range(width):
                        cell = t.cell(ri, ci)
                        cell.text = ""
                        add_runs(cell.paragraphs[0], r[ci] if ci < len(r) else "")
                        if ri == 0:
                            for run in cell.paragraphs[0].runs:
                                run.bold = True
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", ln)
        if m:
            d.add_heading(m.group(2).replace("**", ""), level=min(len(m.group(1)), 4))
        elif re.match(r"^\s*-\s+", ln):
            level = (len(ln) - len(ln.lstrip())) // 2
            p = d.add_paragraph(style="List Bullet" if level == 0 else "List Bullet 2")
            add_runs(p, re.sub(r"^\s*-\s+", "", ln))
        elif re.match(r"^\d+\.\s+", ln):
            p = d.add_paragraph(style="List Number")
            add_runs(p, re.sub(r"^\d+\.\s+", "", ln))
        elif ln.startswith(">"):
            p = d.add_paragraph()
            p.paragraph_format.left_indent = Pt(18)
            add_runs(p, ln.lstrip("> ").strip())
            for run in p.runs:
                run.italic = True
        elif ln.strip():
            add_runs(d.add_paragraph(), ln)
        i += 1
    d.save(str(path))
