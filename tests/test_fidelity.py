"""A quote that is similar to the source but says something else must not pass."""
import pytest

from reqcheck.ingest.document import build_document
from reqcheck.ingest.parsers import parse_text
from reqcheck.schemas import ChecklistRow, Finding
from reqcheck.verify import verify_checklist, verify_quotes

TEXT = """# 1. Доставка
Курьер ждёт получателя не более 15 минут у подъезда.
Отмена заказа не возвращает стоимость доставки.
Оплата доступна только после подтверждения адреса.
Клиент может изменить адрес до передачи заказа курьеру.
Минимальная сумма заказа составляет 2 000 ₸ для города.
Заказ весом от 5 до 20 кг доставляют в тот же день.
Заказ весом от 25 до 40 кг доставляют на следующий день.
404 — заказ не найден в системе.
Дата доставки согласуется с получателем заказа.
"""
DOC = build_document("t.md", parse_text(TEXT), "h", "md")


def check(quote, line=1, origin="req_review"):
    f = Finding(origin=origin, scope="set", criterion="consistent", severity="major", quote=quote,
                location=f"[§1 L{line}]", why="x")
    kept, _ = verify_quotes(DOC, [f])
    return kept[0] if kept else None


@pytest.mark.parametrize("quote", [
    "Курьер ждёт получателя не более 45 минут у подъезда",           # number changed
    "Курьер ждёт получателя более 15 минут у подъезда",              # negation removed
    "Отмена заказа возвращает стоимость доставки",
    "Клиент не может изменить адрес до передачи заказа курьеру",     # negation added
    "Оплата доступна только до подтверждения адреса",                # limit reversed
    "Оплата доступна после подтверждения адреса",                    # "only" removed
    "Клиент должен изменить адрес до передачи заказа курьеру",       # may -> must
    "Максимальная сумма заказа составляет 2 000 ₸ для города",       # antonym
    "403 — заказ не найден в системе",
    "возвращает стоимость доставки",                                 # verbatim, but cut right after "не"
    "да",                                                            # only a part of "Дата"
    "заказа",                                                        # common word, not on the stated line
    "—",
])
def test_misquote_is_dropped(quote):
    assert check(quote) is None


@pytest.mark.parametrize("quote,line", [
    ("Курьер ждет получателя не более 15 минут у подьезда", 2),      # ё and a typo
    ("курьер  ждёт получателя НЕ более 15 минут", 2),
    ("Минимальная сумма заказа составляет 2000 ₸ для города", 6),    # digit grouping
    ("Клиент может изменять адрес до передачи заказа курьеру", 5),   # another form of the word
    ("не возвращает стоимость доставки", 3),
    ("15 минут", 2),
    ("Заказ весом от 25 до 40 кг доставят на следующий день", 8),    # not its near-identical neighbour
])
def test_honest_quote_is_kept_at_its_line(quote, line):
    f = check(quote)
    assert f and f.location.endswith(f"L{line}]")


def test_repeated_word_is_accepted_on_the_stated_line():
    assert check("заказа", line=3).location.endswith("L3]")


def test_rules_may_quote_a_fragment_after_a_negation():
    assert check("возвращает стоимость доставки", line=3, origin="lint")


def test_checklist_quote_is_checked_too():
    rows = [ChecklistRow(item="a", answer="Да", justification="есть", quote="Дата доставки согласуется с получателем"),
            ChecklistRow(item="b", answer="Да", justification="есть", quote="Возврат денег за 3 дня")]
    verify_checklist(DOC, rows)
    assert rows[0].quote and not rows[1].quote and "удалена" in rows[1].justification
