# plugins

插件系统：上传 zip 包、安装/卸载/启停/重载、沙箱执行 hook。插件解压到数据根下的
`plugins_data/`（安装包形态 = `%APPDATA%\GAF\plugins_data`，开发态 = 仓库的
`backend/plugins_data/`，仓库里只有一个 `.gitkeep`，运行时才写）。不落安装目录：
覆盖安装会整目录替换 `resources/`，插件会跟着丢。

## 入口

`urls.py` → `/api/v2/plugins/`，全部是 APIView（没有 ViewSet/序列化器）。

## 职责

- `PluginPackage`：包元数据；`PluginHook`：hook 注册；`PluginSandbox`：沙箱执行记录。
- 安装路径：`settings.DATA_DIR/plugins_data/<name>/<version>`（`views.py` 380/458/566 行）。
- 视图：`upload/`、`<pk>/{install,uninstall,toggle,reload,sandbox-exec}/`、根列表。

## 依赖

依赖：`accounts` 2、`gaf_core` 1。被依赖：`accounts` 2。

## 接口

- REST `/api/v2/plugins/`：见上 7 条路径。
- 无 Celery 任务、无管理命令。

## 数据模型

`PluginHook`(plugins_pluginhook)、`PluginPackage`(plugins_pluginpackage)、`PluginSandbox`(plugins_pluginsandbox)。
迁移 2 个。

## 不管什么

- 技能定义（`skills`，YAML 驱动）。
- AI 自定义技能（`gaf_ai.CustomSkill`，另一套）。
- 插件运行时的设备访问；一律经 `device_bridge` 与 `workers`。

## 测试

`backend/plugins/tests/`（3 个文件）：

    uv run --no-sync pytest backend/plugins/tests -q
