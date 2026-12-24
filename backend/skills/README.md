# skills

技能（Skill）定义与执行：YAML 描述的一套操作步骤，由引擎匹配场景后交给执行器跑。
另有技能市场（发布 / 导入 / 评价）。

## 入口

`urls.py` → `/api/v2/skills/`。执行主路径是 `executor.py`，加载校验在 `loader.py`，
关键词/场景匹配在 `engine.py`。

## 职责

- `loader.py`：读 YAML、校验字段。
- `engine.py`：按关键词与场景挑技能。
- `executor.py`：按 YAML 步骤执行（当前唯一的执行路径）。
- 市场：`SkillDefinition`、`SkillMarketItem`（表 `skills_marketitem`）、`SkillMarketReview`。

## 依赖

依赖：`gaf_ai` 3、`accounts` 1。
被依赖：`debug`、`gaf_ai` 3。

## 接口

- REST `/api/v2/skills/`：`skills/`、`market/`（`publish/`、`<id>/import/`、`<id>/review/`）。
- 无 Celery 任务、无管理命令。

## 数据模型

`SkillDefinition`、`SkillMarketItem`、`SkillMarketReview`。迁移 4 个。

## 不管什么

- Pipeline 图与节点编排（`pipeline`）。
- AI 自定义技能（`gaf_ai.CustomSkill`，另一套，别混）。
- 插件热加载（`plugins`）。

## 测试

`backend/skills/tests/`（2 个文件）：

    uv run --no-sync pytest backend/skills/tests -q
