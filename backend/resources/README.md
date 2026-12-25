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

## 子模块

`views.py` 曾是本 app 最重的单文件（1589 行、45 个函数）。现在 `views/` 是一个包，对外仍叫
`resources.views`：`__init__.py` 重导出 12 个公开名，`urls.py` 一行没动。五个 `Pack*Mixin`
按动作族拆开，靠 MRO 拼回 `ResourcePackViewSet`，方法体与拆分前逐字节一致：

    PackImportMixin -> PackStateMixin -> PackExportMixin -> PackRoisMixin -> PackTestMixin
    -> AuditMixin -> ModelViewSet

**`get_permissions` 落在 `PackImportMixin`**（它在 MRO 最前），这是唯一一处跨动作族的方法：
它按 `self.action` 分发写权限，拆到任一子模块都会漏判另一族。新增动作时要在这里同步补
`manage` 名单，否则默认落到 `view`。

**类属性留在 `__init__.py`**：`queryset` / `serializer_class` / `permission_classes` /
`schema` 被所有动作共用，分散到 mixin 会让「这个视图集是什么」无处可看。

| 文件 | 提供 | 管什么 |
|---|---|---|
| `_shared.py` | `logger`、`_safe_extract_zip`、`_find_pack_root` | 纯函数，不碰请求 |
| `schema.py` | `ResourcePackSchema`、`_ROI_*_PARAMETERS` | drf-spectacular 的 operationId |
| `pack_import.py` | `PackImportMixin` | ZIP / 目录两条导入入口、写权限判定 |
| `pack_state.py` | `PackStateMixin` | 激活、停用、校验、扫描、新建 |
| `pack_export.py` | `PackExportMixin` | 导出 ZIP、模板列表、配置 |
| `pack_rois.py` | `PackRoisMixin` | 整包 ROI 读写、单任务增删改、审计 |
| `pack_test.py` | `PackTestMixin` | 包内模板在目标图上试跑 |
| `template_versions.py` | `TemplateVersionViewSet` | 建版本落快照、restore 覆盖 |
| `tags.py` / `annotations.py` / `effectiveness.py` | 三个小视图集 | 各自模型 |
| `template_ops.py` | 函数视图 | 批量导入、引用、校验、版本历史 |
| `template_files.py` | 函数视图 | 按 MIME 发包内模板文件（包根定位已移入 `_shared`） |
| `match_preview.py` | 函数视图 | `cv2.matchTemplate` 实跑预览 |

**不管什么**：子模块之间不互相 import 实现，只 import 同族纯函数（`_shared`、`schema`）；
共享逻辑要下沉到 `_shared.py`，不要在 mixin 之间串。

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
