"""Any service with an OpenAI-compatible /chat/completions endpoint, hosted or local (e.g. Ollama)."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from urllib.parse import urlparse

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt

from reqcheck.llm.base import LLMClient, RateLimiter
from reqcheck.llm.gemini import _is_daily_quota, _log_retry, _retryable, _wait

LOCAL = {"localhost", "127.0.0.1", "::1"}


class ApiError(RuntimeError):
    def __init__(self, code: int, text: str) -> None:
        super().__init__(f"HTTP {code}: {text[:300]}")
        self.code = code


def _json_body(text: str) -> str:
    """Models without strict schema support may wrap JSON in a Markdown fence."""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()


class OpenAICompatClient(LLMClient):
    def __init__(self, base_url: str, api_key: str, model: str, rpm: int = 8, transport=None) -> None:
        super().__init__()
        url = urlparse(base_url)
        if not model or url.scheme not in ("http", "https"):
            raise RuntimeError("Для второй модели задайте REQCHECK_SECOND_MODEL и REQCHECK_SECOND_BASE_URL (см. .env.example).")
        if url.scheme == "http" and url.hostname not in LOCAL:
            raise RuntimeError("REQCHECK_SECOND_BASE_URL: http разрешён только для localhost, для остальных адресов нужен https.")
        self.model = model
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(base_url=base_url.rstrip("/") + "/", headers=headers, transport=transport,
                                  timeout=float(os.getenv("REQCHECK_SECOND_TIMEOUT_S", "180")))
        self._limiter = RateLimiter(rpm)
        self._strict = True  # switched off once if the service does not support json_schema

    def _post(self, system: str, prompt: str, schema) -> dict:
        spec = schema.model_json_schema()
        fmt = ({"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": spec}} if self._strict
               else {"type": "json_object"})
        system = f"{system}\n\nОтветь одним JSON-объектом по схеме:\n{json.dumps(spec, ensure_ascii=False)}"
        r = self._http.post("chat/completions", json={
            "model": self.model, "temperature": 0, "response_format": fmt,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
        if r.status_code >= 400:
            raise ApiError(r.status_code, r.text)
        return r.json()

    def generate(self, *, system, prompt, schema, tag="", pdf_bytes=None):
        if pdf_bytes is not None:
            raise NotImplementedError("PDF input is only supported by the primary provider")

        @retry(retry=retry_if_exception(lambda e: _retryable(e) and not _is_daily_quota(e)),
               stop=stop_after_attempt(int(os.getenv("REQCHECK_MAX_ATTEMPTS", "4"))),
               wait=_wait, before_sleep=_log_retry, reraise=True)
        def _do():
            self._limiter.wait()
            print(f"  → запрос [{tag}] {self.model} …", file=sys.stderr, flush=True)
            t0 = time.monotonic()
            try:
                data = self._post(system, prompt, schema)
            except ApiError as e:
                if e.code not in (400, 422) or not self._strict:
                    raise
                self._strict = False
                data = self._post(system, prompt, schema)
            self.stats.calls += 1
            self.stats.latency_s += time.monotonic() - t0
            usage = data.get("usage") or {}
            self.stats.prompt_tokens += usage.get("prompt_tokens") or 0
            self.stats.output_tokens += usage.get("completion_tokens") or 0
            choice = data["choices"][0]
            if choice.get("finish_reason") == "length":
                raise RuntimeError("Ответ модели обрезан по длине: уменьшите REQCHECK_BATCH.")
            return schema.model_validate_json(_json_body(choice["message"].get("content") or ""))

        return _do()
