"""Gold defects of the sample document must live only in eval/ — never in prompts or code."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN = ["piggy", "roundStep", "monthlyCap", "Копилк", "копилк", "округление покупок", "30 000", "50 000", "FR-7", "8 250"]


def test_no_document_specific_strings_in_prompts():
    for p in (ROOT / "prompts").glob("*.md"):
        txt = p.read_text(encoding="utf-8")
        for s in FORBIDDEN:
            assert s not in txt, (p.name, s)


def test_no_document_specific_strings_in_templates_and_core():
    for p in list((ROOT / "reqcheck").rglob("*.py")) + [ROOT / "templates" / "report.md.j2"]:
        txt = p.read_text(encoding="utf-8")
        for s in FORBIDDEN:
            assert s not in txt, (str(p), s)
