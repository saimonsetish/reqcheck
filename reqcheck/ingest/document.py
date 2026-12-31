"""Normalized document + SourceMap (quote -> location).

Search is index-backed:
  * every non-empty line is normalized once (case, ё/е, dashes, quotes, digit-group spaces "1 000" -> "1000");
  * line offsets in the flat text are kept sorted -> offset->line is a bisect, not a linear scan;
  * an inverted index (word stem -> line positions) picks a few candidate windows for fuzzy matching,
    so a quote is compared with ~3 short windows instead of the whole document. Full scan is only a fallback.
"""
from __future__ import annotations

import bisect
import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from rapidfuzz import fuzz

_DIGIT_GROUP = re.compile(r"(?<=\d)[    '](?=\d{3}(?!\d))")
_WORD = re.compile(r"[a-zа-я0-9]+")
_NUM_TAIL = re.compile(r"(?:[ \u00a0\u202f]\d{3})+(?:\s?(?:₸|%|тенге|KZT))?")


def norm_numbers(s: str) -> str:
    """'1 000 000' / '1 000' / "1'000" -> '1000000'. Decimal commas are left untouched."""
    prev = None
    while prev != s:  # repeated so that "1 000 000" collapses fully
        prev, s = s, _DIGIT_GROUP.sub("", s)
    return s


def norm(s: str) -> str:
    s = s.lower().replace("ё", "е")
    s = re.sub(r"[|*_`#>]+", " ", s)
    s = s.replace(" ", " ").replace(" ", " ").replace(" ", " ")
    s = s.replace("–", "-").replace("—", "-").replace("«", '"').replace("»", '"').replace("“", '"').replace("”", '"')
    s = norm_numbers(s)
    return re.sub(r"\s+", " ", s).strip()


def stem(word: str) -> str:
    """Crude Russian/English stem: good enough for candidate retrieval (not for linguistics)."""
    return word[:6] if len(word) > 6 else word


