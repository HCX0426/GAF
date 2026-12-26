# workers

执行节点（Worker）与设备（Device）的登记、心跳、令牌，以及设备侧远程操作（截图/输入/识别/锁）。

## 入口

`urls.py` → 在 `/api/v2/` 根挂载（不加子前缀）。资源路径直接是 `agents/`、`devices/`、`device-groups/`。
WebSocket：`routing.py` → `ws/devices/<device_id>/adb-logs/`（`AdbLogStreamConsumer`）。
`apps.py::ready()` 是唯一带副作用的 AppConfig：注册 `Device` 信号，并在 runserver/Daphne 下
确保 `is_local=True` 的本地 Worker 记录存在、再起设备心跳线程。本地记录是入口同机免 Token
WebSocket 鉴权的前提，也让干净安装不依赖开发用 `seed_data`。单机形态下没有别的入口
（gunicorn/systemd 部署目标已不存在）。

## 职责

- `worker_service.py`：Worker 令牌的签发/校验/吊销（从 accounts 抽出）。
- `worker_runtime.py`：本地 Worker 建档与设备心跳线程；Worker 生命周期唯一 Owner 是
  `gaf_daemon`（开发）或打包态 Electron，后端不自启 Worker。
- `view_sets/`：9 个拆分文件（`crud` `capture` `input` `recognition` `scan_register`
  `capability` `app_info` `lock_stats` + `__init__`），设备 CRUD 与远程能力都在这里。
- `services/device_identity.py`：`find_device_by_identity()` 设备去重身份键。
- `game_binding.py`：设备 ↔ GameProfile 绑定（懒加载，避开循环导入）。
- `signals.py`：`Device` 保存后广播 `device.updated`。

## 依赖

依赖：`device_bridge` 32、`accounts` 16、`protocol` 10、`gaf_core` 9、`gamestate` 5、`settings` 4、
`resources` 2、`scheduler`、`tasks`。
被依赖：`tasks` 17、`protocol` 14、`scheduler` 11、`pipeline` 9、`monitors` 6、`accounts` 5、
`gamestate` 3。

## 接口

- REST `/api/v2/agents/`、`/api/v2/devices/`、`/api/v2/device-groups/`；
  设备子路径：`scan/`、`register/`、`check-compatibility/`、`platform-capabilities/`、
  `<id>/{screenshot,test-screenshot,lock,unlock,stats,click,input,template-match,color-detect,app,info}/`、
  `emulator-lifecycle/`。
- WS `ws/devices/<device_id>/adb-logs/`。无 Celery 任务。
- 管理命令：`seed_devices`。

## 数据模型

`Worker`(workers_worker)、`Device`(默认表名 `workers_device`)、`DeviceGroup`(workers_devicegroup)。迁移 21 个。

## 不管什么

- 任务派发与执行（`tasks`）。
- 协议帧解析（`protocol`）。
- 跨平台截图/输入实现（`device_bridge`）；本 app 只登记与转发。

## 测试

`backend/workers/tests/`（7 个文件）：

    uv run --no-sync pytest backend/workers/tests -q
