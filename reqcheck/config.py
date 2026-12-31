from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = ROOT / "prompts"
TEMPLATES_DIR = ROOT / "templates"


@dataclass
class Settings:
    api_key: str
    model: str
    rpm: int
    cache_dir: Path
    provider: str = "gemini"
    second_model: str = ""       # empty = one reviewer
    second_base_url: str = ""    # empty = Gemini with the primary key
    second_api_key: str = ""

    @classmethod
    def load(cls) -> "Settings":
        from dotenv import load_dotenv  # lazy: the browser demo has no .env and no dotenv

        load_dotenv(ROOT / ".env")
        load_dotenv()
        return cls(
            api_key=os.getenv("GEMINI_API_KEY", ""),
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            rpm=int(os.getenv("REQCHECK_RPM", "8")),
            cache_dir=Path(os.getenv("REQCHECK_CACHE", str(ROOT / ".cache"))),
            provider=os.getenv("REQCHECK_PROVIDER", "gemini"),
            second_model=os.getenv("REQCHECK_SECOND_MODEL", ""),
            second_base_url=os.getenv("REQCHECK_SECOND_BASE_URL", ""),
            second_api_key=os.getenv("REQCHECK_SECOND_API_KEY", ""),
        )


def agent_version() -> str:
    """Git tag/commit if available, otherwise package version (never crashes)."""
    from reqcheck import __version__

    try:
        out = subprocess.run(
            ["git", "describe", "--tags", "--always", "--dirty"],
            cwd=ROOT, capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0 and out.stdout.strip():
            return f"{__version__}+{out.stdout.strip()}"
    except Exception:
        pass
    return f"{__version__} (git: unknown)"
