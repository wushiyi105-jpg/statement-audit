# 财报体检 / Financial Health Check

This repository is an independent task tool for the "finance/investment" domain, not a generic chat wrapper. It detects red flags and never issues a buy/sell rating.

## Stage

Stage B base development: deterministic fact checks, runtime model selection, explicit confirmation, SQLite persistence, and JSON/Markdown export are implemented. Stage C (extended capabilities, full multi-page UI, reliability, and the 85-point self-check) has not started. The same-SHA remote CI result is authoritative.

## Core model task

> Select red flags that need verification, link them to three-statement evidence, and produce an impact-ranked review memo.

Formal artifact: red-flag review JSON/Markdown.

The model selects candidates, judges impact, explains why verification is needed, cites allowed evidence, and proposes review actions. Amounts, ratios, thresholds, and articulation checks are computed by code first and cannot be rewritten by the model. Missing model configuration, timeouts, invalid output, unknown flags, or unknown evidence references fail explicitly and never fabricate a formal result.

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"

python -m statement_audit intake --input examples/statement-audit-case.json --out draft.json

export LLM_BASE_URL="https://your-endpoint/v1"
export LLM_MODEL="your-model"
export LLM_API_KEY="your-key"          # omit for a local endpoint without auth
python -m statement_audit review --input examples/statement-audit-case.json --out review.json
python -m statement_audit confirm --review review.json --out-dir artifacts

uvicorn statement_audit.iface.web:app --reload
```

## Boundaries

- Python 3.10+.
- No real API keys are committed.
- Tests use an in-process synthetic OpenAI-compatible HTTP endpoint and never call a paid public model.
- The sample is synthetic and must not be treated as real financial data.

## Author

Adrian Sterling · GitHub @wuAdrian Sterling105-jpg · LoretaKlohs@outlook.com
