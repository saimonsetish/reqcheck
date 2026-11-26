"""python -m eval.mutants.run [--provider gemini|mock]
Injects known defects into a clean spec and checks that the agent reports them. Prints detection rate."""
from __future__ import annotations

import argparse
import json
import re
import tempfile
from pathlib import Path

from reqcheck.config import ROOT, Settings
from reqcheck.pipeline import run

CLEAN = Path(__file__).with_name("clean_spec.md")

# (name, needs_llm, mutate(text)->text, needle regex that must appear in a NEW finding's quote/why)
MUTANTS = [
    ("weak_word", False, lambda t: t.replace("FR-2. Система должна отправлять отчёт клиенту не позднее 3 числа",
                                             "FR-2. Система должна быстро отправлять отчёт клиенту при необходимости"),
     r"быстро|при необходимости"),
    ("placeholder", False, lambda t: t.replace("AC-2. Отчёт на сумму 0 формируется и содержит пустой список операций.",
                                               "AC-2. Заполняются позже."), r"Заполня"),
    ("nfr_no_target", False, lambda t: re.sub(r"NFR-1\..*", "NFR-1. Формирование отчёта должно быть производительным.", t),
     r"производительн"),
    ("swap_number", True, lambda t: t.replace("не более 3 раз с интервалом 10 минут", "не более 5 раз с интервалом 10 минут"),
     r"не более 5 раз|3 раз|FR-3"),
    ("contradicting_rule", True, lambda t: t.replace("FR-2.", "FR-2a. Система должна отправлять отчёт только по запросу клиента.\nFR-2."),
     r"только по запросу|FR-2"),
    ("delete_error_path", True, lambda t: re.sub(r"FR-3\..*\n", "", t),
     r"повтор|ошибк|не удалась|отказ|FR-2|отправк"),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default=None)
    a = ap.parse_args()
    settings = Settings.load()
    base_text = CLEAN.read_text(encoding="utf-8")
    tmp = Path(tempfile.mkdtemp())

    def findings_for(name: str, text: str):
        p = tmp / f"{name}.md"
        p.write_text(text, encoding="utf-8")
        out = tmp / f"{name}_report.md"
        run(p, out, settings=settings, provider=a.provider, write_docx=False)
        return json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["findings"]

    base = findings_for("baseline", base_text)
    base_keys = {(f["criterion"], f["quote"]) for f in base}
    print(f"baseline: {len(base)} замечаний на чистом ТЗ (ложные срабатывания)")
    detected = 0
    rows = []
    for name, needs_llm, mut, needle in MUTANTS:
        new = findings_for(name, mut(base_text))
        found = any(re.search(needle, f["quote"] + " " + f["why"], re.I) and (f["criterion"], f["quote"]) not in base_keys
                    for f in new)
        detected += found
        rows.append((name, "LLM" if needs_llm else "lint", "✔" if found else "✘"))
    print("\n| мутант | тип | обнаружен |\n|---|---|---|")
    for r in rows:
        print("| " + " | ".join(r) + " |")
    print(f"\ndetection rate: {detected}/{len(MUTANTS)} = {detected/len(MUTANTS):.0%}")
    if a.provider == "mock":
        print("(mock: LLM-мутанты не могут быть обнаружены — запустите с реальной моделью)")


if __name__ == "__main__":
    main()
