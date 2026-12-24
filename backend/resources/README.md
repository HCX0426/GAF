# resources

资源包（ResourcePack）与模板图：模板是识别用的图片与 ROI 配置，`resources/` 目录是模板图的
**单一事实源**，不再往 MEDIA_ROOT 复制。

## 入口

`urls.py` → `/api/v2/resources/`。导入逻辑在 `import_utils.py`，校验在 `validators.py`。

## 职责

- 资源包：`ResourcePack` 版本、导入导出、`version-history/`。
- 模板：`Template` / `TemplateVersion` / `TemplateAnnotation`（ROI 标注）/ `Tag`。
- 质量评估：`RecognizerBenchmark`、`TemplateEffectiveness`（表 `tasks_templateeffectiveness`，
  历史遗留前缀，别改）。
- `validators.py`：Schema、版本号、完整性校验。

## 依赖

依赖：`tasks` 7、`gaf_core` 2、`accounts` 2、`monitors`、`gamestate`。
被依赖：`tasks` 12、`workers` 2、`accounts` 5、`gamestate` 2、`scheduler`。

## 接口

- REST `/api/v2/resources/`：`resource-packs/`、`template-versions/`、`annotations/`、`tags/`、
  `template-effectiveness/`；另有 `templates/`、`templates/batch-import/`、`templates/check-references/`、
  `templates/files/<pack_id>/<path>`、`validation/`、`template-match-preview/`、
  `resource-packs/<pk>/version-history/`。
- 无 Celery 任务。管理命令：`migrate_resource_pack`、`cleanup_media_resource_packs`。

## 数据模型

`ResourcePack`、`Tag`、`Template`、`TemplateVersion`、`TemplateAnnotation`、`RecognizerBenchmark`、
`TemplateEffectiveness`。迁移 9 个。

## 不管什么

- 任务如何使用资源包（`tasks`）。
- 游戏档案与状态规则（`gamestate`）。
- 模板图匹配算法；本 app 只存与分发。

## 测试

`backend/resources/tests/`（1 个文件）+ 顶层 `backend/tests/test_resource_pack.py`：

    uv run --no-sync pytest backend/resources/tests -q
