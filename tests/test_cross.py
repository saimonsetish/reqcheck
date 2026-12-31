"""Two reviewers: independence, agreement, refutation with evidence, duplicates, failures."""
import json

import httpx
import pytest

from reqcheck.config import Settings
from reqcheck.llm.mock import MockClient
from reqcheck.llm.openai_compat import OpenAICompatClient
from reqcheck.pipeline import run
from reqcheck.schemas import CriticResult, CrossResult, CrossVerdict, SetFinding, SetReview

SPEC = """# Доставка
Версия 1.0, дата 2027-01-01, согласующие: склад.
## 1. Правила
FR-1. Курьер ждёт получателя 15 минут.
Отмена заказа бесплатна.
Адрес меняется до передачи курьеру.
Оплата принимается картой.
"""


def finding(quote, line, why="дефект", crit="complete", sev="critical"):
    return SetFinding(criterion=crit, severity=sev, quote=quote, anchor=f"[§1 L{line}]", why=why, fix="исправить")


class Model(MockClient):
    def __init__(self, name, findings, cross=None):
        self.prompts = []

        def answer(prompt):
            self.prompts.append(prompt)
            return cross(prompt) if callable(cross) else CrossResult(verdicts=[])
        super().__init__({"review_set": lambda p: SetReview(findings=findings), "crosscheck": answer,
                          "critic": lambda p: CriticResult(verdicts=[])})
        self.model = name


def go(tmp_path, a, b):
    spec = tmp_path / "s.md"
    spec.write_text(SPEC, encoding="utf-8")
    s = Settings(api_key="", model="m", rpm=1000, cache_dir=tmp_path / "c")
    rep = run(spec, tmp_path / "r.md", settings=s, llm=a, second_llm=b, use_cache=False, write_docx=False)
    return rep, (tmp_path / "r.md").read_text(encoding="utf-8")


def verdict_for(quote, **kw):
    def answer(prompt):
        todo = json.loads(prompt.split("ПРОВЕРИТЬ:\n")[1].split("\n\nОСТАЛЬНЫЕ")[0])
        return CrossResult(verdicts=[CrossVerdict(finding_id=f["finding_id"], **kw) for f in todo if quote in f["quote"]])
    return answer


def get(rep, quote):
    return next(f for f in rep.findings if quote in f.quote and set(f.found_by) != {"код"})


def test_same_finding_from_both_models_is_confirmed(tmp_path):
    q = "Отмена заказа бесплатна"
    rep, md = go(tmp_path, Model("A", [finding(q, 5)]), Model("B", [finding(q, 5)]))
    f = get(rep, q)
    assert f.found_by == ["A", "B"] and f.review == "confirmed"
    assert "нашли: A, B; подтверждено" in md and "A + B" in md


def test_each_model_gets_only_the_other_ones_findings(tmp_path):
    a, b = Model("A", [finding("Отмена заказа бесплатна", 5)]), Model("B", [finding("Оплата принимается картой", 7)])
    rep, _ = go(tmp_path, a, b)
    todo_a = a.prompts[0].split("ПРОВЕРИТЬ:")[1].split("ОСТАЛЬНЫЕ")[0]
    assert "Оплата принимается" in todo_a and "Отмена заказа" not in todo_a
    assert get(rep, "Оплата").review == "single"  # nobody confirmed it, but it is not lost


def test_refutation_needs_a_real_quote(tmp_path):
    a = Model("A", [finding("Отмена заказа бесплатна", 5), finding("Оплата принимается картой", 7)])

    def cross(prompt):
        good = verdict_for("Отмена", verdict="refuted", counter_quote="Адрес меняется до передачи курьеру", reason="есть правило")
        fake = verdict_for("Оплата", verdict="refuted", counter_quote="Адрес меняется после передачи курьеру", reason="есть")
        return CrossResult(verdicts=good(prompt).verdicts + fake(prompt).verdicts)
    rep, md = go(tmp_path, a, Model("B", [], cross))
    assert get(rep, "Отмена").review == "disputed" and "Возражение второй модели: есть правило" in md
    assert get(rep, "Оплата").review == "single"  # the counter-quote was altered, so it does not count


