from reqcheck.ingest import ingest
from reqcheck.ingest.document import build_document
from reqcheck.ingest.parsers import parse_text
from reqcheck.lint import run_lint
from tests.conftest import SAMPLE


def doc_from(text):
    return build_document("t.md", parse_text(text), "h", "md")


def rules(text):
    return {f.rule for f in run_lint(doc_from(text))}


def test_weak_words():
    assert "L-WEAK" in rules("# 1. A\nСистема должна работать быстро и при необходимости уведомлять.")


def test_placeholders():
    # a section whose only content is a placeholder is reported once, as an empty section (not twice)
    assert "L-EMPTY-SECTION" in rules("# 5. Тесты\nЗаполняются позже.")
    assert "L-PLACEHOLDER" not in rules("# 5. Тесты\nЗаполняются позже.")
    assert "L-PLACEHOLDER" in rules("# 5. Тесты\nКейс 1 описан. Остальное заполняются позже.")
    assert "L-PLACEHOLDER" in rules("# 1. A\nОдобрено: Да / Нет")


def test_nfr_without_target_and_without_measure():
    assert "L-NFR-TARGET" in rules("# 3. НФТ\nСистема должна иметь высокую производительность.")
    assert "L-NFR-TARGET" in rules("# 3. НФТ\nNFR-3. Доступность должна быть высокой.")  # ID digit is not a target
    assert "L-NFR-MEASURE" in rules("# 3. НФТ\nУведомление должно доставляться в течение минуты.")
    assert "L-NFR-MEASURE" not in rules("# 3. НФТ\nВремя отклика должно быть p95 ≤ 2 секунд при нагрузке 100 rps.")


def test_andor_and_singular():
    r = rules("# 1. A\nСистема должна хранить и/или удалять. Система должна хранить данные и должна их шифровать.")
    assert {"L-ANDOR", "L-SINGULAR"} <= r


def test_units_mix():
    assert "L-UNITS" in rules("# 1. A\nСумма в тиынах.\nПорог в тенге.")


def test_http_side_effect_and_status():
    text = "# 4.1 Сохранение лимита\nGET /api/limit?amount=10\n# 4.2 Коды\n403 Forbidden — ресурс не найден\n200 OK и 201 Created — успех"
    r = rules(text)
    assert {"L-HTTP-SIDEEFFECT", "L-QUERY-WRITE", "L-STATUS-MISMATCH"} <= r


def test_terminology_drift():
    assert "L-TERM" in rules("# 1. A\nКлиент задаёт лимит.\nПользователь видит порог.")


def test_empty_section():
    assert "L-EMPTY-SECTION" in rules("# 1. Пустой\n# 2. Следующий\nТекст.")


def test_clean_text_has_few_findings():
    r = rules("# 1. Цель\nВерсия 1.0, дата 2026-01-01, согласующие: Иванов.\n"
              "Система должна сохранять порог p95 ≤ 2 секунд при нагрузке 100 rps.")
    assert "L-WEAK" not in r and "L-PLACEHOLDER" not in r


def test_every_lint_quote_is_locatable():
    d = ingest(SAMPLE)
    findings = run_lint(d)
    assert findings
    for f in findings:
        score, anchor, _ = d.locate(f.quote)
        assert score >= 90, (f.rule, f.quote)
        assert anchor == f.location or anchor
