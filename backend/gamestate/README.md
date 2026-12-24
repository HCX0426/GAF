# gamestate

游戏档案与状态：`GameProfile` 把「一款游戏」的规则、默认流程、允许设备类型收拢成一条记录，
任务/设备/账号都挂到它上面；另有状态规则与状态快照。

## 入口

`urls.py` → `/api/v2/gamestate/`。视图都在 `views.py`（三个 ViewSet + bind/unbind 子动作）。
`GameProfile` 是全站外键收敛点（R37 P1 之后很多表都指向它）。

## 职责

- `GameProfile`（表 `game_profile`）：游戏身份、默认 TaskChain、允许设备类型、routine 路径。
- `GameStateRule`：状态判定规则；`GameStateSnapshot`：状态快照。
- `GameVersionCheck`（表 `gamestate_game_version_check`）：版本核对。
- bind/unbind 子动作：`bind-task`/`unbind-task`、`bind-task-chain`/`unbind-task-chain`、
  `bind-account`/`unbind-account`。
- 注意：本 app 引 `pipeline` 8 次，是它依赖最重的外部模块，边界偏了。

## 依赖

依赖：`pipeline` 8、`accounts` 7、`tasks` 6、`workers` 3、`gaf_core` 2、`resources` 2。
被依赖：`accounts` 5、`workers` 5、`tasks`、`scheduler`、`resources`、`pipeline` 2。

## 接口

- REST `/api/v2/gamestate/`：`game-profiles/`、`rules/`、`snapshots/`，profile 下带上面那组 bind/unbind 动作。
- 无 Celery 任务、无管理命令。

## 数据模型

`GameProfile`(game_profile)、`GameStateRule`、`GameStateSnapshot`、`GameVersionCheck`。迁移 10 个
（含删 `ScreenState`、`default_routine` → `TaskChain` 的收敛）。

## 不管什么

- 任务执行与状态机（`tasks`）。
- 链式编排（`pipeline`）。
- 设备控制与截图（`workers`、`device_bridge`）。

## 测试

`backend/gamestate/tests/`（3 个文件）：

    uv run --no-sync pytest backend/gamestate/tests -q
