"""Deterministic, Russian-aware lint. Every hit carries a verbatim quote + location.

Rules are generic (banking/FinTech requirements documents) — no document-specific logic.
"""
from __future__ import annotations

import re
from typing import Iterable

from reqcheck.ingest.document import Document, Line
from reqcheck.schemas import Finding

MODAL = re.compile(r"\b(должен|должна|должно|должны|обязан\w*|shall|must)\b", re.I)
TABLE_SEP = re.compile(r"^\s*\|?[\s:\-|]+\|?\s*$")


def _snip(text: str, start: int, end: int, pad: int = 60) -> str:
    """Verbatim slice of the source line around a match (always a substring of `text`)."""
    a = max(0, start - pad)
    b = min(len(text), end + pad)
    # snap to word boundaries so the quote reads naturally
    while a > 0 and not text[a - 1].isspace():
        a -= 1
    while b < len(text) and not text[b].isspace():
        b += 1
    return text[a:b].strip(" |")


def _mk(rule: str, ln: Line, quote: str, criterion: str, severity: str, why: str, fix: str) -> Finding:
    return Finding(origin="lint", scope="set", criterion=criterion, severity=severity,  # type: ignore[arg-type]
                   quote=quote, location=ln.anchor(), why=why, fix=fix, rule=rule, confidence=0.9)


def _body_lines(doc: Document) -> Iterable[Line]:
    for ln in doc.lines:
        t = ln.text.strip()
        if not t or ln.is_heading or TABLE_SEP.match(t):
            continue
        yield ln


# ---------------- weak / vague words ----------------
WEAK: list[tuple[str, str, str]] = [
    (r"\bбыстр\w*", "быстро/быстрый", "major"),
    (r"\bмаксимальн\w*\s+(?:прост|удобн|быстр|эффективн)\w*", "максимально …", "major"),
    (r"\b(?:при|по|в\s+случае)\s+(?:необходимост|возможност)\w*", "при необходимости", "major"),
    (r"\bи\s+т\.\s?д\.|\bи\s+т\.\s?п\.|\bи\s+др\.|\bи\s+другие\b|\bи\s+прочие\b|\betc\.?\b", "открытый перечень (и т.д.)", "minor"),
    (r"\bкак\s+правило\b|\bобычно\b|\bв\s+большинстве\s+случаев\b", "как правило", "minor"),
    (r"\bудобн\w*|\bинтуитивн\w*|\buser-friendly\b", "удобный/интуитивный", "major"),
    (r"\bдостаточн\w*", "достаточный", "minor"),
    (r"\bпримерно\b|\bприблизительно\b|\bоколо\s+\d", "примерно", "minor"),
    (r"\bоптимальн\w*|\bэффективн\w*|\bнадёжн\w*|\bнадежн\w*|\bгибк\w*|\bсовременн\w*", "оценочное прилагательное", "minor"),
    (r"\bразумн\w*|\bадекватн\w*|\bнормальн\w*", "разумный/адекватный", "minor"),
    (r"\bнекоторы\w*|\bразличн\w*", "некоторые/различные", "minor"),
    (r"\bмгновенн\w*|\bбез\s+задержек\b|\bв\s+кратчайшие\s+сроки\b|\bсвоевременн\w*|\bв\s+реальном\s+времени\b", "время без числового значения", "major"),
    (r"\bfast\b|\bquickly\b|\bas\s+appropriate\b|\bapproximately\b", "weak word (EN)", "minor"),
]


def rule_weak_words(doc: Document) -> list[Finding]:
    out = []
    for ln in _body_lines(doc):
        for pat, label, sev in WEAK:
            for m in re.finditer(pat, ln.text, re.I):
                out.append(_mk(
                    "L-WEAK", ln, _snip(ln.text, m.start(), m.end()), "unambiguous", sev,
                    f"Нечёткая формулировка «{m.group(0).strip()}» ({label}): требование нельзя однозначно "
                    f"интерпретировать и проверить тестом.",
                    "Заменить измеримым критерием (число, единица, условие, способ измерения) или явным закрытым перечнем."))
    return out


# ---------------- placeholders ----------------
PLACEHOLDER = [
    r"\bTBD\b", r"\bTODO\b", r"\bFIXME\b", r"\?\?\?", r"будет\s+определен\w*", r"будут\s+определен\w*",
    r"\bзаполня\w+\s*\.{0,3}", r"\bзаполнить\b", r"\bуточня\w+", r"\bпозже\b",
    r"\bДа\s*/\s*Нет\b", r"☐|\[\s\]", r"<[^>]{1,40}>(?=\s*$)",
]


