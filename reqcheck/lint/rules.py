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


WEAK_C = [(re.compile(p, re.I), label, sev) for p, label, sev in WEAK]
WEAK_ANY = re.compile("|".join(f"(?:{p})" for p, _, _ in WEAK), re.I)  # one pass per line as a pre-filter


def rule_weak_words(doc: Document) -> list[Finding]:
    out = []
    for ln in _body_lines(doc):
        if not WEAK_ANY.search(ln.text):
            continue
        for rx, label, sev in WEAK_C:
            for m in rx.finditer(ln.text):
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


PLACEHOLDER_ANY = re.compile("|".join(f"(?:{p})" for p in PLACEHOLDER), re.I)


def rule_placeholders(doc: Document) -> list[Finding]:
    out = []
    unfilled_rows: list[Line] = []
    for ln in _body_lines(doc):
        t = ln.text
        if re.search(r"\bДа\s*/\s*Нет\b", t) and t.strip().startswith("|"):
            unfilled_rows.append(ln)  # aggregated below: one finding for the whole checklist
            continue
        hit = None
        for pat in (PLACEHOLDER if PLACEHOLDER_ANY.search(t) else ()):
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
        cells = [c.strip() for c in t.split("|")[1:-1]] if t.strip().startswith("|") else []
        if len(cells) == 2 and cells[1] in ("—", "-", "–"):  # key/value row with an empty value
            out.append(_mk("L-PLACEHOLDER", ln, t.strip(" |")[:160], "complete", "major",
                           f"Поле «{cells[0].strip('* ')}» не заполнено (прочерк вместо значения).",
                           "Заполнить значение или указать, что оно не требуется, с обоснованием."))
        else:
            m = re.search(r"\b[A-Za-z][\w ]{1,20}:\s*—(?=[\s.|]|$)", t)
            if m:
                out.append(_mk("L-PLACEHOLDER", ln, _snip(t, m.start(), m.end()), "complete", "major",
                               "Значение не заполнено (прочерк).", "Заполнить значение или явно указать, что оно не применимо."))
    if unfilled_rows:
        first = unfilled_rows[0]
        out.append(_mk(
            "L-PLACEHOLDER", first, first.text.strip(" |")[:160], "complete", "major",
            f"Чек-лист ревью не заполнен: в {len(unfilled_rows)} строках остался шаблонный выбор «Да / Нет» без отметок "
            f"(последняя строка — {unfilled_rows[-1].anchor()}).",
            "Проставить ответ и примечание по каждому пункту чек-листа; без этого нельзя подтвердить готовность требований."))
    for ln in _body_lines(doc):
        m = re.search(r"\b(Дата|Версия|Согласующи\w*|Утвердил\w*|Автор)\s*:\s*(—|-|–|\s*$)", ln.text, re.I)
        if m:
            out.append(_mk("L-PLACEHOLDER", ln, _snip(ln.text, m.start(), m.end()), "complete", "major",
                           f"Поле «{m.group(1)}» не заполнено.", "Заполнить метаданные документа."))
    # approvers/signature table with only empty data rows
    for i, ln in enumerate(doc.lines):
        if re.search(r"Подпись|ФИО", ln.text) and ln.text.strip().startswith("|"):
            rows = []
            for nxt in doc.lines[i + 1:]:
                if not nxt.text.strip().startswith("|"):
                    break
                if TABLE_SEP.match(nxt.text.strip()):
                    continue
                rows.append(nxt.text)
            if rows and all(not c.strip() for r in rows for c in r.split("|")[1:-1]):
                out.append(_mk("L-PLACEHOLDER", ln, ln.text.strip(" |")[:160], "complete", "major",
                               "Таблица согласующих не содержит ни одной записи: ответственные не названы, согласование не зафиксировано.",
                               "Указать подразделения, ФИО и подписи/дату согласования."))
    return out


