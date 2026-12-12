"""Typer command line for statement_audit: facts, model review, confirm and show."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from statement_audit import __version__
from statement_audit.domain.engine import (
    CaseValidationError,
    ModelConfigError,
    ModelOutputError,
    ModelTransportError,
    PlanError,
    StoreError,
    build_draft,
    confirm_document,
    get_record,
    get_record_by_id,
    load_case,
    load_document,
    model_status,
    run_agent_review,
    run_model_review,
    write_artifacts,
)

app = typer.Typer(help="财报体检：硬事实复算 + 运行时模型红旗复核")
console = Console()


def _write_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


@app.command()
def intake(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Validate a case and write deterministic hard facts, without calling a model."""
    try:
        draft = build_draft(load_case(input_path))
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    _write_json(out, draft)
    console.print(f"[green]已写出硬事实：{out}[/green]")
    console.print(f"候选红旗：{draft['hard_facts']['candidate_count']}；模型尚未运行")


@app.command()
def review(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)] = Path("review.json"),
) -> None:
    """Run the configured runtime model and write a model_reviewed document."""
    try:
        document = run_model_review(load_case(input_path))
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    except ModelConfigError as exc:
        console.print(f"[red]模型未配置：{exc}[/red]")
        raise typer.Exit(3) from exc
    except (ModelTransportError, ModelOutputError) as exc:
        console.print(f"[red]模型执行失败：{exc}[/red]")
        raise typer.Exit(3) from exc
    _write_json(out, document)
    console.print(f"[green]模型复核完成：{out}[/green]")
    console.print(
        f"run_id={document['model_run']['run_id']} model={document['model_run']['model']}"
    )
    console.print("尚未正式保存；确认后才会写入复核库。")


@app.command()
def audit(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)] = Path("audit.json"),
) -> None:
    """四能力复核：判断 → 解释 → 生成 → 规划（受控工具循环）。"""
    try:
        document = run_agent_review(load_case(input_path))
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    except ModelConfigError as exc:
        console.print(f"[red]模型未配置：{exc}[/red]")
        raise typer.Exit(3) from exc
    except (ModelTransportError, ModelOutputError, PlanError) as exc:
        console.print(f"[red]模型执行失败：{exc}[/red]")
        raise typer.Exit(3) from exc
    _write_json(out, document)
    plan = document["plan"]
    console.print(f"[green]四能力复核完成：{out}[/green]")
    console.print(
        f"run_id={document['model_run']['run_id']} "
        f"steps={plan['step_count']} tool_calls={plan['tool_call_count']}"
    )
    console.print("尚未正式保存；确认后才会写入复核库。")


@app.command()
def confirm(
    review_path: Annotated[Path, typer.Option("--review", exists=True, dir_okay=False)],
    out_dir: Annotated[Path, typer.Option("--out-dir", file_okay=False)] = Path("artifacts"),
) -> None:
    """Explicitly confirm a model_reviewed document; save idempotently and export."""
    try:
        record, created = confirm_document(load_document(review_path))
    except (ModelOutputError, json.JSONDecodeError, OSError) as exc:
        console.print(f"[red]确认失败：{exc}[/red]")
        raise typer.Exit(4) from exc
    except StoreError as exc:
        console.print(f"[red]保存失败：{exc}[/red]")
        raise typer.Exit(4) from exc
    json_path, md_path = write_artifacts(record, out_dir)
    console.print(f"[green]正式复核单已保存：{record['id']}[/green]")
    console.print(f"幂等新增：{created}")
    console.print(f"JSON={json_path}")
    console.print(f"Markdown={md_path}")


@app.command()
def show(
    case_id: Annotated[str | None, typer.Option("--case-id")] = None,
    record_id: Annotated[str | None, typer.Option("--record-id")] = None,
) -> None:
    """Read back a confirmed review from the local store."""
    if not case_id and not record_id:
        console.print("[red]需要 --case-id 或 --record-id[/red]")
        raise typer.Exit(2)
    record = get_record_by_id(record_id) if record_id else get_record(case_id or "")
    if record is None:
        console.print("[red]未找到已确认复核单[/red]")
        raise typer.Exit(1)
    console.print_json(json.dumps(record, ensure_ascii=False))


@app.command()
def doctor() -> None:
    """Report package, sample and model configuration without calling the model."""
    sample = Path(__file__).resolve().parents[2] / "examples" / "statement-audit-case.json"
    status = model_status()
    console.print(f"package=statement_audit version={__version__}")
    console.print(f"sample={'ok' if sample.exists() else 'missing'} path={sample}")
    console.print_json(json.dumps(status, ensure_ascii=False))
    if not sample.exists():
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
