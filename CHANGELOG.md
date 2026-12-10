# Changelog

## 0.3.0 - 2026-12-10

- 命名规范化：仓库 `caibao` 改为 `statement-audit`，Python 包改为 `statement_audit`，命令行入口、环境变量前缀与样例文件名同步更新。
- 仅重命名与版本号变更，业务规则、模型门禁与导出格式未改。

## 0.2.0 - 2026-12-10

- 阶段 B：硬规则复算、运行时模型选源、模型输出门禁、确认幂等保存、JSON/Markdown 导出。
- CLI 新增 `review`、`confirm`、`show`；Web 新增 `/api/review`、`/api/confirm`、历史与下载。
- 测试新增合成 OpenAI 兼容 HTTP 端点、无模型失败、非法引用、未知红旗、HTTP 500、篡改拒绝与幂等确认。

## 0.1.0 - 2026-12-10

- 阶段 A 原创骨架、输入样例、契约测试与基础 CI。