def rule_placeholders(doc: Document) -> list[Finding]:
    out = []
    for ln in _body_lines(doc):
        t = ln.text
        hit = None
        for pat in PLACEHOLDER:
            m = re.search(pat, t, re.I)
            if m:
                hit = (m.start(), m.end(), m.group(0))
                break
        if hit:
            out.append(_mk(
                "L-PLACEHOLDER", ln, _snip(t, hit[0], hit[1]), "complete", "major",
                f"Незаполненный фрагмент/заглушка («{hit[2].strip()}»): информация, необходимая для разработки "
                f"или тестирования, отсутствует.",
                "Заполнить раздел конкретным содержанием либо явно указать «не применимо» с обоснованием и владельца вопроса."))
            continue
        # empty / dash-only table cells
        cells = [c.strip() for c in t.split("|")[1:-1]] if t.strip().startswith("|") else []
        if cells and any(c in ("—", "-", "–", "") for c in cells[1:]) and len(cells) >= 2 \
                and not all(c in ("—", "-", "–", "") for c in cells):
            empties = [c for c in cells[1:] if c in ("—", "-", "–", "")]
            if empties:
                out.append(_mk(
                    "L-PLACEHOLDER", ln, t.strip(" |")[:160], "complete", "minor",
                    "В таблице есть пустая ячейка или прочерк: значение не задано.",
                    "Заполнить значение или указать, что оно не требуется, с обоснованием."))
    # header block: "Дата: —"
    for ln in _body_lines(doc):
        m = re.search(r"\b(Дата|Версия|Согласующи\w*|Утвердил\w*|Автор)\s*:\s*(—|-|–|\s*$)", ln.text, re.I)
        if m:
            out.append(_mk("L-PLACEHOLDER", ln, _snip(ln.text, m.start(), m.end()), "complete", "major",
                           f"Поле «{m.group(1)}» не заполнено.", "Заполнить метаданные документа."))
    return out


# ---------------- NFR without numeric target ----------------
NFR_KW = re.compile(
    r"\b(в\s+течение|время\s+(?:отклика|обработки|доставки)|производительн\w*|доступност\w*|нагрузк\w*|"
    r"пропускн\w*|задержк\w*|отклик\w*|latency|throughput|availability|uptime|sla)\b", re.I)
HAS_NUM = re.compile(r"\d")
PERCENTILE = re.compile(r"(p\s?9\d|перцентил\w*|percentile|9[05]\s?%|99[.,]\d+\s?%|rps|tps|запрос\w*\s+в\s+секунд|при\s+нагрузке|"
                        r"измеря\w*|точк\w*\s+измерения|от\s+момента|до\s+момента)", re.I)
TIME_WORD = re.compile(r"\b(секунд\w*|минут\w*|час\w*|мс|миллисекунд\w*|сутк\w*|дн(?:я|ей|ь))\b", re.I)


def rule_nfr(doc: Document) -> list[Finding]:
    out = []
    for ln in _body_lines(doc):
        t = ln.text
        m = NFR_KW.search(t)
        if not m:
            continue
        if not HAS_NUM.search(t) and not TIME_WORD.search(t):
            out.append(_mk(
                "L-NFR-TARGET", ln, _snip(t, m.start(), m.end()), "verifiable", "major",
                "Нефункциональное требование без числового целевого значения: невозможно определить, выполнено ли оно.",
                "Указать числовой порог, единицу, перцентиль (напр. p95), условия нагрузки и точки начала/конца измерения."))
        elif not PERCENTILE.search(t):
            out.append(_mk(
                "L-NFR-MEASURE", ln, _snip(t, m.start(), m.end()), "verifiable", "major",
                "Нефункциональное требование без перцентиля/нагрузки/точки измерения: «в течение N» "
                "неоднозначно (среднее? максимум? при какой нагрузке? от какого до какого события?).",
                "Задать метрику (например, p95 ≤ N с при X операций/с), начальное и конечное событие и способ измерения."))
    return out