def test_disputed_finding_does_not_decide_the_verdict(tmp_path):
    a = [finding("Отмена заказа бесплатна", 5, crit="consistent")]
    alone, _ = go(tmp_path, Model("A", a), Model("B", []))
    cross = verdict_for("Отмена", verdict="refuted", counter_quote="Курьер ждёт получателя 15 минут", reason="нет")
    disputed, md = go(tmp_path, Model("A", a), Model("B", [], cross))
    assert alone.verdict == "NO-GO" and disputed.verdict != "NO-GO"
    assert disputed.score.total > alone.score.total and "Спорных" in md


def test_duplicate_in_other_words_is_merged_once(tmp_path):
    a = Model("A", [finding("Отмена заказа бесплатна", 5)])
    b = Model("B", [finding("Курьер ждёт получателя 15 минут", 4)])
    ids = {}

    def cross(prompt):
        todo, rest = (json.loads(x) for x in prompt.split("ПРОВЕРИТЬ:\n")[1].split(
            "\n\nОСТАЛЬНЫЕ ЗАМЕЧАНИЯ (только для поиска дубликатов):\n"))
        other = next(f for f in rest if "Отмена" in f["quote"] or "Курьер" in f["quote"])
        ids.update({todo[0]["finding_id"]: other["finding_id"]})
        return CrossResult(verdicts=[CrossVerdict(finding_id=todo[0]["finding_id"], verdict="confirmed",
                                                  duplicate_of=other["finding_id"])])
    a.handlers["crosscheck"] = b.handlers["crosscheck"] = cross  # both name each other
    rep, _ = go(tmp_path, a, b)
    left = [f for f in rep.findings if {"A", "B"} & set(f.found_by)]
    assert len(ids) == 2 and len(left) == 1 and {"A", "B"} <= set(left[0].found_by)


def test_failed_second_model_does_not_lose_the_report(tmp_path):
    def boom(prompt):
        raise RuntimeError("quota")
    b = Model("B", [])
    b.handlers = {"review_set": boom, "crosscheck": boom, "review_requirements": boom}
    rep, _ = go(tmp_path, Model("A", [finding("Отмена заказа бесплатна", 5)]), b)
    assert get(rep, "Отмена").review == "single" and any("B" in u for u in rep.unchecked)


def client(handler, **kw):
    return OpenAICompatClient(kw.pop("url", "https://llm.test/v1"), "k", "m", rpm=100000, transport=httpx.MockTransport(handler))


def reply(content, finish="stop"):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish}],
                                     "usage": {"prompt_tokens": 5, "completion_tokens": 2}})


def test_openai_client_falls_back_when_schema_mode_is_unsupported():
    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append((req.url.path, req.headers["authorization"], body["response_format"]["type"]))
        return httpx.Response(400, text="unsupported") if len(seen) == 1 else reply('```json\n{"verdicts": []}\n```')
    c = client(handler)
    assert c.generate(system="s", prompt="p", schema=CrossResult).verdicts == []
    assert seen == [("/v1/chat/completions", "Bearer k", "json_schema"), ("/v1/chat/completions", "Bearer k", "json_object")]
    assert (c.stats.calls, c.stats.prompt_tokens) == (1, 5)


def test_openai_client_does_not_retry_auth_errors_or_send_keys_over_http():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(401, text="bad key")
    with pytest.raises(RuntimeError, match="401"):
        client(handler).generate(system="s", prompt="p", schema=CrossResult)
    assert len(calls) == 1
    with pytest.raises(RuntimeError, match="https"):
        client(handler, url="http://example.test/v1")
    client(handler, url="http://localhost:11434/v1")
