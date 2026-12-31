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

from reqcheck.ingest.fidelity import NEGATIONS, same_meaning, words

THRESHOLD = 90.0   # minimum similarity for a quote to count as found
MISQUOTE = 80.0    # cap for a similar text that says something else
LONG_QUOTE = 40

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

    def _exact(self, q: str, hint_line: int, strict: bool) -> tuple[int, int] | None:
        """Best exact occurrence as (first, last) line positions: whole words, on the hinted line if possible."""
        hits: list[tuple[int, int]] = []
        i = self._flat.find(q)
        while i >= 0:
            j = i + len(q)
            before, after = self._flat[i - 1:i], self._flat[j:j + 1]
            whole = not (q[0].isalnum() and before.isalnum()) and not (q[-1].isalnum() and after.isalnum())
            if whole or len(q) >= LONG_QUOTE:  # a long quote may be cut mid-word by a length limit
                previous = self._flat[max(0, i - 12):i].split()
                if not (strict and previous and previous[-1] in NEGATIONS):
                    hits.append((self._k_at(i), self._k_at(j - 1)))
            i = self._flat.find(q, i + 1)
        if not hits:
            return None
        hk = self._k_by_no.get(hint_line, -1)
        at_hint = next((h for h in hits if h[0] <= hk <= h[1]), None)
        if at_hint is None and strict and len(hits) > 1 and len(words(q)) < 2:
            return None  # one common word that is not where the model says it is: proves nothing
        return at_hint or hits[0]

    def locate(self, quote: str, hint_line: int = -1, strict: bool = False) -> tuple[float, str, str]:
        """Locate a quote. Returns (score 0-100, anchor label, VERBATIM matched source text).

        A fuzzy match whose numbers, negations or limits differ from the source is capped at MISQUOTE (see fidelity.py).
        `strict` (for model output) also rejects a quote that starts right after a negation it leaves out, and a
        single common word quoted from the wrong line."""
        q = norm(quote)
        if not words(q) or not self._flat:
            return 0.0, "", ""
        exact = self._exact(q, hint_line, strict)
        if exact:
            return 100.0, self.lines[self._idx[exact[0]]].anchor(), self._verbatim(*exact, quote)
        if q in self._flat:  # the text is there, but only inside other words or with its meaning cut off
            return MISQUOTE, "", ""
        if len(q) > len(self._flat):
            return 0.0, "", ""
        best = (False, 0.0, -1, -1)
        span = max(1, q.count(" ") // 12 + 1)  # long quotes may cross a line break

        def consider(al, text: str, base: int) -> None:
            nonlocal best
            if not al:
                return
            a, b = al.dest_start, al.dest_end
            while a > 0 and text[a - 1] != " ":
                a -= 1
            while b < len(text) and text[b] != " ":
                b += 1
            if strict and text[:a].split()[-1:] and text[:a].split()[-1] in NEGATIONS:
                a = text.rfind(" ", 0, a - 1) + 1  # let the comparison see the negation
                ok = words(q)[0] in NEGATIONS and same_meaning(q, text[a:b])
            else:
                ok = same_meaning(q, text[a:b])
            cand = (ok, al.score, self._k_at(base + al.dest_start), self._k_at(base + max(al.dest_end - 1, 0)))
            if cand[:2] > best[:2] and (al.score >= THRESHOLD or al.score > best[1]):
                best = cand

        for k in self._candidates(q, hint_line):
            k0, k1 = max(0, k - span), min(len(self._starts) - 1, k + span)
            # the line alone first: a near-identical neighbour must not hide the right one
            consider(fuzz.partial_ratio_alignment(q, self._normed[k]), self._normed[k], self._starts[k])
            window = " ".join(self._normed[k0:k1 + 1])
            consider(fuzz.partial_ratio_alignment(q, window), window, self._starts[k0])
        if not (best[0] and best[1] >= THRESHOLD):  # fallback: full scan (rare; costs O(len(doc)))
            consider(fuzz.partial_ratio_alignment(q, self._flat), self._flat, 0)
        ok, score, k0, k1 = best
        if k0 < 0:
            return 0.0, "", ""
        if not ok:
            score = min(score, MISQUOTE)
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