# ---------------- units / currency ----------------
def rule_units(doc: Document) -> list[Finding]:
    out = []
    first: dict[str, tuple[Line, re.Match]] = {}
    pats = {
        "тиын": r"\bтиын\w*", "тенге": r"\bтенге\b|₸|\bKZT\b|\bтг\b",
        "usd": r"\bUSD\b|\bдоллар\w*|\$", "eur": r"\bEUR\b|\bевро\b|€", "rub": r"\bRUB\b|\bруб\w*",
    }
    for ln in _body_lines(doc):
        for k, p in pats.items():
            m = re.search(p, ln.text, re.I)
            if m and k not in first:
                first[k] = (ln, m)
    if "тиын" in first and "тенге" in first:
        ln, m = first["тиын"]
        ln2, m2 = first["тенге"]
        out.append(_mk(
            "L-UNITS", ln, _snip(ln.text, m.start(), m.end()), "consistent", "major",
            f"Смешение единиц суммы: «{m.group(0)}» здесь и «{m2.group(0)}» в {ln2.anchor()}. Не определены единица хранения, "
            f"правила округления и пересчёта.",
            "Зафиксировать единую единицу суммы для API/данных/UI, правила округления и формат отображения."))
    cur = [k for k in ("тенге", "usd", "eur", "rub") if k in first]
    if len(cur) >= 2 and not re.search(r"\bкурс\w*|конвертац\w*", doc.plain_text(), re.I):
        ln, m = first[cur[1]]
        out.append(_mk(
            "L-CURRENCY", ln, _snip(ln.text, m.start(), m.end()), "complete", "major",
            "В документе упомянуто несколько валют, но правило конвертации/курса не определено.",
            "Описать, как суммы в иностранной валюте приводятся к валюте порога (курс, момент фиксации, округление)."))
    return out


# ---------------- and/or, singularity ----------------
def rule_andor(doc: Document) -> list[Finding]:
    out = []
    for ln in _body_lines(doc):
        for m in re.finditer(r"\bи\s*/\s*или\b|\band\s*/\s*or\b", ln.text, re.I):
            out.append(_mk("L-ANDOR", ln, _snip(ln.text, m.start(), m.end()), "unambiguous", "major",
                           "Конструкция «и/или» допускает несколько трактовок (оба? любое? приоритет?).",
                           "Разделить на отдельные требования с однозначными условиями, когда применяется каждый вариант."))
    return out


def rule_singular(doc: Document) -> list[Finding]:
    out = []
    for ln in _body_lines(doc):
        for sent in re.split(r"(?<=[.;!?])\s+", ln.text):
            if len(MODAL.findall(sent)) >= 2:
                out.append(_mk("L-SINGULAR", ln, sent.strip(" |"), "singular", "minor",
                               "В одном предложении несколько «должен/shall»: требование не атомарно, его нельзя проверить отдельным тестом.",
                               "Разделить на отдельные требования по одному обязательству."))
    return out


# ---------------- implementation details ----------------
IMPL = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\b\s*/|\bSELECT\b|\bINSERT\b|\bUPDATE\s+\w+\s+SET\b|\bvarchar\b|"
                  r"\bтаблиц\w+\s+[A-Za-z_]+|\bполе\s+[A-Za-z_]{3,}|\bэндпоинт\w*|\bendpoint\b|\bJSON\b|\bMongoDB\b|\bPostgre\w*|\bKafka\b|\bRedis\b", re.I)
API_SECTION = re.compile(r"\b(API|REST|Swagger|OpenAPI|эндпоинт\w*|интеграц\w*|HTTP)\b", re.I)


def rule_impl(doc: Document) -> list[Finding]:
    out = []
    for ln in _body_lines(doc):
        if not MODAL.search(ln.text):
            continue
        sec_text = " ".join(l.text for l in doc.lines if l.section == ln.section and l.is_heading)
        if API_SECTION.search(sec_text):
            continue
        m = IMPL.search(ln.text)
        if m:
            out.append(_mk("L-IMPL", ln, _snip(ln.text, m.start(), m.end()), "appropriate", "minor",
                           f"В бизнес-требование просочились детали реализации («{m.group(0).strip()}»): "
                           f"требование должно описывать «что», а не «как».",
                           "Перенести технические детали в проектную документацию; в требовании оставить наблюдаемое поведение."))
    return out


# ---------------- terminology drift ----------------
TERM_GROUPS = {
    "порог суммы": [r"бюджет\w*", r"порог\w*", r"лимит\w*", r"\blimit\b", r"\bthreshold\b"],
    "актор-клиент": [r"клиент\w*", r"пользовател\w*", r"держател\w*\s+карт\w*", r"владел\w+\s+карт\w*", r"\buser\b", r"\bcustomer\b"],
    "финансовое событие": [r"покупк\w*", r"транзакц\w*", r"операци\w*", r"платеж\w*|платёж\w*"],
}


