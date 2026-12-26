---
summary: 活跃技术债务清单 — 🔧 待修/待办/待决 和 🚧 进行中 条目 (完整详情)
applies_to: [project]
last_updated: "2026-12-26 (TD-427 闭环 + TD-441 判定 WONTFIX; 活跃清零)"
---

# Active Tech Debts (待修 / 进行中)

> Only active tech debts listed here. Closed/WONTFIX entries moved to `fixed.md` or `wontfix.md`.
>
> 本文件只包含真正活跃的技术债务（🔧 待修/待办/待决 和 🚧 进行中）。
> 已关闭条目（✅ FIXED / ❌ WONTFIX / ❌ INVALIDATED / ❌ EVALUATED）已迁移到 `fixed.md` 或 `wontfix.md`。
>
> **状态**: ✅ 活跃技术债已清零（0 项）

## TD 处理顺序 (2026-07-18 spec-26 强化)

> **来源**: 用户反馈 2026-07-18 — "要是有技术债务，为啥会延后，延后也是指在做完上一个类别接着做，而不是等我的指令"
> **硬约束**: 见 `project_rules.md §4.8` — "延后" = 做完上一个 spec/类别后立即接着做, **不是等用户指令**

**AI 自动接修规则**:
1. 当前 spec 全部 ✅ 后, AI **主动**按优先级 + 登记时间接修下一个 TD, 不等用户指令
2. 优先级排序: P1 > P2 > P3; 同优先级按登记时间 (先登记先修)
3. 批量合并: 若剩余 TD 均 P3 且合计 < 500 行, 合并 1 个 spec 批量处理
4. 单独 spec: 若单个 TD > 500 行或跨模块, 单独开 spec

**"何时修" 字段语义**:
- ✅ 合法写法: "spec-XX 完成后立即接修" / "下一 spec" / "L3 Round N 后接修" (明确触发点)
- ❌ 禁止写法: "后续 Phase" / "下次重构" / "待定" / "看情况" (模糊延后 = 等用户指令)

**完整待修 TD 清单见 tech-debt/README.md 总览表**

---

## TD-XXX: <title> (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P1/P2/P3
- **登记时间**: YYYY-MM-DD
- **来源**: <where this TD was discovered>
- **症状**: <observable symptom>
- **根因**: <root cause>
- **影响**: <impact on functionality/performance/etc>
- **修复方案**: <proposed fix>
- **验证标准**: <how to verify the fix>
- **何时修**: <when to fix>
-->

## 核对记录: LLM 配置对照 magpie 上游文档 (2026-12-26 首核, 2026-12-26 补核)

- **核对时间**: 2026-12-26 两轮
- **来源**: 用户 2026-12-26「配置LLM这块两个项目也参考magpie的GitHub改吧」
- **首核结论（已过期，保留作对照）**: 曾判"已完全对齐、无需改动"。**该结论不成立** —— 只比对了设置页那一路，漏了真正跑模型的那一路，见下面两条真缺陷。
- **补核发现并已修**:
  - 空 key 兜底一律 `not-needed`：设置页目录请求报 `Bearer magpie-gaf`（记作 `gaf`），跑模型那一发报 `not-needed`，同一应用在用量页分成两笔。修法：端口/路径/应用名收进 `gaf_ai/magpie_gateway.py` 单处定义，`magpie_api_key()` 按端点决定空 key 兜底（`gaf_ai/agent/llm_adapter.py`、`gaf_ai/llm_service.py` 两路都改走它）。
  - 探活只校验 `name`：任何回 `{"name":"magpie"}` 的占位服务都被当网关，到拉目录才炸。修法：`name` 与 `version` 都要有。
