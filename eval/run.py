"""python -m eval.run [--doc docs/requirements.md] [--provider gemini|mock]
Runs the agent, matches findings to gold defects, prints recall/precision per category + unmatched findings."""
from __future__ import annotations

import argparse
import json
import re
import time
from collections import defaultdict
from pathlib import Path

import yaml

from reqcheck.config import ROOT, Settings
from reqcheck.pipeline import run


def _text(f: dict) -> str:
    return " ".join([f.get("quote", ""), f.get("why", ""), f.get("fix", "")])


def evaluate(findings: list[dict], gold: list[dict]):
    matched_findings: set[int] = set()
    hit: dict[int, list[str]] = {}
    for g in gold:
        for i, f in enumerate(findings):
            t = _text(f)
            if any(re.search(p, t, re.I | re.S) for p in g["patterns"]):
                hit.setdefault(g["id"], []).append(f["id"])
                matched_findings.add(i)
    by_cat = defaultdict(lambda: [0, 0])
    for g in gold:
        by_cat[g["category"]][1] += 1
        by_cat[g["category"]][0] += g["id"] in hit
    recall = sum(1 for g in gold if g["id"] in hit) / max(len(gold), 1)
    precision = len(matched_findings) / max(len(findings), 1)
    unmatched = [f for i, f in enumerate(findings) if i not in matched_findings]
    return recall, precision, by_cat, hit, unmatched


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--doc", default=str(ROOT / "docs" / "requirements.md"))
    ap.add_argument("--provider", default=None)
    ap.add_argument("--out", default=str(ROOT / "eval" / "out" / "report.md"))
    ap.add_argument("--gold", default=str(ROOT / "eval" / "gold_sample.yaml"))
    a = ap.parse_args()
    if not Path(a.doc).exists():
        raise SystemExit(f"Нет файла {a.doc}. Укажите путь к ТЗ через --doc.")
    gold = yaml.safe_load(Path(a.gold).read_text(encoding="utf-8"))
    t0 = time.time()
    run(a.doc, a.out, settings=Settings.load(), provider=a.provider, write_docx=False)
    dt = time.time() - t0
    findings = json.loads(Path(a.out).with_suffix(".json").read_text(encoding="utf-8"))["findings"]
    recall, precision, by_cat, hit, unmatched = evaluate(findings, gold)
    print(f"\nrecall={recall:.0%} (цель ≥90%)  precision≈{precision:.0%} (цель ≥80%)  время={dt:.0f}s (цель ≤300s)")
    print("\n| категория | найдено/всего |\n|---|---|")
    for c, (h, n) in sorted(by_cat.items()):
        print(f"| {c} | {h}/{n} |")
    missed = [g["id"] for g in gold if g["id"] not in hit]
    print(f"\nНе найдены gold-дефекты: {missed or 'нет'}")
    print(f"\nНесопоставленные замечания ({len(unmatched)}) — проверьте вручную, это могут быть валидные находки:")
    for f in unmatched:
        print(f" - {f['id']} {f['severity']} {f['location']}: {f['quote'][:90]}")


if __name__ == "__main__":
    main()
