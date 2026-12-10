# AGENTS.md

本仓属于 `next40-20261210`，任务 ID `next40-01-statement-audit-20261210`。

## 必读

1. `docs/PRODUCT_STANDARD.md`：立项与商用交付标准。
2. `docs/AI_CAPABILITIES.md`：本仓模型任务、规则边界与失败语义。
3. `docs/BUILD_STATUS.md`：当前构建事实，不得把阶段 B 写成最终完成。

## 工程入口

- CLI：`python -m statement_audit intake|review|confirm|show|doctor`
- Web：`uvicorn statement_audit.iface.web:app`
- 测试：`pytest -q`
- 静态检查：`ruff check .`

## 硬约束

- 模型必须参与正式核心结果；规则只能完成可复算硬事实，不能假装模型成功。
- 金额、比率、阈值、资格等硬条件不能被模型改写；模型只从候选红旗中选择并引用已有证据。
- 无模型配置、超时、非法输出、未知红旗、未知引用时显式失败，不写正式对象。
- 确认时重新校验模型输出 SHA-256；确认前被改写必须拒绝保存。
- 同一 `(case_id, input_sha256)` 重复确认返回同一记录，不重复写入。
- 不使用真实 Key 提交或截图；合成端点与真实模型效果分开记录。
- 不 fork、不导入第三方仓库历史、不复制成品改标。