def rule_terms(doc: Document) -> list[Finding]:
    out = []
    body = list(_body_lines(doc))
    for group, pats in TERM_GROUPS.items():
        seen: list[tuple[str, Line, re.Match]] = []
        for pat in pats:
            for ln in body:
                m = re.search(pat, ln.text, re.I)
                if m:
                    seen.append((pat, ln, m))
                    break
        if len(seen) >= 2:
            first = seen[0]
            others = "; ".join(f"«{m.group(0)}» ({ln.anchor()})" for _, ln, m in seen[1:])
            sev = "major" if group == "порог суммы" else "minor"
            out.append(_mk(
                "L-TERM", first[1], _snip(first[1].text, first[2].start(), first[2].end()), "consistent", sev,
                f"Дрейф терминологии для понятия «{group}»: здесь «{first[2].group(0)}», а также {others}. "
                f"Неясно, это одно понятие или разные.",
                "Ввести глоссарий, закрепить один термин для каждого понятия и заменить синонимы по всему документу."))
    return out


# ---------------- metadata ----------------
def rule_meta(doc: Document) -> list[Finding]:
    head = "\n".join(l.text for l in doc.lines[:40])
    out = []
    anchor_line = next((l for l in doc.lines if l.text.strip()), doc.lines[0])
    for name, pat, text in [
        ("версия документа", r"верси\w+|\bv\d+(\.\d+)*\b|\brev\w*", "Не указана версия документа."),
        ("дата", r"\bдата\b|\d{1,2}[./]\d{1,2}[./]\d{2,4}|\d{4}-\d{2}-\d{2}", "Не указана дата документа."),
        ("согласующие", r"согласующ\w*|утвержд\w*|approv\w*|ответственн\w*", "Не указаны согласующие/утверждающие."),
    ]:
        if not re.search(pat, head, re.I):
            out.append(_mk("L-META", anchor_line, anchor_line.text.strip()[:120], "conforming", "minor",
                           f"{text} Невозможно отследить актуальность и ответственность за документ.",
                           f"Добавить в шапку: {name}."))
    return out


# ---------------- HTTP / status codes ----------------
WRITE_WORDS = re.compile(r"\b(сохран\w*|созда\w*|изменя\w*|обновл\w*|удал\w*|устан\w*|записы\w*|запис\w+|save\w*|update\w*|create\w*|delete\w*|persist\w*)\b", re.I)
HTTP_LINE = re.compile(r"\b(GET|HEAD|POST|PUT|PATCH|DELETE)\b\s+(/\S*)")


def rule_http(doc: Document) -> list[Finding]:
    out = []
    by_section = doc.section_lines()
    for ln in _body_lines(doc):
        m = HTTP_LINE.search(ln.text)
        if not m:
            continue
        method, path = m.group(1).upper(), m.group(2)
        window = [l for l in by_section.get(ln.section, []) if l.no >= ln.no - 3 or l.is_heading]
        wtxt = " ".join(l.text for l in window if l.no != ln.no)
        ww = WRITE_WORDS.search(wtxt)
        if method in ("GET", "HEAD") and ww:
            out.append(_mk(
                "L-HTTP-SIDEEFFECT", ln, _snip(ln.text, m.start(), m.end(), 20), "correct", "critical",
                f"Метод {method} должен быть безопасным и идемпотентным, но в этом же разделе описано изменение состояния («{ww.group(0)}»). "
                f"Это нарушает семантику HTTP, допускает побочные эффекты от кэширования/префетча.",
                "Использовать POST/PUT/PATCH для сохранения; GET оставить только для чтения. Параметры изменения передавать в теле запроса."))
            if re.search(r"\?\w+=", path):
                out.append(_mk(
                    "L-QUERY-WRITE", ln, _snip(ln.text, m.start(), m.end(), 20), "conforming", "major",
                    "Данные изменяющей операции передаются в query string: попадают в логи/историю, ограничены по длине.",
                    "Передавать значения в теле запроса; в URL оставить только идентификатор ресурса."))
    return out


STATUS_KW = {
    200: r"\bok\b|успешн\w*|\bsuccess\w*", 201: r"\bcreated\b|создан\w*", 204: r"no\s+content|без\s+содержимого",
    400: r"bad\s+request|некорректн\w*|невалидн\w*|неверн\w*\s+(?:запрос|формат|сумм)", 401: r"unauthori[sz]ed|не\s+авторизован\w*|не\s+аутентифицирован\w*",
    403: r"forbidden|запрещ\w*|нет\s+доступа|недостаточно\s+прав", 404: r"not\s+found|не\s+найден\w*",
    409: r"conflict|конфликт\w*", 422: r"unprocessable", 429: r"too\s+many|превышен\w*\s+лимит\w*\s+запрос",
    500: r"internal\s+(?:server\s+)?error|внутренн\w*\s+ошибк\w*",
}
CODE_AT = re.compile(r"(?:^|[\s|*`(#])(?P<code>200|201|204|400|401|403|404|409|422|429|500)(?=[\s|*`):—–\-.,]|$)")


