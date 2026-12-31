"""Stage 3b: deterministic checks ON TOP of extracted entities (amounts, ranges, dates, AC rows, parameters).

Extraction alone is not a review: every rule here cross-checks facts against each other and emits a Finding
with a verbatim quote, location, reason and fix. Rules are generic (no knowledge of a particular test document).

  C-RANGE-CONFLICT / C-RANGE-DUP  one business range stated in several places (differs / duplicated)
  C-AC-RANGE        test threshold outside the allowed range
  C-AC-ARITH        "before + action = after" does not add up, or an unexplained non-counted operation
  C-AC-NEGATIVE     a below-threshold case that does not assert "no notification"
  C-AC-BOUNDARY     range boundaries (min, max, min-1, max+1) are not covered by acceptance criteria
  C-PERIOD          a period-boundary case contradicts the period attribution rule / has no time zone
  C-AC-COVERAGE     functional statements without any acceptance criterion
  C-PARAM-TYPE      the same parameter has different types in different tables
  C-GLOSSARY        no glossary while terms are used without definitions
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from reqcheck.checks.numbers import (CURRENCY_CONTEXT, MONTH_WORD_RE, TZ_RE, amounts, dates, fmt, month_of,
                                     ranges)
from reqcheck.ingest.document import Document, Line, norm
from reqcheck.schemas import Fact, Finding

TABLE_SEP = re.compile(r"^\s*\|?[\s:\-|]+\|?\s*$")
AC_HEADING = re.compile(r"критери\w*\s+при[её]мк\w*|acceptance\s+criteria|приемочн\w*|при[её]мочн\w*", re.I)
FR_HEADING = re.compile(r"(?<![а-яё])функциональн\w*\s+требован\w*|functional\s+requirements", re.I)
SRC_ID = re.compile(r"^\W*(?P<id>(?:Ф|ФТ|FR|REQ|БТ|BR|US)[-\s]?\d+(?:\.\d+)*)\W", re.I)
NOTIFY = re.compile(r"push|пуш|уведомлен\w*|sms|смс|notification|alert", re.I)
NEG_NOTIFY = re.compile(r"(?:не\s+(?:отправля\w*|приход\w*|получа\w*|формиру\w*)|без\s+(?:push|уведомлен\w*)|нет\s+(?:push|уведомлен\w*)|"
                        r"push\s+не|уведомлени\w*\s+не)", re.I)
EXCLUDE = re.compile(r"исключа\w*|не\s+учитыва\w*|не\s+входят|не\s+включа\w*|excluded?", re.I)
TOTAL_WORDS = re.compile(r"итог\w*|сч[её]тчик\w*|показыва\w*|расход\w*|сумм\w*\s+за|накоплен\w*|баланс\w*|total", re.I)
BASE_WORDS = re.compile(r"расход\w*|накоплен\w*|сч[её]тчик\w*|сумм\w*\s+за|баланс\w*", re.I)
THRESH_WORDS = re.compile(r"порог\w*|лимит\w*|бюджет\w*|limit|threshold", re.I)
EVENT_DATE = re.compile(r"покупк\w*|совершен\w*|операци\w*|транзакц\w*|авторизац\w*", re.I)
POST_DATE = re.compile(r"провест\w*|провед\w*|обработ\w*|проводк\w*|списан\w*|клиринг\w*|posting|settle\w*", re.I)
PERIOD_RULE = re.compile(r"(?:месяц|период|день|сутки)\w*\s+(?:определя\w*|счита\w*|учитыва\w*|относ\w*)\s+по\s+дат\w*\s+(?P<w>\w+)", re.I)
STOP = {"котор", "этого", "этому", "такой", "такого", "можно", "должен", "должна", "должны", "должно", "систем",
        "всегда", "любой", "после", "перед", "между", "только", "также", "более", "менее", "через", "когда", "если",
        "независ", "следую", "получа", "приход"}


def _mk(rule: str, ln: Line, quote: str, criterion: str, severity: str, why: str, fix: str,
        req_ids: list[str] | None = None, conf: float = 0.85) -> Finding:
    return Finding(origin="lint", scope="set", criterion=criterion, severity=severity,  # type: ignore[arg-type]
                   quote=quote.strip(" |")[:300], location=ln.anchor(), why=why, fix=fix, rule=rule,
                   confidence=conf, req_ids=req_ids or [])


def _snip(text: str, start: int, end: int, pad: int = 40) -> str:
    a, b = max(0, start - pad), min(len(text), end + pad)
    while a > 0 and not text[a - 1].isspace():
        a -= 1
    while b < len(text) and not text[b].isspace():
        b += 1
    return text[a:b].strip(" |")


MONTH_GEN = ["", "января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
             "ноября", "декабря"]
MONTH_NOM = ["", "январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь",
             "ноябрь", "декабрь"]


def _cells(t: str) -> list[str]:
    return [c.strip() for c in t.strip().strip("|").split("|")]


def _body(doc: Document):
    for ln in doc.lines:
        t = ln.text.strip()
        if t and not ln.is_heading and not TABLE_SEP.match(t):
            yield ln


# ---------------- structure: sections, AC table ----------------
@dataclass
class ACRow:
    line: Line
    pre: str
    action: str
    expected: str


@dataclass
class Ctx:
    doc: Document
    ac_rows: list[ACRow] = field(default_factory=list)
    currency_ranges: list[tuple[Line, object]] = field(default_factory=list)
    fr_lines: list[Line] = field(default_factory=list)


def _subtree(doc: Document, head_idx: int) -> list[Line]:
    h = doc.lines[head_idx]
    out = []
    for ln in doc.lines[head_idx + 1:]:
        if ln.is_heading and ln.level <= h.level:
            break
        out.append(ln)
    return out


def build_ctx(doc: Document) -> Ctx:
    ctx = Ctx(doc)
    for i, ln in enumerate(doc.lines):
        if not ln.is_heading:
            continue
        if AC_HEADING.search(ln.text):
            rows = [l for l in _subtree(doc, i) if l.text.strip().startswith("|") and not TABLE_SEP.match(l.text.strip())]
            if rows:
                header = [norm(c) for c in _cells(rows[0].text)]
                col = {"pre": 0, "action": 1, "expected": 2}
                for j, h in enumerate(header):
                    if re.search(r"исходн|услови|given|предуслов", h):
                        col["pre"] = j
                    elif re.search(r"действ|when|шаг", h):
                        col["action"] = j
                    elif re.search(r"ожида|результ|then", h):
                        col["expected"] = j
                for r in rows[1:]:
                    c = _cells(r.text)
                    get = lambda k: c[col[k]] if col[k] < len(c) else ""  # noqa: E731
                    if any(x.strip() for x in c):
                        ctx.ac_rows.append(ACRow(r, get("pre"), get("action"), get("expected")))
        if FR_HEADING.search(ln.text):
            ctx.fr_lines += [l for l in _subtree(doc, i) if l.text.strip() and not l.is_heading]
    ac_nos = {r.line.no for r in ctx.ac_rows}
    for ln in _body(doc):
        if ln.no in ac_nos:
            continue
        for rg in ranges(ln.text):
            if CURRENCY_CONTEXT.search(ln.text):
                ctx.currency_ranges.append((ln, rg))
    if not ctx.fr_lines:  # no FR heading: fall back to lines carrying a source requirement ID
        ctx.fr_lines = [l for l in _body(doc) if SRC_ID.match(l.text.strip("*- "))]
    return ctx


# ---------------- ranges ----------------
def check_ranges(ctx: Ctx) -> list[Finding]:
    out = []
    rs = ctx.currency_ranges
    if len(rs) < 2:
        return out
    (ln0, r0) = rs[0]
    for ln, r in rs[1:]:
        if (r.lo, r.hi) != (r0.lo, r0.hi):
            out.append(_mk("C-RANGE-CONFLICT", ln, _snip(ln.text, r.start, r.end), "consistent", "critical",
                           f"Диапазон {fmt(r.lo)}–{fmt(r.hi)} здесь расходится с {fmt(r0.lo)}–{fmt(r0.hi)} в {ln0.anchor()}: "
                           f"разработка и тесты получат разные границы допустимого значения.",
                           "Оставить одно нормативное место для диапазона и сослаться на него из остальных разделов."))
    if all((r.lo, r.hi) == (r0.lo, r0.hi) for _, r in rs[1:]):
        places = ", ".join(l.anchor() for l, _ in rs[1:])
        out.append(_mk("C-RANGE-DUP", rs[1][0], _snip(rs[1][0].text, rs[1][1].start, rs[1][1].end),
                       "consistent", "minor",
                       f"Диапазон {fmt(r0.lo)}–{fmt(r0.hi)} продублирован ({ln0.anchor()} и {places}). Сейчас значения совпадают, "
                       f"но при изменении одного места второе разойдётся: нет единого источника правды.",
                       "Задать диапазон в одном месте (например, в функциональном требовании) и в API сослаться на него по ID.",
                       conf=0.75))
    return out


# ---------------- acceptance criteria arithmetic ----------------
def _first(rx, text: str):
    """Amount that follows a keyword (e.g. 'Баланс 2 400 ₸')."""
    m = rx.search(text)
    if not m:
        return None
    a = amounts(text[m.end():m.end() + 40])
    return a[0].value if a else None


def check_ac(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    if not ctx.ac_rows:
        return out
    doc = ctx.doc
    exclusions = " ".join(l.text for l in _body(doc) if EXCLUDE.search(l.text))
    excl_stems = {w[:5] for w in re.findall(r"[а-яa-z]{5,}", norm(exclusions))}
    lo_hi = (ctx.currency_ranges[0][1].lo, ctx.currency_ranges[0][1].hi) if ctx.currency_ranges else None
    notifies = any(NOTIFY.search(l.text) for l in _body(doc))  # otherwise a missing "no push" is not a defect
    for r in ctx.ac_rows:
        base = _first(BASE_WORDS, r.pre)
        thr = _first(THRESH_WORDS, r.pre)
        act = amounts(r.action, with_unit_only=True)
        a = act[0].value if act else None
        exp_amts = amounts(r.expected, with_unit_only=True)
        z = exp_amts[0].value if exp_amts and TOTAL_WORDS.search(r.expected + " " + r.pre) else None
        if base is not None and z is not None and any(x.value == z - base for x in act):
            a = z - base  # several amounts in the step ("pay X, change Y"): use the one that explains the result
        q = r.line.text
        if thr is not None and lo_hi and not (lo_hi[0] <= thr <= lo_hi[1]):
            out.append(_mk("C-AC-RANGE", r.line, q, "correct", "major",
                           f"Порог {fmt(thr)} в критерии приёмки вне допустимого диапазона {fmt(lo_hi[0])}–{fmt(lo_hi[1])}: "
                           f"такой кейс нельзя воспроизвести через интерфейс.",
                           "Использовать допустимый порог или переформулировать кейс как негативный (ожидается ошибка валидации)."))
        if base is not None and a is not None and z is not None:
            act_stems = {w[:5] for w in re.findall(r"[а-яa-z]{5,}", norm(r.action))}
            if z == base + a:
                pass
            elif z == base:
                if act_stems and not (act_stems & excl_stems):
                    out.append(_mk("C-AC-ARITH", r.line, q, "consistent", "critical",
                                   f"Сумма не изменилась ({fmt(base)} → {fmt(z)}) после операции на {fmt(a)}, но в требованиях нет правила, "
                                   f"исключающего операцию «{r.action.split()[0]}» из учёта.",
                                   "Добавить в функциональные требования явное правило исключения этого типа операций или исправить ожидаемый результат."))
            elif z == base - a:
                pass  # refund / reversal
            else:
                out.append(_mk("C-AC-ARITH", r.line, q, "correct", "critical",
                               f"Арифметика критерия приёмки не сходится: {fmt(base)} + {fmt(a)} = {fmt(base + a)}, а ожидается {fmt(z)}.",
                               "Исправить исходные данные или ожидаемый результат так, чтобы они следовали из правил расчёта."))
            if thr is not None and notifies:
                crossed = base < thr <= z
                if crossed and not NOTIFY.search(r.expected):
                    out.append(_mk("C-AC-NEGATIVE", r.line, q, "verifiable", "major",
                                   f"Сумма пересекает порог ({fmt(base)} → {fmt(z)} при пороге {fmt(thr)}), но ожидаемый результат не говорит об уведомлении.",
                                   "Явно указать, отправляется ли уведомление и сколько раз."))
                if not crossed and not NEG_NOTIFY.search(r.expected):
                    out.append(_mk("C-AC-NEGATIVE", r.line, q, "verifiable", "minor",
                                   f"Порог не достигнут ({fmt(z)} < {fmt(thr)}), но в ожидаемом результате не зафиксировано, что уведомление НЕ отправляется. "
                                   f"Тест пройдёт, даже если система ошибочно отправит push.",
                                   "Добавить в ожидаемый результат негативную проверку: «push не отправляется»."))
    # boundaries of the business range
    if ctx.currency_ranges:
        ln0, rg = ctx.currency_ranges[0]
        tested = set()
        for r in ctx.ac_rows:
            tested |= {x.value for x in amounts(r.pre + " " + r.action + " " + r.expected)}
        need = {rg.lo, rg.hi, rg.lo - 1, rg.hi + 1}
        missing = sorted(need - tested)
        if missing:
            out.append(_mk("C-AC-BOUNDARY", ln0, _snip(ln0.text, rg.start, rg.end), "able_to_be_validated", "major",
                           f"Диапазон {fmt(rg.lo)}–{fmt(rg.hi)} задан, но в критериях приёмки нет граничных значений: "
                           f"{', '.join(fmt(x) for x in missing)}. Ошибки «включительно/не включительно» не будут пойманы.",
                           f"Добавить кейсы: {fmt(rg.lo - 1)} и {fmt(rg.hi + 1)} → ошибка валидации; {fmt(rg.lo)} и {fmt(rg.hi)} → сохранено."))
    return out


# ---------------- period boundary (month end, time zone) ----------------
def check_period(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    doc = ctx.doc
    rule_ln, rule_kind = None, ""
    for ln in _body(doc):
        m = PERIOD_RULE.search(ln.text)
        if m:
            w = m.group("w")
            rule_kind = "event" if EVENT_DATE.match(w) else "posting" if POST_DATE.match(w) else ""
            rule_ln = ln
            break
    doc_tz = any(TZ_RE.search(l.text) for l in _body(doc) if l.no not in {r.line.no for r in ctx.ac_rows})
    for r in ctx.ac_rows:
        cells = [("pre", r.pre), ("action", r.action)]
        ds = [(name, txt, d) for name, txt in cells for d in dates(txt)]
        if len({d.month for _, _, d in ds}) < 2:
            continue
        ev = next((d for _, txt, d in ds if EVENT_DATE.search(txt[:max(d.start, 1) + 1]) or EVENT_DATE.search(txt)), None)
        po = next((d for _, txt, d in ds if POST_DATE.search(txt) and d is not ev), None)
        q = r.line.text
        if rule_ln is None:
            out.append(_mk("C-PERIOD", r.line, q, "complete", "major",
                           "Критерий проверяет переход через границу периода, но в требованиях не сказано, по какой дате "
                           "(операции или проведения) операция относится к периоду.",
                           "Добавить правило: «период определяется по дате <совершения/проведения> операции по времени <часовой пояс>»."))
        elif ev and po and rule_kind:
            exp_m = MONTH_WORD_RE.search(r.expected)
            exp_month = month_of(exp_m.group("m")) if exp_m else None
            want = ev.month if rule_kind == "event" else po.month
            if exp_month and exp_month != want:
                basis = "совершения операции" if rule_kind == "event" else "проведения"
                out.append(_mk("C-PERIOD", r.line, q, "consistent", "critical",
                               f"Противоречие с правилом периода ({rule_ln.anchor()}: месяц определяется по дате {basis}). "
                               f"Операция совершена {ev.raw}, проведена {po.raw}; по правилу сумма относится к месяцу «{MONTH_NOM[want]}», "
                               f"а критерий ожидает рост счётчика за «{MONTH_NOM[exp_month]}».",
                               "Привести в соответствие: либо изменить ожидаемый результат (счётчик месяца операции), "
                               "либо правило Ф-требования (учёт по дате проведения).",
                               conf=0.9))
        no_tz = [d for _, txt, d in ds if d.time and not TZ_RE.search(txt)]
        if no_tz:
            sev = "minor" if doc_tz else "major"
            out.append(_mk("C-PERIOD", r.line, q, "unambiguous", sev,
                           f"Время «{no_tz[0].raw}» указано без часового пояса в кейсе на границе месяца: при другом поясе "
                           f"(UTC против UTC+5) операция попадает в другой месяц.",
                           "Указывать часовой пояс у каждой отметки времени в кейсах на границе периода."))
    return out


# ---------------- AC coverage of functional statements ----------------
def check_coverage(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    if not ctx.ac_rows or not ctx.fr_lines:
        return out
    body = list(_body(ctx.doc))
    df: dict[str, int] = {}
    for ln in body:
        for s in {w[:5] for w in re.findall(r"[а-яa-z]{5,}", norm(ln.text))}:
            df[s] = df.get(s, 0) + 1
    common = {s for s, n in df.items() if n > max(3, len(body) * 0.15)}
    ac_text = " ".join(r.pre + " " + r.action + " " + r.expected for r in ctx.ac_rows)
    ac_stems = {w[:5] for w in re.findall(r"[а-яa-z]{5,}", norm(ac_text))}
    row_stems = [{w[:5] for w in re.findall(r"[а-яa-z]{5,}", norm(r.pre + " " + r.action + " " + r.expected))}
                 for r in ctx.ac_rows]
    for ln in ctx.fr_lines:
        text = re.sub(r"^\W*(?:\*\*)?[A-Za-zА-Яа-я]{1,4}[-\s]?\d+(?:\.\d+)*\.?(?:\*\*)?\s*", "", ln.text.strip("*- "))
        sid = SRC_ID.match(ln.text.strip("*- "))
        gaps = []
        for sent in re.split(r"(?<=[.;!?])\s+", text):
            words = [w for w in re.findall(r"[а-яa-zё]{5,}", sent.lower().replace("ё", "е"))]
            key = [w for w in words if w[:5] not in common and w[:5] not in STOP]
            if len(key) < 2:
                continue
            miss = [w for w in key if w[:5] not in ac_stems]
            best_row = max(len({w[:5] for w in key} & st) for st in row_stems)
            if best_row < 2 and len(miss) / len(key) > 0.5:
                gaps.append((sent.strip(), miss))
        if gaps:
            label = sid.group("id") if sid else ln.anchor()
            listing = "; ".join(f"«{s[:90]}» (нет в приёмке: {', '.join(m[:4])})" for s, m in gaps[:3])
            out.append(_mk("C-AC-COVERAGE", ln, gaps[0][0], "able_to_be_validated", "major",
                           f"Требование {label}: утверждения без критерия приёмки — {listing}. Их выполнение нечем подтвердить.",
                           "Добавить в критерии приёмки по кейсу (позитивный и негативный) на каждое непокрытое правило.",
                           conf=0.7))
    return out


# ---------------- parameter types across tables ----------------
def check_param_types(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    seen: dict[str, tuple[str, Line]] = {}
    header: list[str] | None = None
    reported: set[str] = set()
    for ln in ctx.doc.lines:
        t = ln.text.strip()
        if not t.startswith("|"):
            header = None
            continue
        if TABLE_SEP.match(t):
            continue
        cells = [norm(c) for c in _cells(t)]
        if header is None:
            header = cells
            continue
        try:
            pi = next(i for i, h in enumerate(header) if re.search(r"parameter|параметр|поле|field|name", h))
            fi = next(i for i, h in enumerate(header) if re.search(r"format|тип|type", h))
        except StopIteration:
            continue
        if max(pi, fi) >= len(cells):
            continue
        name, f = cells[pi].strip('` "'), cells[fi].split()[0] if cells[fi] else ""
        if not name or not f:
            continue
        f = {"int": "integer", "number": "integer", "str": "string"}.get(f, f)
        if name in seen and seen[name][0] != f and name not in reported:
            reported.add(name)
            prev_f, prev_ln = seen[name]
            out.append(_mk("C-PARAM-TYPE", ln, ln.text, "consistent", "major",
                           f"Параметр «{name}» имеет тип {f} здесь и {prev_f} в {prev_ln.anchor()}: клиент и сервер "
                           f"по-разному сериализуют одно значение (число 1 и строка \"1\" не равны при строгом сравнении).",
                           "Привести тип параметра к одному во всех таблицах (запрос, ответ, БД) или явно описать преобразование."))
        seen.setdefault(name, (f, ln))
    return out


# ---------------- glossary ----------------
IDENT = re.compile(r"^[A-Z][a-z]+(?:[A-Z][a-z0-9]+)+$|_|^[a-z]+[A-Z]|Controller$|Service$|API$", re.U)
GLOSSARY_HEADING = re.compile(r"глоссар\w*|термин\w*|определени\w*|glossary|definitions", re.I)


def split_glossary(terms: list) -> tuple[list, list]:
    """LLM glossary -> (domain terms, technical identifiers). Class names are not domain terms."""
    dom, ident = [], []
    for g in terms:
        (ident if IDENT.search(g.term.strip("` ")) else dom).append(g)
    return dom, ident


def check_glossary(doc: Document, terms: list) -> list[Finding]:
    if any(l.is_heading and GLOSSARY_HEADING.search(l.text) for l in doc.lines):
        return []
    undefined = [g.term for g in terms if not g.definition]
    if not undefined:
        return []
    first = next((l for l in doc.lines if l.text.strip()), doc.lines[0])
    return [_mk("C-GLOSSARY", first, first.text, "comprehensible", "minor",
                f"В документе нет глоссария; термины используются без определения: {', '.join(undefined[:6])}.",
                "Добавить раздел «Термины и определения» и закрепить один термин на понятие.", conf=0.7)]


ALL = [check_ranges, check_ac, check_period, check_coverage, check_param_types]


def run_checks(doc: Document) -> list[Finding]:
    ctx = build_ctx(doc)
    out: list[Finding] = []
    for rule in ALL:
        out.extend(rule(ctx))
    return out


# ---------------- facts (deterministic entity extraction, always verifiable) ----------------
TIME_RULE = re.compile(r"в\s+течение\s+\S+(?:\s+\S+){0,4}|не\s+(?:позднее|более)\s+\d+\s*\S+|календарн\w+\s+месяц\w*|"
                       r"за\s+календарн\w+\s+\w+|по\s+(?:времени\s+)?(?:Алматы|Астан\w*)|в\s+Алматы", re.I)


def extract_facts(doc: Document) -> list[Fact]:
    facts: list[Fact] = []
    seen: set[tuple[int, str]] = set()
    for ln in _body(doc):
        t = ln.text
        rg_spans = []
        for rg in ranges(t):
            if CURRENCY_CONTEXT.search(t):
                facts.append(Fact(kind="range", quote=rg.raw, anchor=ln.anchor(), line=ln.no, value=f"{rg.lo}..{rg.hi}"))
                rg_spans.append((rg.start, rg.end))
        for a in amounts(t, with_unit_only=True):
            if any(s <= a.start < e for s, e in rg_spans) or (ln.no, a.raw) in seen:
                continue
            seen.add((ln.no, a.raw))
            facts.append(Fact(kind="amount", quote=a.raw, anchor=ln.anchor(), line=ln.no, value=str(a.value), unit=a.unit))
        for d in dates(t):
            facts.append(Fact(kind="date", quote=d.raw, anchor=ln.anchor(), line=ln.no,
                              value=f"{d.day:02d}.{d.month:02d}" + (f" {d.time}" if d.time else "")))
        for m in TIME_RULE.finditer(t):
            facts.append(Fact(kind="time_rule", quote=m.group(0).strip(" .,"), anchor=ln.anchor(), line=ln.no))
        if re.search(r"тиын\w*|в\s+тенге", t, re.I) and not t.strip().startswith("|"):
            for m in re.finditer(r"(?:\w+\s+){0,3}(?:в\s+тиынах|в\s+тенге)", t, re.I):
                facts.append(Fact(kind="unit", quote=m.group(0).strip(), anchor=ln.anchor(), line=ln.no))
    return facts


def attach_fact_status(facts: list[Fact], findings: list[Finding]) -> None:
    by_line: dict[int, list[str]] = {}
    for f in findings:
        m = re.search(r"L(\d+)", f.location)
        if m:
            by_line.setdefault(int(m.group(1)), []).append(f.id)
    for fa in facts:
        ids = by_line.get(fa.line, [])
        fa.status = ("замечания на этой строке: " + ", ".join(ids[:4])) if ids else "проверено, расхождений нет"


def facts_sheet(facts: list[Fact], limit: int = 60) -> str:
    """Compact fact list passed to the LLM instead of re-sending the whole document."""
    return "\n".join(f"- {f.kind}: «{f.quote}» {f.anchor}" for f in facts[:limit])
