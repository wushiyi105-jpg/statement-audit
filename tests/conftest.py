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


def agent_final_output() -> dict[str, Any]:
    return {
        "action": "final",
        **valid_model_output(),
        "explanations": [
            {
                "flag_id": "AR001",
                "why": (
                    "应收增速明显高于营收增速，按程序口径差额超过阈值，"
                    "说明回款质量可能落后于收入确认节奏，需要先核实。"
                ),
                "uncertainty": "缺少客户级账龄明细，无法判断是单一客户拖期还是整体信用政策放松。",
            },
            {
                "flag_id": "LEV001",
                "why": (
                    "资产负债率超过程序阈值，杠杆偏高会放大偿付压力，"
                    "需要核实有息负债结构与到期安排后再判断。"
                ),
                "uncertainty": "未见借款台账，短期到期债务规模与利率仍待确认。",
            },
            {
                "flag_id": "CF001",
                "why": (
                    "经营现金流对净利润覆盖不足，利润含金量需要核实，"
                    "尤其是应收与存货变动对现金流的影响。"
                ),
                "uncertainty": "缺少现金流量表补充资料，非付现项目金额仍待核对。",
            },
        ],
        "narrative": (
            "本单先核对 CF001：经营现金流对净利润覆盖不足，请会计取得现金流量表补充资料，"
            "逐项核对应收、存货与经营性应付的变动，确认是否存在利润已确认但现金未回笼的情况。"
            "随后核对 AR001：应收增速高于营收增速，请按客户拉出账龄表，抽前五大客户核对期后回款，"
            "若发现大额逾期，先补充信用政策与坏账计提依据。最后核对 LEV001：资产负债率偏高，"
            "请调取借款台账与未来十二个月到期安排，确认再融资或偿付计划是否覆盖。"
            "三项核对完成后回填本复核单，如资料缺失先列待补清单，不先行下结论。"
        ),
    }


def agent_final_output_b() -> dict[str, Any]:
    return {
        "action": "final",
        "summary": "经营现金流覆盖不足与应收扩张是本次优先核实项，杠杆作为补充检查。",
        "items": [
            {
                "flag_id": "CF001",
                "impact": 5,
                "rationale": "经营现金流低于净利润，需核实利润含金量与回款质量。",
                "action": "取得现金流量表补充资料，核对经营性应收与存货变动。",
                "evidence_refs": ["E4", "E3"],
            },
            {
                "flag_id": "AR001",
                "impact": 4,
                "rationale": "应收增速与营收增速差异较大，需核实收入确认与账龄。",
                "action": "抽取前五大客户账龄与期后回款记录。",
                "evidence_refs": ["E16", "E17"],
            },
        ],
        "explanations": [
            {
                "flag_id": "CF001",
                "why": "经营现金流对净利润覆盖不足，先核实利润中的非付现项目与回款节奏。",
                "uncertainty": "缺少现金流量表补充资料，非付现项目金额仍待核对。",
            },
            {
                "flag_id": "AR001",
                "why": "应收扩张快于营收，需先判断是信用政策变化还是客户回款延迟。",
                "uncertainty": "缺少客户级账龄明细，无法判断是否集中于单一客户。",
            },
        ],
        "narrative": (
            "本单先核对 CF001：经营现金流对净利润覆盖不足，请会计取得现金流量表补充资料，"
            "逐项核对应收、存货与经营性应付的变动，确认是否存在利润已确认但现金未回笼的情况。"
            "随后核对 AR001：应收增速高于营收增速，请按客户拉出账龄表，抽前五大客户核对期后回款，"
            "若发现大额逾期，先补充信用政策与坏账计提依据。两项核对完成后回填本复核单，"
            "如资料缺失先列待补清单，不先行下结论。"
            "核对结果由财务负责人复核后归档，所有待补资料需列明责任人与完成期限。"
        ),
    }


def agent_turns_for(final: dict[str, Any]) -> list[str]:
    return [
        json.dumps(
            {
                "action": "tool",
                "tool": "case_profile",
                "args": {},
                "reason": "先了解报告期、币种和资料缺口，再决定查哪些红旗。",
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "action": "tool",
                "tool": "flag_detail",
                "args": {"flag_id": "CF001"},
                "reason": "经营现金流覆盖不足影响最大，先取该候选的证据与阈值。",
            },
            ensure_ascii=False,
        ),
        json.dumps(final, ensure_ascii=False),
    ]


def agent_turns() -> list[str]:
    return agent_turns_for(agent_final_output())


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
        with self.server.lock:
            index = min(self.server.calls, len(self.server.contents) - 1)
            content = self.server.contents[index]
            self.server.calls += 1
            self.server.history.append(self.server.last_request)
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
    contents: list[str]
    calls: int
    lock: threading.Lock
    forced_status: int
    last_request: dict[str, Any]
    history: list[dict[str, Any]]

    @property
    def content(self) -> str:
        """单轮测试用：读当前待返回内容。"""
        return self.contents[-1]

    @content.setter
    def content(self, value: str) -> None:
        """单轮测试用：替换内容并重置计数，等价于「下一次请求返回该内容」。"""
        self.contents = [value]
        self.calls = 0


def _start_server(
    monkeypatch: pytest.MonkeyPatch, contents: list[str]
) -> SyntheticModelServer:
    server = SyntheticModelServer(("127.0.0.1", 0), ModelHandler)
    server.contents = contents
    server.calls = 0
    server.lock = threading.Lock()
    server.forced_status = 200
    server.last_request = {}
    server.history = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    server.thread = thread
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    monkeypatch.setenv("LLM_API_KEY", "synthetic-key")
    monkeypatch.setenv("LLM_TIMEOUT", "5")
    return server


@pytest.fixture()
def model_endpoint(monkeypatch: pytest.MonkeyPatch) -> Any:
    server = _start_server(monkeypatch, [json.dumps(valid_model_output(), ensure_ascii=False)])
    try:
        yield server
    finally:
        server.shutdown()
        server.thread.join(timeout=2)


@pytest.fixture()
def agent_endpoint(monkeypatch: pytest.MonkeyPatch) -> Any:
    server = _start_server(monkeypatch, agent_turns())
    try:
        yield server
    finally:
        server.shutdown()
        server.thread.join(timeout=2)
