"""Pydantic v2 schemas. Used both as LLM response schemas and as the internal data model."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

ReqType = Literal[
    "functional", "nonfunctional", "data", "integration",
    "interface", "acceptance", "process", "constraint",
]
Severity = Literal["critical", "major", "minor"]
Verdict = Literal["ok", "violation", "not_applicable"]

# 29148 §5.2.5 (per requirement) + §5.2.6 (set) + IEEE 830 §4.3
REQ_CRITERIA = [
    "necessary", "appropriate", "unambiguous", "complete", "singular",
    "feasible", "verifiable", "correct", "conforming",
    "consistent", "traceable", "ranked",
]
SET_CRITERIA = [
    "complete", "consistent", "feasible", "comprehensible", "able_to_be_validated",
    "traceable",
]
Criterion = Literal[
    "necessary", "appropriate", "unambiguous", "complete", "singular",
    "feasible", "verifiable", "correct", "conforming",
    "consistent", "traceable", "ranked", "comprehensible", "able_to_be_validated",
]


# ---------- ingest ----------
class Anchor(BaseModel):
    section: str = ""
    line: int = 0

    def label(self) -> str:
        s = f"§{self.section} " if self.section else ""
        return f"[{s}L{self.line}]".replace("[ ", "[")


# ---------- segmentation ----------
class Requirement(BaseModel):
    report_id: str = Field(description="R-001, R-002, ... assigned in order of appearance")
    source_id: Optional[str] = Field(default=None, description="ID from the source doc (e.g. FR-3) or null")
    type: ReqType
    quote: str = Field(description="VERBATIM quote from the document")
    anchor: str = Field(description="Anchor like [§3.2 L45] copied from the document text")
    wording: str = Field(description="Short wording of the requirement, in Russian")


class GlossaryTerm(BaseModel):
    term: str
    definition: Optional[str] = None
    anchor: str = ""


class Fact(BaseModel):
    """Deterministically extracted entity (always a verbatim quote) + what the checks concluded about it."""
    kind: Literal["amount", "range", "date", "time_rule", "unit"]
    quote: str
    anchor: str
    line: int = 0
    value: str = ""
    unit: str = ""
    status: str = ""


class EmptySection(BaseModel):
    title: str
    anchor: str
    severity: Severity
    reason: str
    fix: str
    finding_id: str = ""


class Quantity(BaseModel):
    kind: Literal["amount", "unit", "threshold", "time_rule", "other"]
    quote: str
    anchor: str = ""


class SegmentationResult(BaseModel):
    requirements: list[Requirement]
    glossary: list[GlossaryTerm] = []
    quantities: list[Quantity] = []
    empty_sections: list[str] = Field(default=[], description="Sections that are empty or placeholders")


# ---------- findings ----------
class CriterionVerdict(BaseModel):
    criterion: Criterion
    verdict: Verdict
    severity: Optional[Severity] = None
    quote: str = ""
    why: str = ""
    missing: str = ""
    rewrite: str = ""


class ReqReview(BaseModel):
    report_id: str
    verdicts: list[CriterionVerdict]


class ReqReviewBatch(BaseModel):
    reviews: list[ReqReview]


class SetFinding(BaseModel):
    criterion: Criterion
    severity: Severity
    quote: str = Field(description="VERBATIM quote; for a gap, the place where the info was expected")
    anchor: str
    related_ids: list[str] = []
    why: str
    fix: str


class TraceRow(BaseModel):
    goal: str
    requirements: list[str] = []
    diagram: str = ""
    data: str = ""
    api: str = ""
    acceptance: str = ""
    orphan_note: str = ""


class Question(BaseModel):
    owner: Literal["business", "architecture", "security", "qa"]
    question: str
    anchor: str = ""


class TestCase(BaseModel):
    title: str
    kind: Literal["positive", "negative", "boundary"]
    steps: str
    expected: str
    covers: list[str] = []


class SetReview(BaseModel):
    findings: list[SetFinding]
    traceability: list[TraceRow] = []
    ac_uncovered_rules: list[str] = []
    questions: list[Question] = []
    test_cases: list[TestCase] = []


class ChecklistRow(BaseModel):
    item: str
    answer: Literal["Да", "Нет", "Не требуется"]
    justification: str
    quote: str = ""


class ChecklistResult(BaseModel):
    rows: list[ChecklistRow]


class Finding(BaseModel):
    """Unified finding after merging lint + LLM + critic."""
    id: str = ""
    origin: Literal["lint", "req_review", "set_review", "critic"]
    scope: Literal["requirement", "set"]
    req_ids: list[str] = []
    criterion: str
    severity: Severity
    quote: str
    location: str
    why: str
    fix: str = ""
    rewrite: str = ""
    rule: str = ""
    confidence: float = 0.7
    verified: bool = False
    match_score: float = 0.0
    found_by: list[str] = []             # "код" and/or model names
    review: Literal["", "confirmed", "disputed", "single"] = ""   # cross-check outcome; empty without a second model
    objection: str = ""                  # why the other model disagrees, with its quote

    @property
    def category(self) -> str:
        """Defect type for humans (тип), derived from the criterion."""
        return CATEGORY.get(self.criterion, "качество формулировки")

    def to_public(self) -> dict:
        """Unified finding shape: {тип, severity, цитата, место, причина, исправление} (+ trace fields)."""
        return {"id": self.id, "type": self.category, "severity": self.severity, "quote": self.quote,
                "location": self.location, "reason": self.why, "fix": self.fix or self.rewrite,
                "criterion": self.criterion, "rule": self.rule or self.origin, "req_ids": self.req_ids,
                "confidence": round(self.confidence, 2),
                "found_by": self.found_by, "review": self.review, "objection": self.objection}


CATEGORY = {
    "unambiguous": "неоднозначность", "verifiable": "непроверяемость", "consistent": "противоречие",
    "correct": "ошибка/некорректность", "complete": "неполнота", "able_to_be_validated": "нет приёмки/тестов",
    "singular": "неатомарность", "appropriate": "детали реализации", "conforming": "оформление/стандарт",
    "traceable": "нет трассировки", "ranked": "нет приоритета", "feasible": "нереализуемость",
    "necessary": "лишнее требование", "comprehensible": "понятность/термины",
}


class CriticVerdict(BaseModel):
    finding_id: str
    keep: bool
    severity: Severity
    confidence: float
    comment: str = ""


class CriticResult(BaseModel):
    verdicts: list[CriticVerdict]
    missed: list[SetFinding] = []


class CrossVerdict(BaseModel):
    finding_id: str
    verdict: Literal["confirmed", "refuted", "unsure"]
    counter_quote: str = Field(default="", description="VERBATIM quote that refutes the finding; required for refuted")
    reason: str = ""
    duplicate_of: str = ""


class CrossResult(BaseModel):
    verdicts: list[CrossVerdict]


# ---------- run / report ----------
class RunStats(BaseModel):
    calls: int = 0
    cache_hits: int = 0
    prompt_tokens: int = 0
    output_tokens: int = 0
    latency_s: float = 0.0
    failures: list[str] = []


class QualityScore(BaseModel):
    total: int = 0                       # 0..100
    grade: str = ""                      # A..E
    by_type: dict[str, int] = {}         # sub-score per defect type
    penalty: float = 0.0
    formula: str = ""


class Passport(BaseModel):
    document: str
    date: str
    model: str
    agent_version: str
    doc_hash: str = ""


class Report(BaseModel):
    passport: Passport
    requirements: list[Requirement]
    glossary: list[GlossaryTerm] = []
    quantities: list[Quantity] = []
    empty_sections: list[EmptySection] = []
    facts: list[Fact] = []
    identifiers: list[str] = []
    findings: list[Finding]
    set_review: Optional[SetReview] = None
    checklist: list[ChecklistRow] = []
    unchecked: list[str] = []
    stats: RunStats = RunStats()
    verdict: str = "NO-GO"
    verdict_reason: str = ""
    score: QualityScore = QualityScore()
    unverified_requirements: list[str] = []
    llm_skipped: list[str] = []          # requirements not sent to the LLM in --fast mode
