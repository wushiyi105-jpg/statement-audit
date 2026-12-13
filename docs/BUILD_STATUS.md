# 构建状态

- 阶段：C（四能力 + 多页 UI + 可靠性 + 85 分自检）
- 建仓时间：2026-12-10T01:09:49+08:00
- 基础版本：`8fbc8a7`（0.3.0，同 SHA CI `48502473028` 全绿）
- 本阶段版本：0.4.1（修复提交 `bcd42a9`，同 SHA CI `49172307437` 两版本 success，JUnit 各 33 项 0 失败）
- 退回整改：SA-R1 可信输入复算与轨迹重放、SA-R2 文本事实/建议统一守卫、SA-R3 两输出差异与失败恢复证据均已实现；详见 `reviews/next40-20261210/codex-review/statement-audit/DOUBAO_FIX_REPORT.md`
- 原始交付：0.4.0（提交 `1a824f5`，同 SHA CI `48929502241` 两版本 success，JUnit 各 28 项 0 失败）
- 自检：`ruff check .` 通过、`compileall` 通过、合成 HTTP 实跑通过、7 张视口截图（`scrollWidth == innerWidth`）
- 自评：86/100（UI 26/30），见 `docs/SELF_CHECK.md`
- 当前可运行：`statement_audit intake/review/audit/confirm/show/doctor`；Web `/`、`/app`、`/app/cases`、`/app/cases/{id}`、`/app/assistant`、`/app/settings/ai`、`/help`
- 下一步：等待 Codex 对 `next40-01-statement-audit-fix-3b9bd2a-20261214` 复验
