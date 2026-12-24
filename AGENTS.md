# GAF 开发规则

## 通用规则
- 必读并遵守 `dev-skills/AGENTS.md`（L0 唯一权威入口）。原则、计划、验证分层
  （pre-commit / fast / full / CI）、提交纪律、教训沉淀与夜间 review、技能清单、
  集成模型、迁移前置都在那里，本项目不重复写。

## 项目专属规则
- `rules/env-hardrules.md` — 每次对话都适用的硬约束：Python 环境见 N188、PowerShell 7、
  Git 回退前检查、Commit message 纪律（N188/N190/N207/N208 + N192/N204 常驻提醒）。
- `rules/project_rules.md` — GAF 项目规则：环境/端口、代码规范与跨平台约束、文档分层、
  Git 粒度与授权边界、L3 循环模式、变更操作与同步检查、技术债务、N## 出清。
- `.ai-memory/meta/ai-operating-handbook.md` — L2 自治边界与命令细节（Part 1/2）。
- `skills/pipeline-task-diagnosis/SKILL.md` — 领域技能，命中失败关键词时按需加载。

## 事实源
- 代码/测试/配置是事实源、文档最小化口径 → `dev-skills/docs/code-standards.md`「代码是事实源，文档最小化」
- 门禁步骤：`gate-manifest.json`（fast/full）；静态检查不在门禁里，见 `docs/architecture/cross-cutting/pre-commit-stages.md` §4。
- 架构与规范：`docs/architecture/`、`docs/standards/`；文档导航 `docs/README.md`。

## 模块地图
- 后端模块索引：`backend/README.md`（每个 app 一句话职责 + 入口 + 测试命令 + 新增 app 清单）。
- **改某个 app 之前先读 `backend/<app>/README.md`**：入口、职责边界、依赖、接口、数据模型、测试都在那一份里，
  不需要再翻 `docs/architecture/` 找同一件事。
- 跨 app 的稳定决策才进 `docs/`（`docs/architecture/` 是全局结构，不是模块手册）；模块说明跟着模块走。
