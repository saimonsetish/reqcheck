"""Number / money / date normalization used by the entity checks. Pure functions, no LLM."""
from __future__ import annotations

import re
from dataclasses import dataclass

NUM = r"\d{1,3}(?:[    ]\d{3})+|\d+"
CUR = r"₸|тенге|тг\.?|KZT|тиын\w*|USD|\$|EUR|€|руб\w*|RUB"
AMOUNT_RE = re.compile(rf"(?<![\d:.,])(?P<num>{NUM})(?:[.,](?P<frac>\d{{1,2}}))?\s*(?P<cur>{CUR})?(?![\d:])", re.I)
RANGE_RE = re.compile(
    rf"(?:от\s+(?P<a1>{NUM})\s*(?:{CUR})?\s+до\s+(?P<b1>{NUM}))|(?:(?P<a2>{NUM})\s*(?:{CUR})?\s*[–—-]\s*(?P<b2>{NUM}))", re.I)
MONTHS = {"январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6, "июл": 7, "август": 8,
          "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12}
_MONTH_ALT = r"январ\w*|феврал\w*|март\w*|апрел\w*|ма[йяе]\w*|июн\w*|июл\w*|август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*"
DATE_RE = re.compile(rf"\b(?P<d>[0-3]?\d)\s+(?P<m>{_MONTH_ALT})(?:\s+\d{{4}})?(?:\s+(?:в\s+)?(?P<t>[0-2]?\d:[0-5]\d))?", re.I)
MONTH_WORD_RE = re.compile(rf"\b(?P<m>{_MONTH_ALT})", re.I)
CURRENCY_CONTEXT = re.compile(rf"{CUR}|сумм\w*|порог\w*|лимит\w*|бюджет\w*|amount|limit|threshold", re.I)
TZ_RE = re.compile(r"\bUTC|\bGMT|час\w*\s+пояс\w*|по\s+(?:времени\s+)?(?:Алматы|Астан\w*|Нур-Султан\w*|Москв\w*)|"
                   r"\bв\s+(?:Алматы|Астан\w*|Москв\w*)|[+−-]0?\d:00\b|\bAsia/\w+", re.I)


def to_int(s: str) -> int:
    return int(re.sub(r"\D", "", s))


def month_of(word: str) -> int | None:
    w = word.lower()
    for k, v in sorted(MONTHS.items(), key=lambda kv: -len(kv[0])):
        if w.startswith(k):
            return v
    return None


@dataclass
class Amount:
    value: int
    unit: str          # "KZT" | "тиын" | "USD" | ... | "" (no unit)
    start: int
    end: int
    raw: str


def _unit(cur: str | None) -> str:
    if not cur:
        return ""
    c = cur.lower()
    if c.startswith("тиын"):
        return "тиын"
    if c in ("₸", "тенге", "тг", "тг.", "kzt"):
        return "KZT"
    if c in ("usd", "$"):
        return "USD"
    if c in ("eur", "€"):
        return "EUR"
    return "RUB"


def amounts(text: str, with_unit_only: bool = False) -> list[Amount]:
    out = []
    for m in AMOUNT_RE.finditer(text):
        # skip times (23:58), dates ("5 мая"), percentages, bit sizes etc.
        tail = text[m.end():m.end() + 12].lower()
        if re.match(r"\s*(?:" + _MONTH_ALT + r"|%|bit|бит|знак|символ|секунд|минут|час|мс|сутк|дн)", tail, re.I):
            continue
        u = _unit(m.group("cur"))
        if with_unit_only and not u:
            continue
        out.append(Amount(to_int(m.group("num")), u, m.start(), m.end(), m.group(0).strip()))
    return out


@dataclass
class Range:
    lo: int
    hi: int
    start: int
    end: int
    raw: str


def ranges(text: str) -> list[Range]:
    out = []
    for m in RANGE_RE.finditer(text):
        a, b = (m.group("a1"), m.group("b1")) if m.group("a1") else (m.group("a2"), m.group("b2"))
        lo, hi = to_int(a), to_int(b)
        if lo < hi:
            out.append(Range(lo, hi, m.start(), m.end(), m.group(0).strip()))
    return out


@dataclass
class DateMention:
    day: int
    month: int
    time: str
    start: int
    end: int
    raw: str


def dates(text: str) -> list[DateMention]:
    out = []
    for m in DATE_RE.finditer(text):
        mo = month_of(m.group("m"))
        if mo and 1 <= int(m.group("d")) <= 31:
            out.append(DateMention(int(m.group("d")), mo, m.group("t") or "", m.start(), m.end(), m.group(0).strip()))
    return out


def fmt(n: int) -> str:
    return f"{n:,}".replace(",", " ")
