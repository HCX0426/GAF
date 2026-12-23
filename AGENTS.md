# GAF — 项目开发规则（消费项目根）

> 本文件是 GAF 项目入口。通用开发技能集规则由 `dev-skills/AGENTS.md` 提供
> （agent 自动发现，无需 junction / opencode.json 注入）。
> 本文件只放 GAF 专属规则与指针；通用机制（契约漂移、质量门禁、教训沉淀、调试方法论）
> 在 `dev-skills/` 内，不在本项目重复实现。

## 通用规则

- 必读并遵守 `dev-skills/AGENTS.md`（L0 常驻唯一权威入口）。
- 门禁默认 fast：`python dev-skills/scripts/gate.py --manifest gate-manifest.json`
- 仅检测到大重构：`python dev-skills/scripts/gate.py --manifest gate-manifest.json --full`
- CI（日常 fast，大重构切 full）：`python dev-skills/scripts/gate.py --manifest gate-manifest.json --ci`

## 项目专属规则

- GAF 领域硬约束（conda/PowerShell/Git 回退/commit 纪律）见 `rules/env-hardrules.md`。
- GAF 项目开发规则（代码规范/提交纪律/变更操作/教训分发）见 `rules/project_rules.md`。
- 领域技能与运行时行为留本项目，不反向污染通用集。

## 模块结构

- 一个功能部件 = 一个模块；模块目录自带 `README.md`，说明与代码同生共死。
- 每个模块统一交代：入口、职责、依赖、接口、测试/验证；文档边界与代码边界一致。
- 跨多个模块、单模块看不出来的稳定决策才进 `docs/decisions/`；不建全局 `docs/subsystems/` 索引层。

## 事实源

- 代码、测试、配置、清单是事实源；文档只在机制、边界、入口或决策变化时更新。
- AI 判断实现时优先读代码/测试/配置，不靠滞后的长篇文档。