# ---------------- NFR without numeric target ----------------
NFR_KW = re.compile(
    r"\b(в\s+течение|время\s+(?:отклика|обработки|доставки)|производительн\w*|доступност\w*|нагрузк\w*|"
    r"пропускн\w*|задержк\w*|отклик\w*|latency|throughput|availability|uptime|sla)\b", re.I)
HAS_NUM = re.compile(r"\d")
REQ_ID = re.compile(r"\b[A-Za-zА-Яа-я]{1,4}-\d+(?:\.\d+)*")  # "NFR-3": the digit is an ID, not a target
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
        if not HAS_NUM.search(REQ_ID.sub("", t)) and not TIME_WORD.search(t):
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
    api_sections = {sec for sec, lines in doc.section_lines().items()   # computed once, not per line (was O(n²))
                    if API_SECTION.search(" ".join(l.text for l in lines if l.is_heading))}
    for ln in _body_lines(doc):
        if not MODAL.search(ln.text):
            continue
        if ln.section in api_sections:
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


def rule_rest_contract(doc: Document) -> list[Finding]:
    """Method/side-effect and Content-Type/body consistency in API description tables."""
    out = []
    by_section = doc.section_lines()
    for ln in _body_lines(doc):
        m = re.search(r"\|\s*\**(?:REST\s*type|HTTP\s*method|Метод)\**\s*\|\s*(GET|HEAD)\s*\|", ln.text, re.I)
        if m and not HTTP_LINE.search(ln.text):
            sec = by_section.get(ln.section, [])
            wtxt = " ".join(l.text for l in sec if l.no != ln.no)
            ww = WRITE_WORDS.search(wtxt) or re.search(r"save\w*|set\w*", wtxt, re.I)
            if ww:
                out.append(_mk(
                    "L-HTTP-SIDEEFFECT", ln, _snip(ln.text, m.start(), m.end(), 25), "correct", "critical",
                    f"Указан безопасный метод {m.group(1).upper()}, но в описании метода есть изменение состояния («{ww.group(0)}»). "
                    f"GET не должен иметь побочных эффектов (кэширование, префетч, повторы).",
                    "Использовать POST/PUT/PATCH для сохранения, GET — только для чтения; данные изменения передавать в теле запроса."))
        m = re.search(r"Content-Type\**\s*:?\**\s*`?(application/json)`?", ln.text, re.I)
        if m:
            sec = by_section.get(ln.section, [])
            nb = next((l for l in sec if re.search(r"тело\s+не\s+используется|body\s+(?:is\s+)?not\s+used|без\s+тела", l.text, re.I)), None)
            if nb:
                out.append(_mk(
                    "L-CONTENT-TYPE", ln, _snip(ln.text, m.start(), m.end(), 15), "consistent", "minor",
                    f"Заявлен Content-Type {m.group(1)}, но тело запроса не используется ({nb.anchor()}): заголовок бессмыслен и вводит в заблуждение.",
                    "Убрать Content-Type для запроса без тела либо описать тело запроса."))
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
                follow = [l.text for l in doc.around(ln.no + 1, 0, 3) if l.text.strip() and not l.is_heading]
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
            # foreign-code wording in the description of this code (with or without own wording)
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
PLACEHOLDER_ONLY = re.compile(r"^\W*(?:TBD|TODO|tbd|-|—|–|\.\.\.|…|заполня\w+.*|будет\s+(?:заполнен|определен)\w*.*|"
                              r"уточня\w+.*|позже\.?|n/?a)\W*$", re.I)
SEV_BY_TITLE = [
    (re.compile(r"тестир|при[её]мк|acceptance|test", re.I), "critical",
     "Нет информации для тестирования/приёмки: результат разработки нечем проверить.",
     "Описать тестовые сценарии и критерии приёмки (позитивные, негативные, граничные) или сослаться на них."),
    (re.compile(r"согласу|утвержд|подпис|approv", re.I), "major",
     "Согласование не зафиксировано: не названы ответственные, документ нельзя считать утверждённым.",
     "Заполнить подразделения, ФИО ответственных и отметки о согласовании."),
    (re.compile(r"нефункц|nfr|безопасн|security|производ", re.I), "major",
     "Нефункциональные требования/ограничения отсутствуют: качество и безопасность не заданы.",
     "Задать измеримые НФТ (время, нагрузка, доступность, ИБ) с методом проверки."),
]


