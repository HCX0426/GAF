# device_bridge

跨平台设备抽象包：设备/窗口/模拟器的发现、截图、输入、验证。不是 Django app（无 `apps.py`、
无 `models.py`、无 migrations），是纯 Python 包，被 `workers` 与 `accounts` 直接 import。

## 入口

`platforms/registry.py` 按当前 OS 选实现；`discovery/__init__.py` 对外暴露发现能力；
`handlers/screenshot.py`、`handlers/verify.py` 是截图与校验的高层封装。

## 职责

- `platforms/windows/`：`_dxgi`、`_bitblt`、`_printwindow`、`_adb_screenshot`、`_adb_input`、
  `window_info`、`input`、`process`、`discovery`、`ld_opengl`（雷电模拟器 OpenGL 截图）。
- `platforms/macos/`、`platforms/linux/`：同名三件套（screenshot / input / discovery）。
- `discovery/windows.py`、`discovery/emulator.py`、`discovery/emulator_lifecycle.py`：模拟器启停。
- `maa_converter.py`：把内部描述转成 MaaFramework Pipeline JSON。
  包名里的「bridge」不代表有 `Bridge` 类，别去找。

## 依赖

只依赖标准库 + 第三方平台库，**不 import 任何 Django app**。
被依赖：`workers` 32 处、`accounts` 1 处。

## 接口

没有 HTTP / WS / Celery 入口，纯函数与类。典型用法见 `platforms/base.py` 的抽象基类。

## 数据模型

无（无 ORM）。

## 不管什么

- 设备记录、权限与心跳（`workers`）。
- 协议帧与 WS 会话（`protocol`）。
- 任务派发与执行语义（`tasks`）；本包只提供平台能力。

## 测试

`backend/device_bridge/tests/`（6 个文件，Windows 相关）：

    uv run --no-sync pytest backend/device_bridge/tests -q
