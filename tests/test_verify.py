from reqcheck.ingest import ingest
from reqcheck.schemas import Finding
from reqcheck.verify import assign_finding_ids, dedupe, verify_quotes
from tests.conftest import SAMPLE


def F(quote, loc="[§2 L11]", crit="unambiguous", sev="minor", origin="req_review", **kw):
    return Finding(origin=origin, scope="requirement", criterion=crit, severity=sev, quote=quote,
                   location=loc, why="x", **kw)


def test_hallucinated_quote_is_dropped_and_real_one_repaired():
    d = ingest(SAMPLE)
    kept, dropped = verify_quotes(d, [
        F("Система должна шифровать все данные алгоритмом AES-256"),            # not in the document
        F("система  должна закреплять выбранное окно", loc="[§9 L999]"),  # real, wrong location
    ])
    assert len(kept) == 1 and len(dropped) == 1
    assert kept[0].verified and kept[0].location == "[§2 L12]"


def test_fuzzy_threshold_tolerates_small_edits():
    d = ingest(SAMPLE)
    kept, _ = verify_quotes(d, [F("Система должна закрепить выбранное окно за посетителем после подтверждения")])
    assert kept


def test_dedupe_merges_by_location_and_criterion_keeps_max_severity():
    a = F("q", sev="minor", why_extra="") if False else F("q", sev="minor")
    b = F("q", sev="critical", origin="lint")
    c = F("q", loc="[§2 L12]", sev="minor")
    out = dedupe([a, b, c])
    assert len(out) == 2
    merged = next(f for f in out if f.location == "[§2 L11]")
    assert merged.severity == "critical"


def test_ids_sorted_by_severity():
    fs = assign_finding_ids([F("a", sev="minor"), F("b", loc="[§2 L12]", sev="critical")])
    assert fs[0].id == "F-001" and fs[0].severity == "critical"
