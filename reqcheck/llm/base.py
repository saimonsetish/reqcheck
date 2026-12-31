from __future__ import annotations

import hashlib
import json
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional, TypeVar

from pydantic import BaseModel

from reqcheck.schemas import RunStats

T = TypeVar("T", bound=BaseModel)


class LLMClient(ABC):
    """Provider-agnostic interface. Implement `generate` to add a new provider."""

    model: str = "unknown"

    def __init__(self) -> None:
        self.stats = RunStats()

    @abstractmethod
    def generate(self, *, system: str, prompt: str, schema: type[T], tag: str = "",
                 pdf_bytes: Optional[bytes] = None) -> T:
        """Return a validated instance of `schema`. Raises on failure after retries."""


class CachedClient(LLMClient):
    """Disk cache keyed by (prompt hash, model, doc hash). Wraps any LLMClient."""

    def __init__(self, inner: LLMClient, cache_dir: Path, doc_hash: str = "") -> None:
        super().__init__()
        self.inner = inner
        self.model = inner.model
        self.stats = inner.stats
        self.cache_dir = Path(cache_dir)
        self.doc_hash = doc_hash
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _key(self, system: str, prompt: str, schema: type[BaseModel]) -> str:
        h = hashlib.sha256()
        for part in (self.model, self.doc_hash, schema.__name__, system, prompt):
            h.update(part.encode("utf-8"))
            h.update(b"\x00")
        return h.hexdigest()

    def generate(self, *, system, prompt, schema, tag="", pdf_bytes=None):
        path = self.cache_dir / f"{self._key(system, prompt, schema)}.json"
        if path.exists():
            try:
                obj = schema.model_validate(json.loads(path.read_text(encoding="utf-8")))
                self.stats.cache_hits += 1
                return obj
            except Exception:
                path.unlink(missing_ok=True)
        obj = self.inner.generate(system=system, prompt=prompt, schema=schema, tag=tag, pdf_bytes=pdf_bytes)
        tmp = path.with_suffix(".tmp")  # atomic write: an interrupted run never leaves a half-written cache entry
        tmp.write_text(obj.model_dump_json(), encoding="utf-8")
        tmp.replace(path)
        return obj


class RateLimiter:
    """Thread-safe minimal-interval limiter (safe to share between parallel LLM stages)."""

    def __init__(self, rpm: int) -> None:
        self.min_interval = 60.0 / max(rpm, 1)
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            delta = time.monotonic() - self._last
            if self._last and delta < self.min_interval:
                time.sleep(self.min_interval - delta)
            self._last = time.monotonic()
