"""FastAPI entry point: landing, workbench pages, four-capability review, settings."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from statement_audit import __version__
from statement_audit.domain.ai_settings import (
    SettingsError,
    clear_key,
    delete_settings,
    load_settings,
    save_settings,
)
from statement_audit.domain.engine import (
    CaseValidationError,
    ModelConfigError,
    ModelOutputError,
    ModelTransportError,
    PlanError,
    StoreError,
    artifact_dir,
    build_draft,
    confirm_document,
    get_record,
    get_record_by_id,
    list_recent,
    model_status,
    run_agent_review,
    run_model_review,
    write_artifacts,
)
from statement_audit.domain.model import model_probe
from statement_audit.domain.render import render_markdown

BASE_DIR = Path(__file__).resolve().parents[1]
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _local_time(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return "—"
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            return value
        return stamp.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return value


templates.env.filters["local_time"] = _local_time
app = FastAPI(title="statement_audit 财报体检", version=__version__)
static_dir = BASE_DIR / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


def _sample_text() -> str:
    sample = BASE_DIR.parent / "examples" / "statement-audit-case.json"
    try:
        return sample.read_text(encoding="utf-8")
    except OSError:
        return "{}"


def _render(request: Request, name: str, **context: Any) -> HTMLResponse:
    base = {
        "version": __version__,
        "model_status": model_status(),
        "settings": load_settings(),
    }
    base.update(context)
    return templates.TemplateResponse(request=request, name=name, context=base)


@app.get("/", response_class=HTMLResponse)
def landing(request: Request) -> HTMLResponse:
    sample_draft: dict[str, Any] | None = None
    try:
        from statement_audit.domain.engine import load_case

        sample_path = BASE_DIR.parent / "examples" / "statement-audit-case.json"
        sample_draft = build_draft(load_case(sample_path))
    except (CaseValidationError, OSError, ValueError):
        sample_draft = None
    return _render(
        request,
        "landing.html",
        sample_json=_sample_text(),
        sample_draft=sample_draft,
        recent=list_recent(5),
    )


@app.get("/app", response_class=HTMLResponse)
def workbench(request: Request) -> HTMLResponse:
    recent = list_recent(20)
    confirmed = len(recent)
    latest = recent[0] if recent else None
    return _render(
        request,
        "app_home.html",
        recent=recent,
        confirmed=confirmed,
        latest=latest,
        active="home",
    )


@app.get("/app/cases", response_class=HTMLResponse)
def cases_page(request: Request) -> HTMLResponse:
    return _render(request, "cases.html", recent=list_recent(50), active="cases")


@app.get("/app/cases/{record_id}", response_class=HTMLResponse)
def case_detail(request: Request, record_id: str) -> HTMLResponse:
    record = get_record_by_id(record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="未找到该复核单")
    explanations = {
        item["flag_id"]: item
        for item in (record.get("model_output") or {}).get("explanations", [])
        if isinstance(item, dict) and item.get("flag_id")
    }
    return _render(
        request,
        "case_detail.html",
        record=record,
        explanations=explanations,
        active="cases",
    )


@app.get("/app/assistant", response_class=HTMLResponse)
def assistant_page(request: Request) -> HTMLResponse:
    return _render(
        request,
        "assistant.html",
        sample_json=_sample_text(),
        active="assistant",
    )


@app.get("/app/settings/ai", response_class=HTMLResponse)
def settings_ai_page(request: Request) -> HTMLResponse:
    return _render(request, "settings_ai.html", active="settings")


@app.get("/help", response_class=HTMLResponse)
def help_page(request: Request) -> HTMLResponse:
    return _render(request, "help.html", active="help")


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": __version__,
        "artifact_kind": "红旗复核单JSON/Markdown",
        "model": model_status(),
        "pages": ["/", "/app", "/app/cases", "/app/assistant", "/app/settings/ai", "/help"],
    }


@app.post("/api/intake")
@app.post("/intake")
def intake(case: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
    """Return deterministic hard facts only; no model is called."""
    try:
        return build_draft(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/review")
def api_review(case: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
    """Legacy single-turn review kept for compatibility with 0.2 clients."""
    try:
        return run_model_review(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=f"输入无效：{exc}") from exc
    except ModelConfigError as exc:
        raise HTTPException(status_code=503, detail=f"模型未配置：{exc}") from exc
    except ModelTransportError as exc:
        raise HTTPException(status_code=502, detail=f"模型端点失败：{exc}") from exc
    except ModelOutputError as exc:
        raise HTTPException(status_code=422, detail=f"模型输出未通过校验：{exc}") from exc


@app.post("/api/audit")
def api_audit(case: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
    """Four-capability review: judge, explain, generate, plan with tools."""
    try:
        return run_agent_review(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=f"输入无效：{exc}") from exc
    except ModelConfigError as exc:
        raise HTTPException(status_code=503, detail=f"模型未配置：{exc}") from exc
    except ModelTransportError as exc:
        raise HTTPException(status_code=502, detail=f"模型端点失败：{exc}") from exc
    except (ModelOutputError, PlanError) as exc:
        raise HTTPException(status_code=422, detail=f"模型输出未通过校验：{exc}") from exc


@app.post("/api/confirm")
def api_confirm(payload: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
    document = payload.get("review")
    if not isinstance(document, dict):
        raise HTTPException(status_code=422, detail="请求体需要 review 对象")
    try:
        record, created = confirm_document(document)
    except (ModelOutputError, PlanError) as exc:
        raise HTTPException(status_code=422, detail=f"确认校验失败：{exc}") from exc
    except StoreError as exc:
        raise HTTPException(status_code=500, detail=f"保存失败：{exc}") from exc
    artifacts = write_artifacts(record, artifact_dir())
    return {
        "id": record["id"],
        "case_id": record["case_id"],
        "status": record["status"],
        "created": created,
        "review": record,
        "json_url": f"/download/{record['id']}.json",
        "markdown_url": f"/download/{record['id']}.md",
        "artifacts": [str(path) for path in artifacts],
    }


@app.get("/api/reviews")
def api_recent(limit: int = 20) -> list[dict[str, Any]]:
    return [
        {
            "id": item["id"],
            "case_id": item["case_id"],
            "status": item["status"],
            "confirmed_at": item.get("confirmed_at"),
            "selected_count": item["review"]["selected_count"],
            "stage": item.get("stage", "base"),
        }
        for item in list_recent(limit)
    ]


@app.get("/api/reviews/{case_id}")
def api_review_history(case_id: str) -> dict[str, Any]:
    record = get_record(case_id)
    if record is None:
        raise HTTPException(status_code=404, detail="未找到已确认复核单")
    return record


@app.get("/api/settings/ai")
def api_settings() -> dict[str, Any]:
    return load_settings()


@app.post("/api/settings/ai")
def api_save_settings(payload: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
    base_url = payload.get("base_url", "")
    model = payload.get("model", "")
    api_key = payload.get("api_key")
    if not isinstance(base_url, str) or not isinstance(model, str):
        raise HTTPException(status_code=422, detail="base_url 与 model 必须是字符串")
    if api_key is not None and not isinstance(api_key, str):
        raise HTTPException(status_code=422, detail="api_key 必须是字符串")
    try:
        return save_settings(base_url, model, api_key)
    except SettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/api/settings/ai/key")
def api_clear_key() -> dict[str, Any]:
    return clear_key()


@app.delete("/api/settings/ai")
def api_delete_settings() -> dict[str, Any]:
    return delete_settings()


@app.post("/api/settings/ai/test")
def api_test_model() -> dict[str, Any]:
    try:
        return model_probe()
    except ModelConfigError as exc:
        raise HTTPException(status_code=503, detail=f"模型未配置：{exc}") from exc
    except ModelTransportError as exc:
        raise HTTPException(status_code=502, detail=f"连接失败：{exc}") from exc
    except ModelOutputError as exc:
        raise HTTPException(status_code=422, detail=f"响应不符合协议：{exc}") from exc


def _download(record_id: str, suffix: str) -> Response:
    record = get_record_by_id(record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="未找到已确认复核单")
    safe_case = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in record["case_id"])[:80]
    filename = f"{safe_case}-复核单.{suffix}"
    ascii_case = "".join(
        ch if ch.isascii() and (ch.isalnum() or ch in "-_") else "_"
        for ch in record["case_id"]
    )[:80] or "case"
    ascii_filename = f"{ascii_case}-review.{suffix}"
    if suffix == "json":
        body = json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        media = "application/json; charset=utf-8"
    else:
        body = render_markdown(record)
        media = "text/markdown; charset=utf-8"
    return Response(
        content=body,
        media_type=media,
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_filename}"; '
                f"filename*=UTF-8''{quote(filename, safe='')}"
            )
        },
    )


@app.get("/download/{record_id}.json")
def download_json(record_id: str) -> Response:
    return _download(record_id, "json")


@app.get("/download/{record_id}.md")
def download_markdown(record_id: str) -> Response:
    return _download(record_id, "md")
