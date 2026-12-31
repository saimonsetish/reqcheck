"""python -m eval.bench [--modes code,single,critic,dual] [--no-cache]

Compares review modes on made-up specs with planted defects:
  code    rules only, no model
  single  rules + one model
  critic  rules + one model that then re-checks its own list
  dual    rules + two models that check each other (needs REQCHECK_SECOND_MODEL)

Prints a Markdown table and saves details to eval/out/bench.json. Other findings are not automatically false:
the specs may contain defects nobody planted. The clean spec is the only place where they are close to noise.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import yaml

from reqcheck.config import ROOT, Settings
from reqcheck.pipeline import run

MODES = {"code": dict(provider="mock"), "single": dict(use_critic=False, use_second=False),
         "critic": dict(use_second=False), "dual": dict()}


def line_no(location: str) -> int:
    m = re.search(r"L(\d+)", location)
    return int(m.group(1)) if m else -1


def hits(findings: list[dict], defect: dict) -> list[str]:
    rx = re.compile(defect["match"], re.I | re.S)
    # a rule that merely says "FR-2 has no test" repeats the words of FR-2: only a model can find an `llm` defect
    return [f["id"] for f in findings if line_no(f["location"]) in defect["lines"]
            and (defect["by"] == "code" or set(f["found_by"]) != {"код"})
            and rx.search(" ".join([f["quote"], f["why"], f["fix"], f.get("rewrite", "")]))]


def score(findings: list[dict], defects: list[dict]) -> dict:
    active = [f for f in findings if f.get("review") != "disputed"]
    found = {d["id"]: hits(active, d) for d in defects}
    used = {i for ids in found.values() for i in ids}
    return {"found": [d for d, ids in found.items() if ids], "missed": [d for d, ids in found.items() if not ids],
            "other": len([f for f in active if f["id"] not in used]), "disputed": len(findings) - len(active)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default="code")
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args()
    modes = a.modes.split(",")
    settings = Settings.load()
    if unknown := set(modes) - set(MODES):
        raise SystemExit(f"Unknown modes: {', '.join(sorted(unknown))}")
    if "dual" in modes and not settings.second_model:
        raise SystemExit("Mode dual needs REQCHECK_SECOND_MODEL (see .env.example).")
    suite = yaml.safe_load((Path(__file__).with_name("defects.yaml")).read_text(encoding="utf-8"))
    tmp, rows, details = Path(tempfile.mkdtemp()), [], {}
    for mode in modes:
        total = {"code": [0, 0], "llm": [0, 0]}
        other = clean = disputed = calls = 0
        incomplete = []
        for i, item in enumerate(suite):
            out = tmp / f"{mode}_{i}.md"
            rep = run(ROOT / item["doc"], out, settings=replace(settings), write_docx=False,
                      use_cache=not a.no_cache, **MODES[mode])
            r = score(json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["findings"], item["defects"])
            details[f"{mode}:{item['doc']}"] = {**r, "unchecked": rep.unchecked, "model": rep.passport.model}
            for d in item["defects"]:
                total[d["by"]][1] += 1
                total[d["by"]][0] += d["id"] in r["found"]
            if item["defects"]:
                other += r["other"]
            else:
                clean += r["other"]
            disputed += r["disputed"]
            calls += rep.stats.calls + rep.stats.cache_hits
            incomplete += rep.unchecked
        c, m = total["code"], total["llm"]
        rows.append(f"| {mode}{' (incomplete)' if incomplete else ''} | {c[0]}/{c[1]} | {m[0]}/{m[1]} | {other} | {clean} "
                    f"| {disputed} | {0 if mode == 'code' else calls} |")
    out = ROOT / "eval" / "out"
    out.mkdir(parents=True, exist_ok=True)
    (out / "bench.json").write_text(json.dumps(details, ensure_ascii=False, indent=2), encoding="utf-8")
    print("| mode | defects for rules | defects for a reader | other findings | on the clean spec | disputed | model calls |")
    print("|---|---|---|---|---|---|---|")
    print("\n".join(rows))
    if any("incomplete" in r for r in rows):
        print("\nSome stages failed, do not compare incomplete rows. See eval/out/bench.json.", file=sys.stderr)


if __name__ == "__main__":
    main()
