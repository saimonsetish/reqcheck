from reqcheck.llm.base import CachedClient, LLMClient, RateLimiter  # noqa: F401
from reqcheck.llm.mock import MockClient  # noqa: F401


def make_client(settings, provider: str | None = None) -> LLMClient:
    provider = provider or settings.provider
    if provider == "mock":
        return MockClient()
    if provider == "gemini":
        from reqcheck.llm.gemini import GeminiClient
        return GeminiClient(settings.api_key, settings.model, settings.rpm)
    raise ValueError(f"Unknown provider: {provider}")
