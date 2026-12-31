"""Entity cross-checks, unified findings, score, search index. Synthetic documents only (no gold leakage)."""
import json

from reqcheck.checks import extract_facts, run_checks, split_glossary
from reqcheck.ingest.document import build_document, section_label
from reqcheck.ingest.parsers import parse_text
from reqcheck.lint import run_lint
from reqcheck.render.score import quality_score
from reqcheck.review import context_for, suspicious
from reqcheck.schemas import Finding, GlossaryTerm, Requirement
from reqcheck.verify import verify_quotes

SPEC = """# Бонусный баланс
## Функциональные требования
* **FR-1.** Участник выбирает лимит бонусов от 200 до 8 000 ₸.
* **FR-2.** Период считается по дате авторизации, время по Астане. Штрафы не учитываются.
* **FR-3.** Отмена брони восстанавливает бонусы прежнего уровня.
## Критерии приёмки
| Предусловие | Шаг | Результат |
| :--- | :--- | :--- |
| Баланс 2 400 ₸, лимит 3 000 ₸ | Начислить 600 ₸ | Баланс 3 000 ₸, пришло уведомление |
| Баланс 2 400 ₸, лимит 3 000 ₸ | Начислить 70 ₸ | Баланс 2 500 ₸ |
| Баланс 2 400 ₸, лимит 3 000 ₸ | Подарить 70 ₸ | Баланс 2 400 ₸ |
| Баланс 2 400 ₸, лимит 3 000 ₸ | Удержать штрафы 70 ₸ | Баланс 2 400 ₸, уведомление не отправляется |
| Авторизация 30 июня в 22:40 на 15 ₸ | Обработать 1 июля в 06:10 по Астане | Баланс за июль больше на 15 ₸ |
## API
| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `cap` | integer | 200–8 000 тенге |
## Ответ
| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `cap` | string | лимит |
## Согласование
| Роль | ФИО | Подпись |
| :--- | :--- | :--- |
| | | |
## Тестирование
### Тест-план
заполняется позже
"""


def doc(text=SPEC):
    return build_document("t.md", parse_text(text), "h", "md")


def by_rule(findings, rule):
    return [f for f in findings if f.rule == rule]


def test_range_duplicate_and_conflict():
    fs = run_checks(doc())
    assert by_rule(fs, "C-RANGE-DUP") and not by_rule(fs, "C-RANGE-CONFLICT")
    fs = run_checks(doc(SPEC.replace("| 200–8 000 тенге |", "| 200–9 500 тенге |")))
    assert by_rule(fs, "C-RANGE-CONFLICT")[0].severity == "critical"


def test_ac_arithmetic_and_exclusions():
    fs = by_rule(run_checks(doc()), "C-AC-ARITH")
    lines = {f.location for f in fs}
    assert any("L10" in l for l in lines)        # 2 400 + 70 != 2 500
    assert any("L11" in l for l in lines)        # "Подарить" not counted, no exclusion rule
    assert not any("L12" in l for l in lines)    # penalties are excluded by FR-2 → consistent


def test_negative_assertion_required_below_threshold():
    fs = by_rule(run_checks(doc()), "C-AC-NEGATIVE")
    assert any("L11" in f.location for f in fs)
    assert not any("L12" in f.location for f in fs)  # "уведомление не отправляется" present


def test_ac_step_with_two_amounts_uses_the_matching_one():
    spec = SPEC.replace("Начислить 600 ₸", "Оплатить 5 600 ₸, начислить 600 ₸")
    assert not any("L9]" in f.location for f in by_rule(run_checks(doc(spec)), "C-AC-ARITH"))


def test_no_notification_rule_without_notifications_in_the_spec():
    spec = SPEC.replace(", пришло уведомление", "").replace(", уведомление не отправляется", "")
    assert not by_rule(run_checks(doc(spec)), "C-AC-NEGATIVE")


def test_boundaries_not_covered():
    f = by_rule(run_checks(doc()), "C-AC-BOUNDARY")[0]
    assert "199" in f.why and "8 001" in f.why


def test_period_boundary_contradiction():
    fs = by_rule(run_checks(doc()), "C-PERIOD")
    crit = [f for f in fs if f.severity == "critical"]
    assert crit and "июнь" in crit[0].why and "июль" in crit[0].why
    tz = [f for f in fs if f.criterion == "unambiguous"]
    assert tz  # «30 июня в 22:40» has no time zone in its cell
    no_rule = run_checks(doc(SPEC.replace("Период считается по дате авторизации, время по Астане. ", "")))
    assert any(f.rule == "C-PERIOD" and f.criterion == "complete" for f in no_rule)


