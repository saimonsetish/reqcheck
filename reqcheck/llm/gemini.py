from __future__ import annotations

import os
import re
import sys
import time
from typing import Optional

from pydantic import ValidationError
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

_exp = wait_exponential(multiplier=3, min=3, max=60)

from reqcheck.llm.base import LLMClient, RateLimiter


def _retryable(exc: BaseException) -> bool:
    # Schema/JSON problems, timeouts and transient API errors (429/5xx/network) are retried;
    # auth / bad-request errors are not.
    if isinstance(exc, (ValidationError, ValueError)):
        return True
    name = type(exc).__name__.lower()
    if "timeout" in name or name in ("readerror", "connecterror", "remoteprotocolerror", "writeerror", "protocolerror"):
        return True
    if isinstance(exc, OSError):  # e.g. [WinError 10054] connection reset by the remote host
        return True
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code in (408, 429, 500, 502, 503, 504)
    return isinstance(exc, (ConnectionError, TimeoutError))


def _code(exc: BaseException):
    return getattr(exc, "code", None) or getattr(exc, "status_code", None)


def _is_daily_quota(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return _code(exc) == 429 and ("perday" in msg.replace(" ", "").replace("_", "") or "per day" in msg)


def _wait(state) -> float:
    """Honor the server's suggested retry delay on 429; otherwise exponential backoff."""
    exc = state.outcome.exception()
    if exc is not None and _code(exc) == 429:
        m = re.search(r"retry(?:Delay)?['\"]?[:\s]+['\"]?(\d+(?:\.\d+)?)s|retry in (\d+(?:\.\d+)?)s", str(exc), re.I)
        if m:
            return min(float(m.group(1) or m.group(2)) + 2, 90)
        return 45.0
    return _exp(state)


class QuotaExhausted(RuntimeError):
    pass


def _log_retry(state) -> None:
    exc = state.outcome.exception()
    print(f"  повтор #{state.attempt_number} после ошибки: {type(exc).__name__}: {str(exc)[:160]}",
          file=sys.stderr, flush=True)


class GeminiClient(LLMClient):
    """Google Gemini via AI Studio (google-genai SDK): strict response_schema, temperature=0."""

    def __init__(self, api_key: str, model: str, rpm: int = 8) -> None:
        super().__init__()
        if not api_key:
            raise RuntimeError(
                "GEMINI_API_KEY не задан. Получите бесплатный ключ в https://aistudio.google.com/apikey "
                "и положите его в файл .env (см. .env.example)."
            )
        from google import genai  # lazy import: tests don't need the SDK configured
        from google.genai import types

        timeout_s = int(os.getenv("GEMINI_TIMEOUT_S", "180"))
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(api_version=os.getenv("GEMINI_API_VERSION", "v1beta"),
                                           timeout=timeout_s * 1000),
        )
        self.model = model
        self._limiter = RateLimiter(rpm)
        self._dead: str | None = None
        self._overloads = 0  # consecutive calls that ended in 503 after all retries

    def generate(self, *, system, prompt, schema, tag="", pdf_bytes: Optional[bytes] = None):
        from google.genai import types

        budget = os.getenv("GEMINI_THINKING_BUDGET")  # optional: e.g. 0 or 1024 to speed up 2.5-class models

        @retry(
            retry=retry_if_exception(lambda e: _retryable(e) and not _is_daily_quota(e)),
            stop=stop_after_attempt(int(os.getenv("REQCHECK_MAX_ATTEMPTS", "4"))),
            wait=_wait,
            before_sleep=_log_retry,
            reraise=True,
        )
        def _do():
            if self._dead:
                raise QuotaExhausted(self._dead)
            self._limiter.wait()
            contents: list = []
            if pdf_bytes is not None:
                contents.append(types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"))
            contents.append(prompt)
            cfg = dict(system_instruction=system, temperature=0,
                       response_mime_type="application/json", response_schema=schema)
            if budget is not None and budget != "":
                cfg["thinking_config"] = types.ThinkingConfig(thinking_budget=int(budget))
            print(f"  → запрос [{tag}] …", file=sys.stderr, flush=True)
            t0 = time.monotonic()
            chunks: list[str] = []
            usage = None
            for part in self._client.models.generate_content_stream(
                    model=self.model, contents=contents, config=types.GenerateContentConfig(**cfg)):
                if getattr(part, "text", None):
                    chunks.append(part.text)
                if getattr(part, "usage_metadata", None):
                    usage = part.usage_metadata
            dt = time.monotonic() - t0
            self.stats.latency_s += dt
            self.stats.calls += 1
            pt = ot = 0
            if usage:
                pt = getattr(usage, "prompt_token_count", 0) or 0
                ot = getattr(usage, "candidates_token_count", 0) or 0
                self.stats.prompt_tokens += pt
                self.stats.output_tokens += ot
            print(f"  ✓ [{tag}] {dt:.0f} с, токенов вход/выход: {pt}/{ot}", file=sys.stderr, flush=True)
            return schema.model_validate_json("".join(chunks))

        try:
            result = _do()
            self._overloads = 0
            return result
        except QuotaExhausted:
            raise
        except Exception as e:
            if _code(e) == 503:
                self._overloads += 1
                if self._overloads >= 2:  # stop burning the daily quota on an overloaded model
                    self._dead = ("Модель перегружена (503) несколько вызовов подряд. Остановка, чтобы не тратить "
                                  "дневную квоту. Запустите позже: удачные ответы сохранены в .cache.")
                    raise QuotaExhausted(self._dead) from e
            if _is_daily_quota(e):  # no point hammering the API: fail the remaining calls fast
                self._dead = ("Дневная квота модели исчерпана (RESOURCE_EXHAUSTED, per day). "
                              "Подождите сброса квоты, используйте другой ключ или другую модель (GEMINI_MODEL).")
                raise QuotaExhausted(self._dead) from e
            raise
