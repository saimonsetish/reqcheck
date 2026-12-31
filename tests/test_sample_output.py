"""Committed sample reports must stay in step with the spec they were generated from."""
import json
import re
from pathlib import Path

import pytest

from reqcheck.ingest import ingest

ROOT = Path(__file__).resolve().parent.parent
REPORTS = sorted((ROOT / "sample_output").glob("*.json"))


def test_there_is_a_sample_report():
    assert REPORTS


@pytest.mark.parametrize("path", REPORTS, ids=lambda p: p.name)
def test_every_sample_quote_is_in_the_spec_at_the_stated_line(path):
    doc = ingest(ROOT / "docs" / "requirements.md")
    report = json.loads(path.read_text(encoding="utf-8"))
    items = [(f["quote"], f["location"]) for f in report["findings"]]
    items += [(r["quote"], r["anchor"]) for r in report["requirements"]]
    assert items
    for quote, location in items:
        line = int(re.search(r"L(\d+)", location).group(1))
        score, anchor, _ = doc.locate(quote, hint_line=line)
        assert score >= 90 and f"L{line}]" in anchor, (quote, location, anchor)
