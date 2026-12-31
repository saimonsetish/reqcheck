from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from reqcheck.config import Settings
from reqcheck.pipeline import run

app = typer.Typer(add_completion=False, help="reqcheck — статическая проверка ТЗ (ISO/IEC/IEEE 29148, IEEE 830) → отчёт на русском.")


@app.command()
def main(
    input_path: Path = typer.Argument(..., exists=True, dir_okay=False, help="Файл требований: .pdf, .md, .docx, .txt"),
    report_path: Path = typer.Argument(..., help="Куда записать отчёт (Markdown; рядом .docx и .json)"),
    provider: Optional[str] = typer.Option(None, "--provider", help="gemini (по умолчанию) | mock (offline, только для разработки)"),
    model: Optional[str] = typer.Option(None, "--model", help="Переопределить GEMINI_MODEL"),
    no_critic: bool = typer.Option(False, "--no-critic", help="Пропустить критический проход (экономит вызовы)"),
    no_cache: bool = typer.Option(False, "--no-cache", help="Не использовать дисковый кэш"),
    no_docx: bool = typer.Option(False, "--no-docx", help="Не создавать DOCX-копию"),
    fast: bool = typer.Option(False, "--fast", help="В LLM отправлять только подозрительные требования (линт-флаги, числа, условия)"),
    no_second: bool = typer.Option(False, "--no-second", help="Не использовать вторую модель, даже если она настроена"),
    quiet: bool = typer.Option(False, "--quiet", "-q"),
) -> None:
    settings = Settings.load()
    if model:
        settings.model = model
    log = (lambda s: None) if quiet else (lambda s: typer.echo(s, err=True))
    try:
        report = run(input_path, report_path, settings=settings, provider=provider, use_critic=not no_critic,
                     use_cache=not no_cache, write_docx=not no_docx, log=log, fast=fast, use_second=not no_second)
    except RuntimeError as e:  # e.g. missing API key
        typer.secho(str(e), fg=typer.colors.RED, err=True)
        raise typer.Exit(2)
    except (FileNotFoundError, ValueError) as e:
        typer.secho(str(e), fg=typer.colors.RED, err=True)
        raise typer.Exit(2)
    c = {s: sum(1 for f in report.findings if f.severity == s) for s in ("critical", "major", "minor")}
    typer.echo(f"Готово: {report_path} · требований {len(report.requirements)} · замечаний {len(report.findings)} "
               f"(критичных {c['critical']}, существенных {c['major']}, незначительных {c['minor']}) · "
               f"индекс качества {report.score.total}/100 ({report.score.grade}) · вердикт {report.verdict}")
    if report.unchecked:
        typer.echo(f"Не проверено: {len(report.unchecked)} (см. раздел «Не проверено» в отчёте)", err=True)


if __name__ == "__main__":
    app()
