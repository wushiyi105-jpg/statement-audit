"""Shared synthetic model endpoint for statement_audit tests."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest


def valid_model_output() -> dict[str, Any]:
    return {
        "summary": "经营现金流覆盖与应收扩张需优先核实，杠杆水平次之。",
        "items": [
            {
                "flag_id": "AR001",
                "impact": 4,
                "rationale": "应收增速明显高于营收增速，需核实收入确认与回款质量。",
                "action": "抽取前五大客户回款单，核对账龄与期后回款。",
                "evidence_refs": ["E16", "E17"],
            },
            {
                "flag_id": "LEV001",
                "impact": 3,
                "rationale": "资产负债率超过阈值，需核实有息负债与偿付安排。",
                "action": "取得借款台账，核对未来十二个月到期债务。",
                "evidence_refs": ["E6", "E5"],
            },
            {
                "flag_id": "CF001",
                "impact": 5,
                "rationale": "经营现金流仅覆盖净利润的六成，利润含金量需要核实。",
                "action": "核对经营现金流调节表与应收账款、存货变动。",
                "evidence_refs": ["E4", "E3"],
            },
        ],
    }


class ModelHandler(BaseHTTPRequestHandler):
    server: SyntheticModelServer

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            self.server.last_request = json.loads(raw)
        except json.JSONDecodeError:
            self.server.last_request = {"raw": raw.decode("utf-8", "replace")}
        if self.server.forced_status != 200:
            body = b'{"error":"synthetic failure"}'
            self.send_response(self.server.forced_status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        content = self.server.content
        body = json.dumps(
            {"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 7}},
            ensure_ascii=False,
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


class SyntheticModelServer(ThreadingHTTPServer):
    content: str
    forced_status: int
    last_request: dict[str, Any]


@pytest.fixture()
def model_endpoint(monkeypatch: pytest.MonkeyPatch) -> SyntheticModelServer:
    output = json.dumps(valid_model_output(), ensure_ascii=False)
    server = SyntheticModelServer(("127.0.0.1", 0), ModelHandler)
    server.content = output
    server.forced_status = 200
    server.last_request = {}
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    monkeypatch.setenv("LLM_API_KEY", "synthetic-key")
    monkeypatch.setenv("LLM_TIMEOUT", "5")
    try:
        yield server
    finally:
        server.shutdown()
        thread.join(timeout=2)
