"""The benchmark must not give credit where none is due."""
from pathlib import Path

import yaml

from eval.bench.__main__ import score

ROOT = Path(__file__).resolve().parent.parent
D = {"id": "d", "by": "llm", "lines": [5], "match": "отмен"}


def f(line=5, why="отмена противоречит", by="A", **kw):
    return {"id": "F-1", "quote": "", "why": why, "fix": "", "location": f"[§1 L{line}]", "found_by": [by], **kw}


def test_hit_needs_line_text_and_a_model():
    assert score([f()], [D])["found"] == ["d"]
    for bad in (f(line=6), f(why="нет теста"), f(by="код"), f(review="disputed")):
        assert score([bad], [D])["missed"] == ["d"]


def test_labels_point_at_real_lines():
    for item in yaml.safe_load((ROOT / "eval/bench/defects.yaml").read_text(encoding="utf-8")):
        lines = (ROOT / item["doc"]).read_text(encoding="utf-8").splitlines()
        for d in item["defects"]:
            assert any(0 < n <= len(lines) and lines[n - 1].strip() for n in d["lines"]), d
