# settings

系统设置：无人值守策略、LLM 配置（含 API Key 加密）、功能开关、AppSettings、诊断与清理。

## 入口

`urls.py` → `/api/v2/settings/`。`feature_flags.py` 是集中开关查询入口（永不抛异常）；
`crypto.py` 用 Fernet 加解密 `LLMConfig.api_key`。

## 职责

- `UnattendedStrategy`、`LLMConfig`（`settings_llm_config`）、`FeatureFlag`（`feature_flag`）、
  `AppSettings`（表 `tasks_appsettings`，历史前缀）。
- 视图：`llm-config/`、`feature-flags/`、`app-settings/`、`unattended-strategy/`、`agent-debug/`、
  `wait-when-background/`、`diagnostic/`、`cleanup/`、`config-generator/`、`config-migration/`。
- **别和 `backend/config/settings/` 搞混**：那个是 Django 配置包（base/dev/test/prod），
  这个是 Django app（`settings` 在 `INSTALLED_APPS` 里）。

## 依赖

依赖：`accounts` 4、`gaf_core` 2、`gaf_ai` 1、`tasks` 1。
被依赖：`accounts` 3、`workers` 4、`gaf_ai` 4、`scheduler` 2、`gaf_core`。

## 接口

- REST `/api/v2/settings/`：见上。无 Celery 任务、无管理命令。

## 数据模型

`UnattendedStrategy`(settings_unattended_strategy)、`LLMConfig`(settings_llm_config)、
`FeatureFlag`(feature_flag)、`AppSettings`(tasks_appsettings)。迁移 9 个。

## 不管什么

- 账号级偏好（`accounts`）。
- 通知偏好与告警规则（`notifications`、`monitors`）。
- Django 项目配置本身（`config/settings/`），两者同名不同物。

## 测试

`backend/settings/tests/`（4 个文件）：

    uv run --no-sync pytest backend/settings/tests -q
