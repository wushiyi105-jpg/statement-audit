# 构建状态

- 阶段：C（四能力 + 多页 UI + 可靠性 + 85 分自检）
- 建仓时间：2026-12-10T01:09:49+08:00
- 基础版本：`8fbc8a7`（0.3.0，同 SHA CI `48502473028` 全绿）
- 本阶段版本：0.4.0（提交 `1a824f5`，同 SHA CI `48929502241` 两版本 success，JUnit 各 28 项 0 失败）
- 已实现：规则复算、运行时模型四能力（判断/解释/生成/规划）、5 个只读工具与受控循环、7 页 UI、BYOK 设置、确认幂等、JSON/Markdown 导出
- 自检：`ruff check .` 通过、`compileall` 通过、合成 HTTP 实跑通过、7 张视口截图（`scrollWidth == innerWidth`）
- 自评：86/100（UI 26/30），见 `docs/SELF_CHECK.md`
- 当前可运行：`statement_audit intake/review/audit/confirm/show/doctor`；Web `/`、`/app`、`/app/cases`、`/app/cases/{id}`、`/app/assistant`、`/app/settings/ai`、`/help`
- 下一步：推送 0.4.0 提交，核对 Python 3.10 / 3.12 同 SHA CI 与 JUnit、证据产物
