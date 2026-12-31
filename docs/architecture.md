# Архитектура reqcheck

```mermaid
flowchart LR
    IN[/"ТЗ: PDF · MD · DOCX · TXT"/] --> ING["1. INGEST<br/>нормализованный Markdown<br/>+ якоря §раздел L строка<br/>SourceMap"]
    ING -->|PDF без текстового слоя| TR["транскрибация PDF моделью"]
    TR --> SEG
    ING --> SEG["2. SEGMENT (LLM)<br/>атомарные требования R-001…<br/>глоссарий · величины · пустые разделы"]
    ING --> LINT["3. LINT (код)<br/>слабые слова · заглушки · НФТ без цели<br/>единицы · и/или · HTTP/статусы · термины"]
    ING --> CHK2["3b. CHECKS (код)<br/>факты: суммы · диапазоны · даты<br/>диапазоны между разделами · арифметика AC<br/>граница периода/TZ · границы · покрытие · типы"]
    CHK2 --> VER
    CHK2 -.справка фактов.-> REQ
    SEG --> REQ["4. REVIEW требований (LLM)<br/>12 критериев 29148 + 830<br/>батчи по 20, контекст: разделы пакета + справка"]
    SEG --> SET["5. REVIEW набора (LLM)<br/>противоречия · полнота · трассировка<br/>тест-кейсы · вопросы"]
    ING --> CHK["6. CHECKLIST autofill (LLM)"]
    LINT --> VER
    REQ --> VER
    SET --> VER
    CHK --> REN
    VER["7. VERIFY<br/>fuzzy-проверка цитат (rapidfuzz ≥90)<br/>dedupe · critic · recall-проход"] --> REN
    REN["8. RENDER (Jinja2)<br/>report.md + report.docx + report.json<br/>индекс качества 0–100 · GO / GO WITH CONDITIONS / NO-GO"]
    LLM[("LLMClient<br/>Gemini · кэш на диске<br/>retry + RPM-лимитер")] -.-> SEG & REQ & SET & CHK & VER
```

Принципы: детерминированный код везде, где возможно; несколько крупных вызовов вместо многих мелких;
каждый вызов — со строгой JSON-схемой (pydantic v2), temperature=0; любое замечание обязано пройти
проверку цитаты по SourceMap, иначе отбрасывается; сбой любого LLM-этапа не роняет отчёт — раздел
помечается «не проверено».
