# reqcheck

[![tests](https://github.com/saimonsetish/reqcheck/actions/workflows/tests.yml/badge.svg)](https://github.com/saimonsetish/reqcheck/actions/workflows/tests.yml)

[Русская версия](README.ru.md)

**An agent that reviews requirements documents and discards any finding whose quote is not in the document.**

Contradictions in a spec are cheapest to fix before anyone writes code. An LLM can look for them, but it can
also cite text that was never there. reqcheck combines an LLM review with deterministic rules, then looks up
every quote in the source. No match, no finding. "No more than 15 minutes" quoted as "no more than 45 minutes" is
not a match either.

It targets Russian-language specs for banking and fintech features, and its reports are in Russian.

## Example finding

From [`docs/requirements.md`](docs/requirements.md), a made-up spec for a round-up savings feature with defects
planted on purpose (translated):

> 🔴 **Critical: consistency** · API request table, line 48
>
> **Quote:** "monthlyCap | integer | yes | Change limit, 500–50,000 ₸"
>
> **Why:** the range 500–50,000 differs from 500–30,000 in line 20, so development and testing would use
> different limits.
>
> **Fix:** state the range in one place and refer to it from the other sections.

This one comes from plain code, not the LLM, so you can reproduce it without an API key.

## Run it

Python 3.11+.

```bash
git clone https://github.com/saimonsetish/reqcheck.git
cd reqcheck
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
```

**Without a key.** Deterministic checks only, no network calls:

```bash
reqcheck docs/requirements.md out/report.md --provider mock
```

**Full review.** Get a key from [Google AI Studio](https://aistudio.google.com/apikey), copy `.env.example` to
`.env`, set `GEMINI_API_KEY`, then:

```bash
reqcheck docs/requirements.md out/report.md
```

The full review sends the document text to the Gemini API. Do not use it on documents you may not share.

**Two models that check each other.** Set `REQCHECK_SECOND_MODEL` in `.env` to add an independent reviewer: another
Gemini model or any service with an OpenAI-compatible API, including a local one. The document text is sent to that
service too.

**In the browser.** A demo page runs the rules and the quote check locally with Pyodide:

```bash
python demo/build.py
python -m http.server -d demo/site 8000
```

Input: `.md`, `.txt`, `.docx`, `.pdf`. Output: `report.md`, plus `report.docx` and `report.json` next to it.

Sample report for this spec, made without an LLM: [`sample_output/offline_report.md`](sample_output/offline_report.md).

## How it works

```mermaid
flowchart LR
    IN[/"MD · TXT · DOCX · PDF"/] --> ING["Ingest<br/>lines with anchors"]
    ING --> SEG["Segment<br/>LLM"]
    ING --> LINT["Lint and cross-checks<br/>code"]
    SEG --> REQ["Review each requirement<br/>LLM"]
    SEG --> SET["Review the whole set<br/>LLM"]
    LINT --> VER["Verify quotes<br/>merge duplicates"]
    REQ --> VER
    SET --> VER
    VER --> CR["Critic<br/>LLM"]
    CR --> OUT["Report<br/>score and verdict"]
```

- **Code does what code can.** Rules catch vague wording, placeholders, unmeasurable non-functional requirements,
  mixed units and REST mistakes such as a `GET` that saves data. Cross-checks compare facts between sections:
  ranges, dates, parameter types and the arithmetic in acceptance criteria.
- **The LLM does the reading.** It splits the document into atomic requirements and reviews them against criteria
  from ISO/IEC/IEEE 29148:2018 and IEEE 830-1998. Responses must match a Pydantic schema.
- **The verdict is computed, not generated.** `GO`, `GO WITH CONDITIONS` or `NO-GO` follows from fixed rules over
  the findings and a 0–100 quality index. The formula is printed in the report.
- **A second model is a reviewer, not a vote.** With two models, each reviews the document without seeing the other's
  findings. What only one of them found goes to the other to refute, and a refutation needs a valid quote as well.
  Disputed findings stay in the report with the objection, but do not affect the score or the verdict.
- **A failed stage does not lose the report.** If an LLM review fails, that part is marked "not checked" and the
  rest is still rendered.

Stage-by-stage diagram (in Russian): [`docs/architecture.md`](docs/architecture.md).

## How invented quotes are rejected

1. Ingest keeps every source line with its section and line number.
2. Each finding must carry a quote. The quote and the source are normalized: case, `ё`/`е`, dashes, quotation marks
   and digit grouping (`1 000` = `1000`).
3. The quote is searched exactly, then with fuzzy matching ([RapidFuzz](https://github.com/rapidfuzz/RapidFuzz)).
   Below a score of 90 out of 100 the finding is dropped, and the report shows how many were.
4. Similar is not the same: "up to 900 days" and "up to 300 days" score above 90. So a fuzzy match is compared word by
   word. Numbers, negations, limits ("before", "after", "only") and modality ("may", "must") have to be identical,
   other words may differ only like a typo or a word form.
5. For a match, the model's quote and location are replaced with the verbatim source text and its real position.
6. With one model, a critic pass removes false positives and looks for missed defects. Its new findings go through the
   same check. With two models, they check each other instead.

Requirements extracted by the LLM are checked the same way. The code is in
[`reqcheck/verify/`](reqcheck/verify/), [`reqcheck/ingest/document.py`](reqcheck/ingest/document.py) and
[`reqcheck/ingest/fidelity.py`](reqcheck/ingest/fidelity.py).

This proves that the quoted text exists. It does not prove that the model's reasoning about it is right, so a
person still has to read the findings.

## Tests

```bash
python -m pytest -q
```

The tests need no API key: LLM calls are replaced with a stub. They cover parsing, rules, cross-checks, quote
matching, caching, failure handling and an end-to-end run. One test makes sure the known defects of the sample
spec are not hard-coded in the prompts or rules.

There are also evaluation scripts:

| Command | What it does |
|---|---|
| `python -m eval.bench --modes code,single,critic,dual` | Compares rules only, one model, one model with a critic and two models on made-up specs with planted defects |
| `python -m eval.mutants.run` | Injects six defects into a clean spec and checks which are found |
| `python -m eval.run` | Recall and approximate precision against a labelled defect list |
| `python -m eval.stability` | Overlap of findings between two uncached runs |

With `--provider mock`, `eval.mutants.run` finds all three defects meant for the rules and reports nothing on the
clean spec. The other three need an LLM. Quality with a real model has not been measured for the current version,
so no recall or precision figures are given here.

## Limitations

- The rules are written for Russian text and common banking terms. English specs are only partly covered.
- Cross-checks expect a typical layout, such as an acceptance-criteria table with condition, action and result.
- Tables in complex PDFs are extracted heuristically. PDFs without a text layer are transcribed by the model, so
  their quotes are checked against that transcription, not the original scan.
- The first reviewer is always Gemini. The second can be any OpenAI-compatible service. Whether two models actually
  find more than one with a critic has not been measured yet; `eval.bench` is there to answer that.
- Two models can share the same blind spot, so their agreement is not proof.

Settings such as model, rate limit and parallelism are described in [`.env.example`](.env.example).
