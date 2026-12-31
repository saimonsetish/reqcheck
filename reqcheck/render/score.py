"""Quality index 0..100. Deterministic and explainable (the formula is printed in the report).

    penalty P = Σ weight(severity) × confidence        weights: critical 10, major 4, minor 1
    score     = 100 / (1 + P / (2·N))                  N = number of extracted requirements (≥ 5)
    any critical finding caps the score at 69 (grade C at most): one blocker is enough to stop development.

Normalizing by N makes long and short documents comparable; confidence keeps weak LLM guesses from
dominating; the cap keeps a document with a contradiction from scoring "good" on volume alone.
"""
from __future__ import annotations

from collections import defaultdict

from reqcheck.schemas import Finding, QualityScore

WEIGHT = {"critical": 10.0, "major": 4.0, "minor": 1.0}
FORMULA = "100 / (1 + Σ(вес×уверенность) / (2·N)); веса 🔴10 / 🟠4 / 🟡1; N — число требований (не меньше 5); при наличии 🔴 — не выше 69"


def _score(p: float, n: int) -> int:
    return round(100.0 / (1.0 + p / (2.0 * n)))


def grade(x: int) -> str:
    return "A" if x >= 90 else "B" if x >= 75 else "C" if x >= 60 else "D" if x >= 40 else "E"


def quality_score(findings: list[Finding], n_requirements: int) -> QualityScore:
    n = max(n_requirements, 5)
    p = sum(WEIGHT[f.severity] * f.confidence for f in findings)
    total = _score(p, n)
    if any(f.severity == "critical" for f in findings):
        total = min(total, 69)
    per: dict[str, float] = defaultdict(float)
    for f in findings:
        per[f.category] += WEIGHT[f.severity] * f.confidence
    by_type = {k: _score(v, n) for k, v in sorted(per.items(), key=lambda kv: -kv[1])}
    return QualityScore(total=total, grade=grade(total), by_type=by_type, penalty=round(p, 1), formula=FORMULA)
