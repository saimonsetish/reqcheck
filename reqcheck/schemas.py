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


class CriticVerdict(BaseModel):
    finding_id: str
    keep: bool
    severity: Severity
    confidence: float
    comment: str = ""


class CriticResult(BaseModel):
    verdicts: list[CriticVerdict]
    missed: list[SetFinding] = []


# ---------- run / report ----------
class RunStats(BaseModel):
    calls: int = 0
    cache_hits: int = 0
    prompt_tokens: int = 0
    output_tokens: int = 0
    latency_s: float = 0.0
    failures: list[str] = []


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
    empty_sections: list[str] = []
    findings: list[Finding]
    set_review: Optional[SetReview] = None
    checklist: list[ChecklistRow] = []
    unchecked: list[str] = []
    stats: RunStats = RunStats()
    verdict: str = "NO-GO"
    verdict_reason: str = ""
