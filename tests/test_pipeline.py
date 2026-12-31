from reqcheck.config import Settings
from reqcheck.llm.mock import MockClient
from reqcheck.pipeline import run
from reqcheck.schemas import (CriticResult, CriticVerdict, CriterionVerdict, ReqReview, ReqReviewBatch,
                              SetFinding, SetReview, Question, TestCase as TC)
from tests.conftest import SAMPLE

SECTIONS = ["## 1. Паспорт запуска", "## 2. Таблица нарезки", "## 3. Проверка каждого требования",
            "## 4. Проверка набора", "## 5. Итоги", "## 6. Вердикт"]


def settings(tmp_path):
    return Settings(api_key="", model="mock", rpm=1000, cache_dir=tmp_path / "cache")


def scripted():
    def review(prompt):
        return ReqReviewBatch(reviews=[ReqReview(report_id="R-004", verdicts=[
            CriterionVerdict(criterion="consistent", verdict="violation", severity="critical",
                             quote="не более одного напоминания о визите", why="противоречит соседнему правилу",
                             missing="приоритет правил", rewrite="Система должна … [уточнить]"),
            CriterionVerdict(criterion="verifiable", verdict="violation", severity="critical",
                             quote="Система должна шифровать данные AES-256", why="выдумано", missing="", rewrite=""),
        ])])

    def sets(prompt):
        return SetReview(
            findings=[SetFinding(criterion="complete", severity="major", quote="Заполняются...", anchor="[§5 L38]",
                                 related_ids=[], why="нет тестов", fix="описать тесты")],
            questions=[Question(owner="qa", question="Какие граничные значения?", anchor="[§5 L38]")],
            test_cases=[TC(title="Граница окна записи", kind="boundary", steps="N-1/N/N+1", expected="запись на N-й день")])

    def critic(prompt):
        return CriticResult(verdicts=[], missed=[SetFinding(criterion="complete", severity="critical",
                            quote="Нет такой цитаты в документе", anchor="[§1 L1]", why="x", fix="y")])
    return MockClient({"review_requirements": review, "review_set": sets, "critic": critic})


def test_e2e_sections_and_verification(tmp_path):
    out = tmp_path / "r" / "report.md"
    rep = run(SAMPLE, out, settings=settings(tmp_path), llm=scripted())
    md = out.read_text(encoding="utf-8")
    for s in SECTIONS:
        assert s in md, s
    assert out.with_suffix(".json").exists() and out.with_suffix(".docx").exists()
    # hallucinated quotes (AES-256, "Нет такой цитаты") were dropped by verification
    assert "AES-256" not in md and "Нет такой цитаты" not in md
    # the real review finding survived and is cited with its verbatim quote
    assert "не более одного напоминания о визите" in md
    assert rep.verdict in {"NO-GO", "GO WITH CONDITIONS", "GO"}
    assert "Граница окна записи" in md


def test_graceful_degradation_marks_not_checked(tmp_path):
    def boom(prompt):
        raise RuntimeError("quota")
    llm = MockClient({"review_requirements": boom, "review_set": boom, "critic": boom})
    out = tmp_path / "report.md"
    rep = run(SAMPLE, out, settings=settings(tmp_path), llm=llm, write_docx=False)
    md = out.read_text(encoding="utf-8")
    assert rep.unchecked and "не проверено:" in md
    assert "## 6. Вердикт" in md  # report still complete


def test_cache_hits_on_second_run(tmp_path):
    s = settings(tmp_path)
    run(SAMPLE, tmp_path / "a.md", settings=s, llm=scripted(), write_docx=False)
    rep = run(SAMPLE, tmp_path / "b.md", settings=s, llm=scripted(), write_docx=False)
    assert rep.stats.cache_hits >= 3
