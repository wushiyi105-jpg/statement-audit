# 构建状态

- 阶段：C（四能力 + 多页 UI + 可靠性 + 85 分自检）
- 建仓时间：2026-12-10T01:09:49+08:00
- 基础版本：`8fbc8a7`（0.3.0，同 SHA CI `48502473028` 全绿）
- 本阶段版本：0.4.4（L3 工程预演：修复 `case_profile` 来源数量；真实模型/真实采用仍待补验）
- L3 预演：`case_profile` 返回来源数量修正；T1/T2/T3 合成 HTTP 预演与产物见 `reviews/next40-l3-20261215/projects/statement-audit/`
- 退回整改：SA-R1 可信输入复算与轨迹重放、SA-R2 单位类型/缩放绑定、SA-R3 两输出差异与失败恢复证据均已实现；详见 `reviews/next40-20261210/codex-review/statement-audit/DOUBAO_FIX_REPORT.md`
- 第二轮整改：SA-R3 已关闭并保留；SA-R1 补齐 final-only / 全部工具失败 / 实际 6 步轨迹的确认级拒绝；SA-R2 按指标语义、单位尺度与最近指标绑定数字，复合指标不再拆组件，详见同目录第 2 轮报告段
- 第三轮整改：SA-R2 改为“单位类别 + 缩放键”同时绑定，区分元/万元/亿元、`%`、`倍` 与 `bp`；拒绝比率数字冒充金额和金额数字冒充百分比，详见同目录第 3 轮报告段
- 原始交付：0.4.0（提交 `1a824f5`，同 SHA CI `48929502241` 两版本 success，JUnit 各 28 项 0 失败）
- 自检：`ruff check .` 通过、`compileall` 通过、合成 HTTP 实跑通过、7 张视口截图（`scrollWidth == innerWidth`）
- 自评：86/100（UI 26/30），见 `docs/SELF_CHECK.md`
- 当前可运行：`statement_audit intake/review/audit/confirm/show/doctor`；Web `/`、`/app`、`/app/cases`、`/app/cases/{id}`、`/app/assistant`、`/app/settings/ai`、`/help`
- 下一步：等待 Codex 对 `next40-01-statement-audit-fix-3b9bd2a-20261214` 第三轮复验
