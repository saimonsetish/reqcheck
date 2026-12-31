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


def make_second_client(settings) -> LLMClient | None:
    """The independent second reviewer, or None when it is not configured."""
    if not settings.second_model:
        return None
    if settings.second_base_url:
        from reqcheck.llm.openai_compat import OpenAICompatClient
        return OpenAICompatClient(settings.second_base_url, settings.second_api_key, settings.second_model, settings.rpm)
    from reqcheck.llm.gemini import GeminiClient
    return GeminiClient(settings.api_key, settings.second_model, settings.rpm)
