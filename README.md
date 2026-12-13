# 财报体检

做「检测」而非「推荐买卖」；只出红旗不出评级。本仓从「金融/投资」场景的独立任务出发，不做通用聊天壳。

## 当前阶段

阶段 C：在单轮选源之上补齐四能力——判断、解释、生成与规划，模型在受控工具循环里先查再出单；界面拆成 7 个独立页面，设置页支持自带模型（BYOK）；失败路径与故障注入有测试覆盖。自评 86/100（UI 26/30），见 `docs/SELF_CHECK.md`。同 SHA 远端 CI 以本次提交的 Actions 结果为准。

## 核心模型任务

> 选择需核实的红旗并关联三表证据，生成按影响排序的风险复核单

正式产物：红旗复核单 JSON / Markdown

模型负责选择候选红旗、判断影响、解释成因、写处置建议、规划工具查询顺序；金额、比率、阈值、勾稽关系由程序先算，模型不得改写。无模型、超时、非法输出、证据越界或步数超限时显式失败，不伪造正式结果。

## 页面

| 页面 | 路由 |
| --- | --- |
| 落地页 | `/` |
| 今日复核台 | `/app` |
| 复核单列表 | `/app/cases` |
| 复核单详情 | `/app/cases/{record_id}` |
| AI 助手 | `/app/assistant` |
| 模型设置（BYOK） | `/app/settings/ai` |
| 帮助 | `/help` |

桌面 1280 与手机 390 的真实截图见 `docs/screenshots/`，页面说明见 `docs/PAGES.md`。

## 硬事实与来源

规则先计算三表勾稽、流动比率、资产负债率、经营现金流/净利润、应收与存货增速差、毛利率复算一致性，产出候选红旗。样例为合成数据，只用于开发和测试，不代表真实财务数据；正式使用须标注报告期、币种、来源名称与版本。

## 快速开始

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# 只做硬事实复算，不调用模型
python -m statement_audit intake --input examples/statement-audit-case.json --out draft.json

# 运行时模型复核（四能力：判断/解释/生成/规划，需 OpenAI 兼容端点）
export LLM_BASE_URL="https://your-endpoint/v1"
export LLM_MODEL="your-model"
export LLM_API_KEY="your-key"          # 本地无鉴权端点可省略
python -m statement_audit audit --input examples/statement-audit-case.json --out review.json

# 也可在网页「模型设置」里填写地址、模型名与 Key（只存本机，接口只回掩码）

# 显式确认后保存并导出
python -m statement_audit confirm --review review.json --out-dir artifacts
python -m statement_audit show --case-id statement-audit-synthetic-001

uvicorn statement_audit.iface.web:app --reload
```

- CLI：`intake` 只产出硬事实；`audit` 跑四能力复核（`review` 为单轮兼容入口）；`confirm` 重新校验、幂等保存并导出；`show` 回读正式对象；`doctor` 检查配置。
- Web：`POST /api/audit` 四能力复核（`/api/review` 兼容），`POST /api/confirm` 确认保存，`POST /api/intake` 只复算，`/api/settings/ai` 读写自带模型配置，`/download/{id}.json|.md` 下载。
- 环境变量：`STATEMENT_AUDIT_DB` 指定 SQLite 路径（默认 `./data/statement_audit.db`）；`STATEMENT_AUDIT_ARTIFACT_DIR` 指定导出目录（默认 `./artifacts`）；`STATEMENT_AUDIT_SECRET` 可替代本机 `model.key` 作为 Key 封装密钥；`LLM_TIMEOUT` 默认 45 秒。

## 输入样例

`examples/statement-audit-case.json` 为合成契约样例，含 11 条报表行、7 条比率和 1 条来源。样例会命中 5 条候选红旗，用于验证模型只选候选、引用证据和按影响排序。请勿把它当作真实业务记录。

## 目录

```text
statement_audit/
  domain/       输入校验、硬事实、模型调用、SQLite、Markdown
  iface/        Typer CLI / FastAPI Web
  templates/    Web 工作台
examples/       合成输入
docs/           商用标准、AI 能力边界、构建状态
tests/          契约、模型门禁、CLI/Web 流程测试
```

## 开发边界

- Python 3.10+；依赖用途与运行/开发区分见 `pyproject.toml`。
- 不在仓库内提交真实 Key；`.env.example` 仅列变量名。
- 用合成 OpenAI 兼容 HTTP 端点跑通真实模型路径，不调用真实付费 Key；真实模型效果另行记录。
- 测试不得依赖公网模型端点；`tests/conftest.py` 在进程内启动合成 HTTP 服务。
- 商用标准全文见 `docs/PRODUCT_STANDARD.md`，能力边界见 `docs/AI_CAPABILITIES.md`。

## 作者

Adrian Sterling · GitHub @wuAdrian Sterling105-jpg · LoretaKlohs@outlook.com
