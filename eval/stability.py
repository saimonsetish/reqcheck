"""python -m eval.stability [--doc FILE] — run twice without cache, report overlap (Jaccard) of findings."""
from __future__ import annotations

import argparse
import json
import re
import tempfile
from pathlib import Path

from reqcheck.config import ROOT, Settings
from reqcheck.pipeline import run


def keys(path: Path) -> set[tuple[int, str]]:
    fs = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))["findings"]
    return {(int(re.search(r"L(\d+)", f["location"]).group(1)) if re.search(r"L(\d+)", f["location"]) else -1, f["criterion"]) for f in fs}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--doc", default=str(ROOT / "docs" / "requirements.md"))
    ap.add_argument("--provider", default=None)
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp())
    for i in (1, 2):
        run(a.doc, tmp / f"r{i}.md", settings=Settings.load(), provider=a.provider, use_cache=False, write_docx=False)
    k1, k2 = keys(tmp / "r1.md"), keys(tmp / "r2.md")
    j = len(k1 & k2) / max(len(k1 | k2), 1)
    print(f"run1={len(k1)} run2={len(k2)} overlap(Jaccard)={j:.0%}")


if __name__ == "__main__":
    main()
