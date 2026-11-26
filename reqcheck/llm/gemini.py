from __future__ import annotations

import time
from typing import Optional

from pydantic import ValidationError
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from reqcheck.llm.base import LLMClient, RateLimiter


def _retryable(exc: BaseException) -> bool:
    # Schema/JSON problems and transient API errors (429/5xx/network) are retried;
    # auth / bad-request errors are not.
    if isinstance(exc, (ValidationError, ValueError)):
        return True
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code in (408, 429, 500, 502, 503, 504)
    return isinstance(exc, (ConnectionError, TimeoutError))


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

        self._client = genai.Client(api_key=api_key)
        self.model = model
        self._limiter = RateLimiter(rpm)

    def generate(self, *, system, prompt, schema, tag="", pdf_bytes: Optional[bytes] = None):
        from google.genai import types

        @retry(
            retry=retry_if_exception(_retryable),
            stop=stop_after_attempt(5),
            wait=wait_exponential(multiplier=2, min=2, max=60),
            reraise=True,
        )
        def _do():
            self._limiter.wait()
            contents: list = []
            if pdf_bytes is not None:
                contents.append(types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"))
            contents.append(prompt)
            t0 = time.monotonic()
            resp = self._client.models.generate_content(
                model=self.model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    temperature=0,
                    response_mime_type="application/json",
                    response_schema=schema,
                ),
            )
            self.stats.latency_s += time.monotonic() - t0
            self.stats.calls += 1
            usage = getattr(resp, "usage_metadata", None)
            if usage:
                self.stats.prompt_tokens += getattr(usage, "prompt_token_count", 0) or 0
                self.stats.output_tokens += getattr(usage, "candidates_token_count", 0) or 0
            parsed = getattr(resp, "parsed", None)
            if isinstance(parsed, schema):
                return parsed
            return schema.model_validate_json(resp.text)

        return _do()