def rule_status(doc: Document) -> list[Finding]:
    out = []
    doc_has_http = bool(re.search(r"\bHTTP\b|\bAPI\b|\bREST\b|Swagger|\bGET\b|\bPOST\b|статус\w*\s+код|код\w*\s+ответ", doc.plain_text(), re.I))
    if not doc_has_http:
        return out
    for ln in _body_lines(doc):
        for m in CODE_AT.finditer(ln.text):
            code = int(m.group("code"))
            tail = ln.text[m.end(): m.end() + 120]
            nxt = CODE_AT.search(tail)
            if nxt:  # description of this code ends where the next code starts
                tail = tail[: nxt.start()]
            rest = tail
            if len(tail.strip(" —–-:.|*`")) < 12:  # bare code heading: description is on the following lines
                follow = [l.text for l in doc.lines if ln.no < l.no <= ln.no + 4 and l.text.strip() and not l.is_heading]
                for ft in follow:
                    if CODE_AT.search(ft):
                        break
                    rest += " " + ft
            own = re.search(STATUS_KW[code], rest, re.I)
            foreign = [(c, re.search(p, rest, re.I)) for c, p in STATUS_KW.items() if c != code]
            foreign = [(c, fm) for c, fm in foreign if fm]
            if not foreign:
                continue
            c2, fm = foreign[0]
            if True:  # foreign-code wording in the description of this code (with or without own wording)
                out.append(_mk(
                    "L-STATUS-MISMATCH", ln, _snip(ln.text, m.start(), m.end() + 40, 20), "correct", "major",
                    f"Код {code} описан формулировкой, соответствующей {c2} («{fm.group(0)}»): код ответа и описание расходятся.",
                    f"Привести код и описание к одному значению (для «{fm.group(0)}» используется {c2})."))
                break
        # success + ERROR in the same line
        if re.search(r"\b200\b", ln.text) and re.search(r"\bERROR\b|\bошибк\w*", ln.text, re.I) and re.search(r"HTTP|статус|код", ln.text, re.I):
            m = re.search(r"\b200\b", ln.text)
            out.append(_mk("L-STATUS-ERROR200", ln, _snip(ln.text, m.start(), m.end(), 50), "consistent", "major",
                           "Успех (200) и ошибка (ERROR) сочетаются в одном ответе: клиент не может надёжно определить результат по коду.",
                           "Разделить: успех — 2xx, ошибки — 4xx/5xx с телом ошибки; описать единый контракт."))
    # multiple success codes defined for one operation
    for sec, lines in doc.section_lines().items():
        txt = " ".join(l.text for l in lines if not l.is_heading)
        codes = {int(c) for c in re.findall(r"\b(200|201)\b", txt)}
        if codes == {200, 201} and re.search(r"успех|success|\bok\b|created|создан", txt, re.I):
            ln = next(l for l in lines if re.search(r"\b(200|201)\b", l.text) and not l.is_heading)
            m = re.search(r"\b(200|201)\b", ln.text)
            out.append(_mk("L-STATUS-MULTI", ln, _snip(ln.text, m.start(), m.end(), 40), "unambiguous", "major",
                           "Для одной операции успехом названы одновременно 200 и 201: неясно, какой код ожидать и тестировать.",
                           "Определить один код успеха на операцию и условия, при которых возвращается другой."))
    return out


# ---------------- empty sections ----------------
def rule_empty_sections(doc: Document) -> list[Finding]:
    out = []
    lines = doc.lines
    for i, ln in enumerate(lines):
        if not ln.is_heading:
            continue
        body = []
        for nxt in lines[i + 1:]:
            if nxt.is_heading and nxt.level <= ln.level:
                break
            if nxt.is_heading:
                body.append("__sub__")
                break
            if nxt.text.strip():
                body.append(nxt.text.strip())
        if not body:
            out.append(_mk("L-EMPTY-SECTION", ln, ln.text.strip(), "complete", "major",
                           "Раздел объявлен, но не содержит текста.", "Заполнить раздел или удалить, указав причину."))
    return out


ALL_RULES = [rule_weak_words, rule_placeholders, rule_nfr, rule_units, rule_andor, rule_singular,
             rule_impl, rule_terms, rule_meta, rule_http, rule_status, rule_empty_sections]


def run_lint(doc: Document) -> list[Finding]:
    out: list[Finding] = []
    for rule in ALL_RULES:
        out.extend(rule(doc))
    return out
