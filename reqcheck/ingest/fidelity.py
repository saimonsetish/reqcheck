"""Does a fuzzy-matched quote still SAY the same thing as the source?

A similarity score cannot answer that: "до 900 дней" and "до 300 дней" look almost the same, and dropping a single "не"
reverses a requirement. After fuzzy matching the quote is aligned with the source word by word:

  * numbers, negations, limits ("до", "после", "более"), modality ("может", "должен") must match exactly;
  * any other replaced word must look like a typo or another form of the same word;
  * other missing or extra words are tolerated, the similarity score already limits how many there can be.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from rapidfuzz import fuzz

_WORDS = re.compile(r"[a-zа-я0-9]+")
NEGATIONS = {"не", "ни", "нет", "без", "нельзя", "not", "no", "without", "never", "cannot"}
CRITICAL = NEGATIONS | {
    "до", "после", "перед", "от", "с", "по", "более", "менее", "больше", "меньше", "выше", "ниже", "свыше",
    "раньше", "позже", "позднее", "ранее", "только", "кроме", "или", "всегда", "никогда",
    "может", "могут", "должен", "должна", "должно", "должны", "обязан", "обязана", "обязаны",
    "before", "after", "from", "to", "until", "above", "below", "more", "less", "only", "except", "or",
    "always", "may", "can", "must", "shall", "should",
}
MIN_WORD_SIMILARITY = 75


def words(normalized: str) -> list[str]:
    return _WORDS.findall(normalized)


def is_critical(word: str) -> bool:
    return word in CRITICAL or any(c.isdigit() for c in word)


def _same_word(a: str, b: str) -> bool:
    if a == b:
        return True
    if is_critical(a) or is_critical(b):
        return False
    return a[:2] == b[:2] and fuzz.ratio(a, b) >= MIN_WORD_SIMILARITY


def same_meaning(quote: str, source: str) -> bool:
    """`quote` and `source` are normalized; `source` may contain extra text before and after the quote."""
    q, s = words(quote), words(source)
    if not q or not s:
        return False
    ops = SequenceMatcher(None, q, s, autojunk=False).get_opcodes()
    for n, (op, q0, q1, s0, s1) in enumerate(ops):
        if op == "equal":
            continue
        first, last = n == 0, n == len(ops) - 1
        a, b = q[q0:q1], s[s0:s1]
        if not a and (first or last):
            continue  # source text around the quote
        if first and len(b) > len(a):
            b = b[len(b) - len(a):]
        elif last and len(b) > len(a):
            b = b[:len(a)]
        if len(a) == len(b):
            if not all(_same_word(x, y) for x, y in zip(a, b)):
                return False
        elif any(map(is_critical, a + b)):
            return False
        elif a and b and fuzz.ratio("".join(a), "".join(b)) < MIN_WORD_SIMILARITY:
            return False
    return True