def test_param_type_mismatch():
    f = by_rule(run_checks(doc()), "C-PARAM-TYPE")[0]
    assert "cap" in f.why and "integer" in f.why


def test_ac_coverage_reports_refund_rule():
    fs = by_rule(run_checks(doc()), "C-AC-COVERAGE")
    assert any("FR-3" in f.why for f in fs)


def test_empty_sections_structured_and_deduplicated():
    fs = run_lint(doc())
    empty = {f.quote: f.severity for f in by_rule(fs, "L-EMPTY-SECTION")}
    assert empty.get("Согласование") == "major"       # header-only table
    assert empty.get("Тестирование") == "critical"    # only a sub-heading + placeholder
    assert "Тест-план" not in empty                   # reported once, at the top
    assert not any(f.rule == "L-PLACEHOLDER" and "L35" in f.location for f in fs)
    assert "Функциональные требования" not in empty


def test_facts_are_verbatim_and_located():
    d = doc()
    facts = extract_facts(d)
    assert any(f.kind == "range" and f.value == "200..8000" for f in facts)
    assert any(f.kind == "date" and f.value == "30.06 22:40" for f in facts)
    for f in facts:
        assert d.locate(f.quote)[0] >= 90, f


def test_verbatim_quote_after_fuzzy_match_and_number_normalization():
    d = doc()
    f = Finding(origin="req_review", scope="set", criterion="unambiguous", severity="minor",
                quote="участник выбирает лимит бонусов от 200 до 8000 ₸", location="[L1]", why="x")
    kept, _ = verify_quotes(d, [f])
    assert kept and kept[0].location.endswith("L3]")
    assert "Участник выбирает" in kept[0].quote and "8 000" in kept[0].quote  # source case and digit grouping


def test_section_label_not_cut_mid_word():
    assert section_label("Нефункциональные требования", "") == "Нефункциональные требования"
    long = section_label("Очень длинный заголовок раздела " * 4, "")
    assert long.endswith("…") and " " in long and len(long) <= 62


def test_glossary_split():
    dom, ident = split_glossary([GlossaryTerm(term="Лимит"), GlossaryTerm(term="LimitsController"),
                                 GlossaryTerm(term="card_id")])
    assert [g.term for g in dom] == ["Лимит"] and len(ident) == 2


def test_score_bounds_and_critical_cap():
    clean = quality_score([], 10)
    assert clean.total == 100 and clean.grade == "A"
    one_crit = quality_score([Finding(origin="lint", scope="set", criterion="consistent", severity="critical",
                                      quote="q", location="[L1]", why="x", confidence=0.1)], 50)
    assert one_crit.total <= 69 and "противоречие" in one_crit.by_type


def test_context_only_relevant_sections_and_fast_triage():
    d = doc()
    ctx = context_for(d, ["[§Функциональные требования L3]"], "- range: «200–8 000»")
    assert "FR-1" in ctx and "Подарить" not in ctx and "СПРАВКА" in ctx
    reqs = [Requirement(report_id="R-001", type="functional", quote="Участник выбирает лимит бонусов от 200", anchor="[L3]", wording="w"),
            Requirement(report_id="R-002", type="functional", quote="Приложение показывает экран", anchor="[L4]", wording="w")]
    picked, skipped = suspicious(reqs, [])
    assert [r.report_id for r in picked] == ["R-001"] and [r.report_id for r in skipped] == ["R-002"]


def test_unified_json(tmp_path):
    from reqcheck.config import Settings
    from reqcheck.llm.mock import MockClient
    from reqcheck.pipeline import run
    p = tmp_path / "spec.md"
    p.write_text(SPEC, encoding="utf-8")
    rep = run(p, tmp_path / "r.md", settings=Settings(api_key="", model="mock", rpm=1000, cache_dir=tmp_path / "c"),
              llm=MockClient(), write_docx=False)
    data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    one = data["findings_unified"][0]
    assert {"type", "severity", "quote", "location", "reason", "fix"} <= set(one)
    assert 0 <= rep.score.total <= 100
    md = (tmp_path / "r.md").read_text(encoding="utf-8")
    assert "Индекс качества" in md and "Полнота прогона" in md and "Статус проверки" in md