def stems(text: str, min_len: int = 3) -> list[str]:
    return [stem(w) for w in _WORD.findall(norm(text)) if len(w) >= min_len]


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
    _starts: list[int] = field(default_factory=list, repr=False)
    _idx: list[int] = field(default_factory=list, repr=False)    # parallel to _starts: index into self.lines
    _normed: list[str] = field(default_factory=list, repr=False)  # parallel to _starts
    _flat: str = field(default="", repr=False)
    _inv: dict = field(default_factory=dict, repr=False)          # stem -> set of positions in _starts
    _by_section: dict = field(default_factory=dict, repr=False)
    _by_no: dict = field(default_factory=dict, repr=False)
    _k_by_no: dict = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._build()

    def _build(self) -> None:
        parts, pos = [], 0
        self._starts, self._idx, self._normed = [], [], []
        inv: dict[str, set[int]] = defaultdict(set)
        for i, ln in enumerate(self.lines):
            t = norm(ln.text)
            if not t:
                continue
            k = len(self._starts)
            self._starts.append(pos)
            self._idx.append(i)
            self._normed.append(t)
            parts.append(t)
            pos += len(t) + 1
            for s in set(stems(t)):
                inv[s].add(k)
        self._flat = " ".join(parts)
        self._inv = dict(inv)
        self._by_section = {}
        for ln in self.lines:
            self._by_section.setdefault(ln.section, []).append(ln)
        self._by_no = {ln.no: ln for ln in self.lines}
        self._k_by_no = {self.lines[i].no: k for k, i in enumerate(self._idx)}

    # ---------- views ----------
    def anchored_text(self, sections: set[str] | None = None) -> str:
        """Whole document, or only the given sections (headings are always kept as a table of contents)."""
        return "\n".join(f"{ln.anchor()} {ln.text}" for ln in self.lines
                         if ln.text.strip() and (sections is None or ln.section in sections or ln.is_heading))

    def plain_text(self) -> str:
        return "\n".join(ln.text for ln in self.lines)

    def doc_hash(self) -> str:
        return hashlib.sha256(self.plain_text().encode("utf-8")).hexdigest()[:16]

    def section_lines(self) -> dict[str, list[Line]]:
        return self._by_section

    def line(self, no: int) -> Line | None:
        return self._by_no.get(no)

    def around(self, no: int, before: int = 0, after: int = 4) -> list[Line]:
        return [self._by_no[n] for n in range(no - before, no + after + 1) if n in self._by_no]

    # ---------- search ----------
    def _k_at(self, offset: int) -> int:
        return max(0, bisect.bisect_right(self._starts, offset) - 1)

    def _line_at(self, offset: int) -> Line:
        if not self._starts:
            return Line(0, "", "")
        return self.lines[self._idx[self._k_at(offset)]]

    def _verbatim(self, k0: int, k1: int, quote: str) -> str:
        """Cut the best-matching span out of the ORIGINAL (not normalized) text of lines k0..k1."""
        orig = " ".join(self.lines[self._idx[k]].text.strip() for k in range(k0, k1 + 1))
        al = fuzz.partial_ratio_alignment(norm(quote), orig.lower().replace("ё", "е"))
        if al is None or al.score < 60:
            return orig.strip(" |")
        a, b = al.dest_start, al.dest_end
        while a > 0 and not orig[a - 1].isspace():
            a -= 1
        while b < len(orig) and not orig[b].isspace():
            b += 1
        if b and orig[b - 1].isdigit():  # quote was matched on "4000" but the source says "4 000 ₸": keep the whole number
            m = _NUM_TAIL.match(orig, b)
            if m:
                b = m.end()
        return orig[a:b].strip(" |")

    def _candidates(self, q: str, hint_line: int = -1, top: int = 3) -> list[int]:
        """Positions (in _starts) whose stems overlap the quote most; the hinted line goes first."""
        votes: Counter[int] = Counter()
        for s in set(stems(q)):
            for k in self._inv.get(s, ()):
                votes[k] += 1
        order = [k for k, _ in votes.most_common(top)]
        hk = self._k_by_no.get(hint_line)
        if hk is not None and hk not in order:
            order.insert(0, hk)
        return order

    def locate(self, quote: str, hint_line: int = -1) -> tuple[float, str, str]:
        """Fuzzy-locate a quote. Returns (score 0-100, anchor label, VERBATIM matched source text)."""
        q = norm(quote)
        if not q or not self._flat:
            return 0.0, "", ""
        i = self._flat.find(q)
        if i >= 0:
            k0, k1 = self._k_at(i), self._k_at(i + len(q) - 1)
            return 100.0, self.lines[self._idx[k0]].anchor(), self._verbatim(k0, k1, quote)
        if len(q) > len(self._flat):
            return 0.0, "", ""
        best = (0.0, -1, -1)
        span = max(1, q.count(" ") // 12 + 1)  # long quotes may cross a line break
        for k in self._candidates(q, hint_line):
            k0, k1 = max(0, k - span), min(len(self._starts) - 1, k + span)
            window = " ".join(self._normed[k0:k1 + 1])
            al = fuzz.partial_ratio_alignment(q, window)
            if al and al.score > best[0]:
                base = self._starts[k0]
                best = (al.score, self._k_at(base + al.dest_start), self._k_at(base + max(al.dest_end - 1, 0)))
        if best[0] < 90:  # fallback: full scan (rare; costs O(len(doc)))
            al = fuzz.partial_ratio_alignment(q, self._flat)
            if al and al.score > best[0]:
                best = (al.score, self._k_at(al.dest_start), self._k_at(max(al.dest_end - 1, 0)))
        score, k0, k1 = best
        if k0 < 0:
            return 0.0, "", ""
        return float(score), self.lines[self._idx[k0]].anchor(), self._verbatim(k0, k1, quote)


_NUM = re.compile(r"^(\d+(?:\.\d+)*)[.)]?\s+\S")
LABEL_MAX = 60


def section_label(title: str, parent: str) -> str:
    """Numbered heading -> its number; otherwise the title itself, cut on a WORD boundary (never mid-word)."""
    m = _NUM.match(title.strip())
    if m:
        return m.group(1)
    t = re.sub(r"\s+", " ", title.strip())
    t = re.sub(r"^(?:Часть|Part)\s+\w+\.\s*", "", t).rstrip(" :.,;")
    if len(t) > LABEL_MAX:
        t = t[:LABEL_MAX].rsplit(" ", 1)[0].rstrip(" :.,;") + "…"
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
