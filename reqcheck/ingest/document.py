"""Normalized document + SourceMap (quote -> location)."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz


def norm(s: str) -> str:
    s = s.lower().replace("ё", "е")
    s = re.sub(r"[|*_`#>]+", " ", s)
    s = s.replace("\u00a0", " ").replace("–", "-").replace("—", "-").replace("«", '"').replace("»", '"')
    return re.sub(r"\s+", " ", s).strip()


@dataclass
class Line:
    no: int
    section: str
    text: str
    is_heading: bool = False
    level: int = 0

    def anchor(self) -> str:
        return f"[§{self.section} L{self.no}]" if self.section else f"[L{self.no}]"


@dataclass
class Document:
    name: str
    lines: list[Line]
    raw_hash: str = ""
    poor_text: bool = False
    source_format: str = "md"
    _offsets: list[tuple[int, int, int]] = field(default_factory=list, repr=False)
    _flat: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        self._build()

    def _build(self) -> None:
        parts, pos = [], 0
        self._offsets = []
        for i, ln in enumerate(self.lines):
            t = norm(ln.text)
            if not t:
                continue
            self._offsets.append((pos, pos + len(t), i))
            parts.append(t)
            pos += len(t) + 1
        self._flat = " ".join(parts)

    def anchored_text(self) -> str:
        return "\n".join(f"{ln.anchor()} {ln.text}" for ln in self.lines if ln.text.strip())

    def plain_text(self) -> str:
        return "\n".join(ln.text for ln in self.lines)

    def doc_hash(self) -> str:
        return hashlib.sha256(self.plain_text().encode("utf-8")).hexdigest()[:16]

    def _line_at(self, offset: int) -> Line:
        for start, end, idx in self._offsets:
            if offset < end + 1:
                return self.lines[idx]
        return self.lines[self._offsets[-1][2]] if self._offsets else Line(0, "", "")

    def locate(self, quote: str) -> tuple[float, str, str]:
        """Fuzzy-locate a quote. Returns (score 0-100, anchor label, matched source text)."""
        q = norm(quote)
        if not q or not self._flat:
            return 0.0, "", ""
        i = self._flat.find(q)
        if i >= 0:
            ln = self._line_at(i)
            return 100.0, ln.anchor(), quote
        if len(q) > len(self._flat):
            return 0.0, "", ""
        al = fuzz.partial_ratio_alignment(q, self._flat)
        if al is None:
            return 0.0, "", ""
        ln = self._line_at(al.dest_start)
        return float(al.score), ln.anchor(), self._flat[al.dest_start:al.dest_end]

    def section_lines(self) -> dict[str, list[Line]]:
        out: dict[str, list[Line]] = {}
        for ln in self.lines:
            out.setdefault(ln.section, []).append(ln)
        return out


_NUM = re.compile(r"^(\d+(?:\.\d+)*)[.)]?\s+\S")


def section_label(title: str, parent: str) -> str:
    m = _NUM.match(title.strip())
    if m:
        return m.group(1)
    t = re.sub(r"\s+", " ", title.strip())
    t = re.sub(r"^(?:Часть|Part)\s+\w+\.\s*", "", t)[:26].rstrip(" :.,;")
    return t


def build_document(name: str, text_lines: list[tuple[str, bool, int]], raw_hash: str, fmt: str,
                   poor_text: bool = False) -> Document:
    """text_lines: (text, is_heading, level). Assigns line numbers and section labels."""
    stack: list[tuple[int, str]] = []
    lines: list[Line] = []
    for i, (text, is_h, level) in enumerate(text_lines, start=1):
        if is_h:
            while stack and stack[-1][0] >= level:
                stack.pop()
            parent = stack[-1][1] if stack else ""
            label = section_label(text, parent if not _NUM.match(text.strip()) else "")
            stack.append((level, label))
        section = stack[-1][1] if stack else ""
        lines.append(Line(i, section, text, is_h, level))
    return Document(name=name, lines=lines, raw_hash=raw_hash, poor_text=poor_text, source_format=fmt)
