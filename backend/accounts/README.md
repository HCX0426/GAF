# accounts

用户、游戏账号与认证授权：登录/JWT、API Key、游戏账号凭据加密存储、审计日志。

## 入口

`urls.py` → 挂 `/api/v2/accounts/`。对外 API 全部在 `views.py` + `oauth_views.py`。
`authentication.py` 是 DRF 的 API Key 认证后端，`permissions.py` 是 `RoleBasedPermission`。

## 职责

- 用户体系：`User`（表 `accounts_user`）、注册、登录、JWT 刷新、登出（黑名单）、2FA（TOTP）。
- 游戏账号：`GameAccount` 存账号凭据，密码用 `crypto.py` 的 AES-256-GCM 加解密。
- 会话：`UserSession` 记录设备/IP，支持「登出其他设备」。
- 审计：`audit.py` 写 `AuditLog`（表 `audit_log`），供全站操作留痕。
- OAuth：GitHub / Google 登录在 `oauth_views.py`。
- `services.py` 的 `LogService` 把审计事件推到 protocol 的广播通道。

不管：Worker 令牌生命周期（已抽到 `workers/worker_service.py`）、任务执行、设备控制。

## 依赖

依赖：`workers`、`resources`、`gamestate`、`settings`、`scheduler`、`tasks`、`gaf_core`、`protocol`、
`monitors`、`notifications`、`device_bridge`。
被依赖（按引用次数）：`workers` 16、`tasks` 14、`gamestate` 7、`gaf_core` 6、`scheduler` 4、
`settings` 4、`pipeline` 3、`gaf_ai` 5、`resources` 2、`plugins` 2、`protocol`、`monitors`、
`notifications`、`debug`、`skills`、`executions`。

## 接口

- REST 前缀 `/api/v2/accounts/`：`users/`、`game-accounts/`、`groups/`、`rotation-rules/`、
  `api-keys/`、`audit-logs/`；`auth/login|refresh|logout|register|change-password|agent-tokens/`；
  `auth/2fa/{setup,verify-setup,disable}`、`auth/login-2fa/`、`auth/sessions/`、`login-history/`。
- 无 Celery 任务（`flush_expired_tokens` 在 `tasks/tasks.py`，只是清 JWT 表）。
- 管理命令：`seed_data`、`bind_resource_packs`。

## 数据模型

`User`(accounts_user)、`GameAccount`、`GameAccountGroup`(accounts_gameaccount_group)、
`APIKey`、`LoginHistory`、`UserSession`、`AuditLog`(audit_log)。迁移 21 个。

## 测试

`backend/accounts/tests/`（6 个文件，另有 `conftest.py`）：

    uv run --no-sync pytest backend/accounts/tests -q
