from __future__ import annotations

from reqcheck.config import PROMPTS_DIR


def load(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8").strip()


def system(name: str) -> str:
    return load("common") + "\n\n" + load(name)
