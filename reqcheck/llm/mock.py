"""Offline stand-in for development and tests. NOT a real review: it only exercises the plumbing."""
from __future__ import annotations

import re

from reqcheck.llm.base import LLMClient
from reqcheck.schemas import Requirement, SegmentationResult

_LINE = re.compile(r"^\[(?P<anchor>§[^\]]*?L\d+|L\d+)\]\s+(?P<text>.+)$")
_REQ_HINT = re.compile(
    r"\b(должен|должна|должно|должны|необходимо|shall|must)\b|^\W*(Ф|НФТ|FR|NFR)[-\s]?\d+", re.I)


class MockClient(LLMClient):
    model = "mock-offline"

    def __init__(self, handlers: dict | None = None) -> None:
        super().__init__()
        self.handlers = handlers or {}

    def generate(self, *, system, prompt, schema, tag="", pdf_bytes=None):
        self.stats.calls += 1
        if tag in self.handlers:
            return self.handlers[tag](prompt)
        if schema is SegmentationResult:
            reqs = []
            for raw in prompt.splitlines():
                m = _LINE.match(raw.strip())
                if m and _REQ_HINT.search(m.group("text")):
                    n = len(reqs) + 1
                    sid = re.match(r"^\W*((?:Ф|НФТ|FR|NFR)[-\s]?\d+)", m.group("text"))
                    reqs.append(Requirement(
                        report_id=f"R-{n:03d}", source_id=sid.group(1) if sid else None,
                        type="functional", quote=m.group("text").strip(),
                        anchor=f"[{m.group('anchor')}]", wording=m.group("text").strip()[:100],
                    ))
            return SegmentationResult(requirements=reqs)
        # every other schema: an empty result (required fields become empty lists)
        empty = {k: [] for k, f in schema.model_fields.items() if f.is_required()}
        return schema.model_validate(empty)