- **仍未跟的上游面**（记在下面"刻意未跟"里，不是遗漏）：
- **上游逐条对齐情况**: 端口读 `settings.json` 的 `port`、缺省 3425；`GET /api/hello` 探活 ≤1s 且失败静默降级；`XDG_CONFIG_HOME/magpie` 优先、否则 `~/.config/magpie`（不用 `%APPDATA%`）；该文件只读；key 预填 `magpie-<应用名>`；网关作为**新增一档**供应商、不替换用户原有供应商；base 归一到 `/v1` 并砍掉精确后缀；免费路由 `group/cheap-first` 当普通模型名用、不抬 `max_tokens`。
- **实测**: 本机网关在线（`/api/hello` 回 `{"name":"magpie","version":"0.1.7463"}`）；`/v1/models` 返 14 条，首条 `group/cheap-first` 带 `display_name` / `context_window:512000` / `max_output_tokens:128000` / `reasoning_levels` / `modalities`，两个项目读的字段都在；`group/cheap-first` 在 `max_tokens=4096` 下回 200。
- **刻意未跟的上游新面**（不是欠债，是取舍）：`?kind=image,video,…` 分类（rolecard 侧按用途分档，另记）、`?format=text`、`/v1/models/{id}`、`X-Magpie-Session` / `X-Magpie-Account`、`/v1/magpie/*`（route/quotas/usage/limit）、`/v1/magpie/native/<provider>/<path>`、`POST /v1/magpie/usage/requests`、推理档位（`reasoning_levels`）。理由：两个项目只发 chat 请求、不做多模态与用量台账；要扩时按上游文档加，别自己发明字段。

---

## 核对记录: CI 与本地门禁的职责重划 (2026-12-26)

- **来源**: 用户 2026-12-26「有些冗余, 过时的钩子和CI, 测试都删了…有些github自动触发的冗余流程也不要了」
- **事实**: `.github/workflows/ci.yml` 的 backend job 从建仓起就没跑完过 —— `submodules: true` 要克隆私有子模块 `dev-skills`, 它引用的 `secrets.DEV_SKILLS_TOKEN` 从未配置（`gh secret list` 为空）, checkout 直接 fatal, 后端四步全部 skipped。同时 frontend job 的 `npm run lint` 有 3 个真实错误（`passwordStrength.ts` 两处 `any`、`LiveAnnotationTab.tsx` 一处无用赋值）, 本机复现同样是红。**结论: 这份 CI 一个月内没有产出过任何信号, 只剩每次 push 烧掉一次 runner。**
- **已改**:
  1. 修掉那 3 个 lint 错误（`any` 换成上游导出的 `ZxcvbnResult`; `templateBase64` 改声明无初值）。
  2. `gate-manifest.json` 补三步前端判据（`frontend-lint` / `frontend-test` / `frontend-build`, 均 `mode: full` 且 `cwd: frontend`）—— 此前前端质量只存在于那份从没跑通的 CI 里, 本地零覆盖。
  3. `ci.yml` 重写: 触发只剩 `workflow_dispatch`; 删 backend 的 `submodules` 与 `DEV_SKILLS_TOKEN`（拿不到私有仓权限, 这条路本机无解）; job 收窄为 `cold-install`（干净 Windows 从零装依赖 + `compileall` + `import backend, worker` 冒烟）与 `frontend`（`npm ci` + `lint` + `build`）。本地门禁已覆盖的 pytest / vitest 不再在 CI 重复。
  4. `docs/architecture/cross-cutting/pre-commit-stages.md` §4 同步: 兜底从「CI 的 backend/frontend job」改成「本地 `gate.py --full` 的 `frontend-lint` / `frontend-build` 步」, 并写明 CI 为何不再产出信号。
- **验证**: `gate.py --manifest gate-manifest.json --full` 六步全过; `npx eslint . --quiet` 零错误; `npx tsc -b` 零错误; `scripts/tests/` 605 passed。
- **刻意不动**: `.pre-commit-config.yaml` 的三组钩子（commit 热路径 + pre-push 重活）职责已分工清楚。原先 TD-438 记的两组重复钩子已于 2026-12-26 处理（证据组已合并、spec 组评估为链式依赖不合并），见 `fixed-tech-debt.md`。