def _is_empty_table_row(t: str) -> bool:
    return t.startswith("|") and not any(c.strip() for c in t.strip().strip("|").split("|"))


def find_empty_sections(doc: Document) -> list[tuple[Line, str, str, str, list[Line]]]:
    """Topmost sections whose whole subtree holds no content: only sub-headings, placeholders, table headers
    with empty rows. Returns (heading, severity, reason, fix, subtree lines). Memoized per document."""
    cached = getattr(doc, "_empty_cache", None)
    if cached is not None:
        return cached
    out = []
    covered_until = -1
    lines = doc.lines
    for i, ln in enumerate(lines):
        if not ln.is_heading or ln.no <= covered_until:
            continue
        sub = []
        for nxt in lines[i + 1:]:
            if nxt.is_heading and nxt.level <= ln.level:
                break
            t0 = nxt.text.strip()
            if t0 and not nxt.is_heading and not t0.startswith("|") and not PLACEHOLDER_ONLY.match(t0):
                sub = None  # real content found: no need to walk the rest of the subtree
                break
            sub.append(nxt)
        if sub is None:
            continue
        content = []
        tbl: list[str] = []
        for x in sub + [Line(0, "", "")]:
            t = x.text.strip()
            if t.startswith("|"):
                if not TABLE_SEP.match(t):
                    tbl.append(t)
                continue
            if tbl:  # table block ended: a header with only empty data rows carries no content
                # header-only table or header + empty rows ("| | |" also matches TABLE_SEP) = no content
                if len(tbl) > 1 and not all(_is_empty_table_row(r) for r in tbl[1:]):
                    content.append("table")
                tbl = []
            if not t or x.is_heading or PLACEHOLDER_ONLY.match(t):
                continue
            content.append(t)
        if content:
            continue
        sev, reason, fix = "major", "Раздел объявлен, но не содержит содержательного текста (пусто или заглушка).", \
            "Заполнить раздел или удалить его, указав причину («не применимо, потому что …»)."
        for rx, s2, r2, f2 in SEV_BY_TITLE:
            if rx.search(ln.text):
                sev, reason, fix = s2, r2, f2
                break
        out.append((ln, sev, reason, fix, sub))
        covered_until = sub[-1].no if sub else ln.no
    doc._empty_cache = out  # type: ignore[attr-defined]
    return out


def rule_empty_sections(doc: Document) -> list[Finding]:
    return [_mk("L-EMPTY-SECTION", ln, ln.text.strip(), "complete", sev, reason, fix)
            for ln, sev, reason, fix, _ in find_empty_sections(doc)]


ALL_RULES = [rule_weak_words, rule_placeholders, rule_nfr, rule_units, rule_andor, rule_singular,
             rule_impl, rule_terms, rule_meta, rule_http, rule_rest_contract, rule_status, rule_empty_sections]


def run_lint(doc: Document) -> list[Finding]:
    out: list[Finding] = []
    for rule in ALL_RULES:
        out.extend(rule(doc))
    # a placeholder inside a section already reported as empty is the same defect: keep one finding
    inside = {x.no for *_, sub in find_empty_sections(doc) for x in sub}
    out = [f for f in out if not (f.rule == "L-PLACEHOLDER" and _line(f.location) in inside)]
    from reqcheck.checks import run_checks  # entity cross-checks (ranges, AC arithmetic, period, coverage, types)
    out.extend(run_checks(doc))
    return out


def _line(loc: str) -> int:
    m = re.search(r"L(\d+)", loc)
    return int(m.group(1)) if m else -1
