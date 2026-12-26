"""LDOpenGLCapture 初始化、可用性检测与 capture() 转换。

从 ``test_ldopengl.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from devices.adb.device import LDOPENGL_METHOD
from platforms.windows.ldopengl import (
    LDOPENGL_DLL_PATHS,
    LDOPENGL_V3_HEIGHT_OFFSET,
    LDOPENGL_V3_WIDTH_OFFSET,
    LDPLAYER_REG_PATHS,
    LDPLAYER_WINDOW_CLASS,
    LDPLAYER_WINDOW_CLASSES,
    LDOpenGLCapture,
)

pytestmark = pytest.mark.e2e

class TestLDOpenGLConstants:
    """常量定义测试"""

    def test_ldopengl_method_constant(self):
        """LDOPENGL_METHOD 常量值"""
        assert LDOPENGL_METHOD == "ldopengl"

    def test_ldplayer_window_class(self):
        """LDPlayer 窗口类名常量"""
        assert LDPLAYER_WINDOW_CLASS == "LDPlayerWnd"

    def test_ldplayer_window_classes_tuple(self):
        """LDPlayer 窗口类名元组 (v3: 包含 LDPlayer 14 的类名)"""
        assert isinstance(LDPLAYER_WINDOW_CLASSES, tuple)
        assert "LDPlayerWnd" in LDPLAYER_WINDOW_CLASSES
        assert "LDPlayerMainFrame" in LDPLAYER_WINDOW_CLASSES

    def test_v3_offset_constants(self):
        """v3 offset constants (deprecated IReadPixelsClass layout, kept for reference)"""
        assert LDOPENGL_V3_WIDTH_OFFSET == 0x6C
        assert LDOPENGL_V3_HEIGHT_OFFSET == 0x70

    def test_dll_paths_tuple(self):
        """DLL 路径候选元组"""
        assert isinstance(LDOPENGL_DLL_PATHS, tuple)
        assert "ldopengl64.dll" in LDOPENGL_DLL_PATHS
        assert len(LDOPENGL_DLL_PATHS) >= 3

    def test_registry_paths_tuple(self):
        """注册表路径候选元组"""
        assert isinstance(LDPLAYER_REG_PATHS, tuple)
        assert r"SOFTWARE\leidian\LDPlayer9" in LDPLAYER_REG_PATHS
        # Ensure coverage for LDPlayer 4 / X / 12 / 14 versions.
        assert r"SOFTWARE\leidian\LDPlayer4" in LDPLAYER_REG_PATHS
        assert r"SOFTWARE\leidian\LDPlayerX" in LDPLAYER_REG_PATHS
        assert r"SOFTWARE\leidian\LDPlayer12" in LDPLAYER_REG_PATHS
        assert r"SOFTWARE\leidian\LDPlayer14" in LDPLAYER_REG_PATHS


class TestLDOpenGLCaptureInit:
    """LDOpenGLCapture 初始化测试"""

    def test_default_init(self):
        """默认初始化"""
        cap = LDOpenGLCapture()
        assert cap._ldplayer_dir is None
        assert cap._dll is None
        assert cap._capture_fn is None
        # P1-1: v2 API fields should also be initialized to None/0.
        assert cap._capture_frame_fn is None
        assert cap._get_frame_info_fn is None
        assert cap._copy_frame_fn is None
        assert cap._release_frame_fn is None
        # v3 API field should be initialized to None.
        assert cap._create_instance_fn is None
        assert cap._api_version == 0
        assert cap._initialized is False

    def test_init_with_explicit_dir(self):
        """显式指定 LDPlayer 目录"""
        cap = LDOpenGLCapture(ldplayer_dir="C:/LDPlayer9")
        assert cap._ldplayer_dir == Path("C:/LDPlayer9")

    def test_init_with_none_dir(self):
        """显式传入 None"""
        cap = LDOpenGLCapture(ldplayer_dir=None)
        assert cap._ldplayer_dir is None


class TestLDOpenGLAvailability:
    """is_available() 平台检测测试"""

    @patch('platforms.windows.ldopengl.platform.system', return_value='Linux')
    def test_unavailable_on_linux(self, mock_system):
        """Linux 平台不可用"""
        cap = LDOpenGLCapture()
        assert cap.is_available() is False

    @patch('platforms.windows.ldopengl.platform.system', return_value='Darwin')
    def test_unavailable_on_macos(self, mock_system):
        """macOS 平台不可用"""
        cap = LDOpenGLCapture()
        assert cap.is_available() is False

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_unavailable_when_dll_not_found(self, mock_system):
        """Windows 平台但 DLL 未找到"""
        cap = LDOpenGLCapture()
        with patch.object(cap, '_find_dll', return_value=None):
            assert cap.is_available() is False

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_available_when_dll_loadable(self, mock_system):
        """Windows 平台且 DLL 可加载"""
        cap = LDOpenGLCapture()
        mock_dll = MagicMock()
        mock_fn = MagicMock()
        mock_dll.ldopengl_capture = mock_fn
        with patch.object(cap, '_find_dll', return_value=Path("C:/fake/ldopengl64.dll")), \
             patch('ctypes.CDLL', return_value=mock_dll):
            assert cap.is_available() is True


class TestLDOpenGLCapture:
    """capture() 方法测试"""

    @patch('platforms.windows.ldopengl.platform.system', return_value='Linux')
    def test_capture_returns_none_on_non_windows(self, mock_system):
        """非 Windows 平台 capture 返回 None"""
        cap = LDOpenGLCapture()
        assert cap.capture(hwnd=12345, width=720, height=1280) is None

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_capture_success(self, mock_system):
        """成功截图返回 BGR numpy 数组"""
        cap = LDOpenGLCapture()
        width, height = 4, 2
        # Simulate BGRA buffer (4 pixels * 4 bytes = 16 bytes)
        bgra_data = bytes([
            10, 20, 30, 255,  # pixel 0: B=10, G=20, R=30, A=255
            40, 50, 60, 255,  # pixel 1
            70, 80, 90, 255,  # pixel 2
            100, 110, 120, 255,  # pixel 3
        ])

        def fake_capture_fn(hwnd, w, h, buffer):
            """Mock capture function that fills buffer with test data"""
            for i, b in enumerate(bgra_data):
                buffer[i] = b
            return 0  # success

        # Bypass _ensure_loaded and inject mock capture function directly
        cap._initialized = True
        cap._api_version = 1  # P1-1: must set v1 API version explicitly
        cap._capture_fn = fake_capture_fn

        result = cap.capture(hwnd=12345, width=width, height=height)

        assert result is not None
        assert result.shape == (height, width, 3)
        # BGR (drop alpha): pixel 0 should be [10, 20, 30]
        assert result[0, 0, 0] == 10  # B
        assert result[0, 0, 1] == 20  # G
        assert result[0, 0, 2] == 30  # R

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_capture_failure_returns_none(self, mock_system):
        """ldopengl_capture 返回非零错误码"""
        cap = LDOpenGLCapture()

        def fake_capture_fn(hwnd, w, h, buffer):
            return 1  # non-zero = error

        cap._initialized = True
        cap._api_version = 1  # P1-1: must set v1 API version explicitly
        cap._capture_fn = fake_capture_fn

        result = cap.capture(hwnd=12345, width=720, height=1280)
        assert result is None
