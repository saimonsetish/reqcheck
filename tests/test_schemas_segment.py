import pytest
from pydantic import ValidationError

from reqcheck.schemas import (CriticResult, ReqReviewBatch, Requirement, SegmentationResult, SetReview)
from reqcheck.segment import assign_ids


def req(quote, sid=None, rid="X"):
    return Requirement(report_id=rid, source_id=sid, type="functional", quote=quote, anchor="[§1 L1]", wording="w")


def test_id_assignment_sequential_and_dedup():
    res = assign_ids(SegmentationResult(requirements=[req("a", "Ф-1"), req("b"), req("a", "Ф-1"), req("c", " ")]))
    assert [r.report_id for r in res.requirements] == ["R-001", "R-002", "R-003"]
    assert res.requirements[2].source_id is None  # blank source id normalized


def test_schema_rejects_bad_enum():
    with pytest.raises(ValidationError):
        Requirement(report_id="R-1", type="weird", quote="q", anchor="a", wording="w")


def test_all_response_schemas_serialize():
    for m in (SegmentationResult, ReqReviewBatch, SetReview, CriticResult):
        assert m.model_json_schema()["type"] == "object"
