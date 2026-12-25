# platforms/windows

Windows 平台设备能力实现，由 `platforms/registry.py` 按当前 OS 选择加载。

## 入口

- 截图：`screenshot.py` 的 `WindowsScreenshotHandler`（DXGI/GDI/PrintWindow/ADB 路由）
- 输入：`input.py` 的 `WindowsInputHandler`
- 发现：`discovery.py` 的 Windows 进程/窗口发现
- DXGI 底层：`_dxgi.py` 的 `DXGICapture`

## 职责

把 Windows 原生截图、输入与窗口发现封装成 `platforms/base.py` 定义的平台接口。
`_dxgi_com.py` 只承载 DXGI/D3D11 的纯 ctypes COM 常量、GUID、vtable 调用与结构体；
`_dxgi.py` 只负责 `DXGICapture` 生命周期与帧读取。

不管什么：设备记录/权限/心跳（`workers`）、协议帧与 WS 会话（`protocol`）、
任务派发与执行语义（`tasks`）、跨平台路由选择（`platforms/registry.py`）。

## 依赖

标准库 + `numpy` + 第三方平台库；只依赖同包内模块与 `platforms/base.py`，
不 import 任何 Django app。被 `workers`/`accounts` 通过 `device_bridge` 间接使用。

## 接口

- `WindowsScreenshotHandler`、`WindowsInputHandler`（继承 `platforms/base.py` 抽象基类）
- `DXGICapture.initialize(hwnd=0) -> bool`、`capture() -> np.ndarray | None`、
  `capture_window(hwnd: int) -> np.ndarray | None`、`release() -> None`
- `_dxgi_com` 仅供 `_dxgi.py` 内部导入，不作为包外公开接口

## 测试/验证

在 GAF 仓库根目录运行 `.venv\Scripts\python.exe -m pytest backend/device_bridge/tests -o addopts="" -q`

70 条用例覆盖截图路由、DXGI 窗口裁剪、输入与发现；改动 DXGI COM 声明或采集逻辑须全跑。
