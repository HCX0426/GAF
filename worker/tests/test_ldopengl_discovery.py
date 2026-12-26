"""PID 查找 / DLL 发现 / 窗口查找 / ADB 集成 / 降级链 / 单例。

从 ``test_ldopengl.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch

import numpy as np
import platforms.windows.ldopengl as _ldopengl_mod
import pytest
from devices.adb.device import ADBDevice
from platforms.windows.ldopengl import (
    LDPLAYER_WINDOW_CLASSES,
    LDOpenGLCapture,
    get_ldopengl_capture,
)

pytestmark = pytest.mark.e2e

class TestGetPidFromHwnd:
    """_get_pid_from_hwnd() static method tests."""

    @patch('platforms.windows.ldopengl.platform.system', return_value='Linux')
    def test_returns_zero_on_non_windows(self, mock_system):
        """Non-Windows platforms return 0."""
        assert LDOpenGLCapture._get_pid_from_hwnd(12345) == 0

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_returns_pid_from_get_window_thread_process_id(self, mock_system):
        """Returns the PID written by GetWindowThreadProcessId."""
        mock_user32 = MagicMock()

        def fake_get_pid(hwnd, pid_ptr):
            pid_ptr._obj.value = 5555
            return 1  # thread id

        mock_user32.GetWindowThreadProcessId = fake_get_pid
        with patch('ctypes.windll', new=MagicMock(user32=mock_user32)):
            pid = LDOpenGLCapture._get_pid_from_hwnd(99999)
        assert pid == 5555

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_returns_zero_on_exception(self, mock_system):
        """Returns 0 when GetWindowThreadProcessId raises."""
        mock_user32 = MagicMock()
        mock_user32.GetWindowThreadProcessId.side_effect = OSError("fail")
        with patch('ctypes.windll', new=MagicMock(user32=mock_user32)):
            pid = LDOpenGLCapture._get_pid_from_hwnd(99999)
        assert pid == 0


class TestFindDLL:
    """_find_dll() 方法测试"""

    def test_find_dll_in_explicit_dir(self, tmp_path):
        """在显式指定的目录中找到 DLL"""
        # Create fake DLL file
        dll_file = tmp_path / "ldopengl64.dll"
        dll_file.write_bytes(b"fake dll")

        cap = LDOpenGLCapture(ldplayer_dir=str(tmp_path))
        found = cap._find_dll()
        assert found == dll_file

    def test_find_dll_in_explicit_subdir(self, tmp_path):
        """在显式指定目录的子路径中找到 DLL"""
        # Create in shell/ subdirectory
        shell_dir = tmp_path / "shell"
        shell_dir.mkdir()
        dll_file = shell_dir / "ldopengl64.dll"
        dll_file.write_bytes(b"fake dll")

        cap = LDOpenGLCapture(ldplayer_dir=str(tmp_path))
        found = cap._find_dll()
        assert found == dll_file

    def test_find_dll_returns_none_when_not_found(self):
        """找不到 DLL 返回 None"""
        cap = LDOpenGLCapture(ldplayer_dir="/nonexistent/path")
        with patch.object(LDOpenGLCapture, '_find_ldplayer_dir_from_registry', return_value=None), \
             patch('shutil.which', return_value=None):
            assert cap._find_dll() is None

    def test_find_dll_via_registry(self, tmp_path):
        """通过注册表发现 LDPlayer 目录"""
        dll_file = tmp_path / "ldopengl64.dll"
        dll_file.write_bytes(b"fake dll")

        cap = LDOpenGLCapture()
        with patch.object(
            LDOpenGLCapture,
            '_find_ldplayer_dir_from_registry',
            return_value=tmp_path,
        ), \
             patch('shutil.which', return_value=None):
            found = cap._find_dll()
            assert found == dll_file


class TestFindLDPlayerDirFromRegistry:
    """_find_ldplayer_dir_from_registry() 静态方法测试"""

    @patch('platforms.windows.ldopengl.platform.system', return_value='Linux')
    def test_returns_none_on_non_windows(self, mock_system):
        """非 Windows 平台返回 None"""
        assert LDOpenGLCapture._find_ldplayer_dir_from_registry() is None

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_returns_none_when_registry_empty(self, mock_system):
        """注册表无 LDPlayer 项时返回 None"""
        with patch('winreg.OpenKey', side_effect=OSError("not found")):
            assert LDOpenGLCapture._find_ldplayer_dir_from_registry() is None


class TestFindLDPlayerWindow:
    """find_ldplayer_window() 静态方法测试"""

    @patch('platforms.windows.ldopengl.platform.system', return_value='Linux')
    def test_returns_zero_on_non_windows(self, mock_system):
        """非 Windows 平台返回 0"""
        assert LDOpenGLCapture.find_ldplayer_window() == 0

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_find_window_by_first_class(self, mock_system):
        """通过第一个窗口类名 (LDPlayerWnd) 找到 LDPlayer 窗口"""
        mock_user32 = MagicMock()
        mock_user32.FindWindowW.return_value = 12345
        with patch('ctypes.windll', new=MagicMock(user32=mock_user32)):
            hwnd = LDOpenGLCapture.find_ldplayer_window()
        assert hwnd == 12345
        # First call should use the first class name in LDPLAYER_WINDOW_CLASSES.
        call_args = mock_user32.FindWindowW.call_args_list[0][0]
        assert call_args[0] == LDPLAYER_WINDOW_CLASSES[0]

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_find_window_by_second_class_ldplayer14(self, mock_system):
        """LDPlayer 14 uses LDPlayerMainFrame class — found on second lookup."""
        mock_user32 = MagicMock()
        # First class (LDPlayerWnd) returns 0, second (LDPlayerMainFrame) succeeds.
        mock_user32.FindWindowW.side_effect = [0, 67890]
        with patch('ctypes.windll', new=MagicMock(user32=mock_user32)):
            hwnd = LDOpenGLCapture.find_ldplayer_window()
        assert hwnd == 67890
        # Verify both class names were tried.
        first_call = mock_user32.FindWindowW.call_args_list[0][0]
        second_call = mock_user32.FindWindowW.call_args_list[1][0]
        assert first_call[0] == "LDPlayerWnd"
        assert second_call[0] == "LDPlayerMainFrame"

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_find_window_fallback_by_title(self, mock_system):
        """所有类名查找失败时通过标题查找"""
        mock_user32 = MagicMock()
        # Two class lookups fail, third call (by title) succeeds.
        mock_user32.FindWindowW.side_effect = [0, 0, 67890]
        with patch('ctypes.windll', new=MagicMock(user32=mock_user32)):
            hwnd = LDOpenGLCapture.find_ldplayer_window()
        assert hwnd == 67890

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_find_window_returns_zero_when_not_found(self, mock_system):
        """找不到窗口返回 0"""
        mock_user32 = MagicMock()
        mock_user32.FindWindowW.return_value = 0
        with patch('ctypes.windll', new=MagicMock(user32=mock_user32)):
            hwnd = LDOpenGLCapture.find_ldplayer_window()
        assert hwnd == 0


class TestADBDeviceLDOpenGLIntegration:
    """ADBDevice._capture_ldopengl() 集成测试"""

    def test_ldopengl_method_in_fallback_order(self):
        """LDOPENGL_METHOD 应在 fallback_order 中"""
        # fallback_order is defined inline in capture_screen, verify constant exists
        # and is referenced in the source

        import devices.adb.device as device_module
        source = Path(device_module.__file__).read_text(encoding='utf-8') + \
            Path(device_module.__file__).parent.joinpath('adb_capture.py').read_text(encoding='utf-8')
        assert "LDOPENGL_METHOD" in source
        assert "LDOPENGL_METHOD, SCRCPY_METHOD" in source or \
               "LDOPENGL_METHOD,SCRCPY_METHOD" in source or \
               "LDOPENGL_METHOD" in source

    def test_ldopengl_method_in_method_map(self):
        """LDOPENGL_METHOD 应在 method_map 中"""

        import devices.adb.device as device_module
        source = Path(device_module.__file__).read_text(encoding='utf-8') + \
            Path(device_module.__file__).parent.joinpath('adb_capture.py').read_text(encoding='utf-8')
        assert "LDOPENGL_METHOD: self._capture_ldopengl" in source

    def test_capture_ldopengl_method_exists(self):
        """ADBDevice 应有 _capture_ldopengl 方法"""
        assert hasattr(ADBDevice, '_capture_ldopengl')

    @patch('platforms.windows.ldopengl.platform.system', return_value='Linux')
    def test_capture_ldopengl_raises_on_non_windows(self, mock_system):
        """非 Windows 平台应抛出 RuntimeError"""
        device = ADBDevice()
        device._status = MagicMock()
        device._status.value = 'connected'
        # Bypass require_operable decorator by calling inner method directly
        with pytest.raises(RuntimeError, match="LDOpenGL 截图失败"):
            ADBDevice._capture_ldopengl(device)

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_capture_ldopengl_raises_when_dll_unavailable(self, mock_system):
        """DLL 不可用时抛出 RuntimeError"""
        device = ADBDevice()
        with patch('platforms.windows.ldopengl.LDOpenGLCapture.is_available', return_value=False), \
             pytest.raises(RuntimeError, match="ldopengl64.dll 不可用"):
            ADBDevice._capture_ldopengl(device)

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_capture_ldopengl_raises_when_no_window(self, mock_system):
        """找不到 LDPlayer 窗口时抛出 RuntimeError"""
        device = ADBDevice()
        with patch('platforms.windows.ldopengl.LDOpenGLCapture.is_available', return_value=True), \
             patch('platforms.windows.ldopengl.LDOpenGLCapture.find_ldplayer_window', return_value=0), \
             pytest.raises(RuntimeError, match="未找到 LDPlayer 窗口"):
            ADBDevice._capture_ldopengl(device)

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_capture_ldopengl_success_with_wm_size(self, mock_system):
        """成功截图并解析 wm size"""
        device = ADBDevice()
        # Mock ADB device with wm size output
        mock_adb = MagicMock()
        mock_shell_result = MagicMock()
        mock_shell_result.output = "Physical size: 1080x1920\n"
        mock_adb.shell.return_value = mock_shell_result
        device._device = mock_adb

        # Mock LDOpenGLCapture
        fake_image = np.zeros((1920, 1080, 3), dtype=np.uint8)
        with patch('platforms.windows.ldopengl.LDOpenGLCapture.is_available', return_value=True), \
             patch('platforms.windows.ldopengl.LDOpenGLCapture.find_ldplayer_window', return_value=12345), \
             patch('platforms.windows.ldopengl.LDOpenGLCapture.capture', return_value=fake_image):
            result = ADBDevice._capture_ldopengl(device)

        assert result is not None
        assert result.shape == (1920, 1080, 3)
        # Verify wm size was called
        mock_adb.shell.assert_called_once_with("wm size")

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_capture_ldopengl_uses_default_size_on_wm_size_failure(self, mock_system):
        """wm size 失败时使用默认 720x1280"""
        device = ADBDevice()
        mock_adb = MagicMock()
        mock_adb.shell.side_effect = Exception("ADB error")
        device._device = mock_adb

        fake_image = np.zeros((1280, 720, 3), dtype=np.uint8)
        captured_args = {}

        def mock_capture(hwnd, width, height):
            captured_args['width'] = width
            captured_args['height'] = height
            return fake_image

        with patch('platforms.windows.ldopengl.LDOpenGLCapture.is_available', return_value=True), \
             patch('platforms.windows.ldopengl.LDOpenGLCapture.find_ldplayer_window', return_value=12345), \
             patch('platforms.windows.ldopengl.LDOpenGLCapture.capture', side_effect=mock_capture):
            result = ADBDevice._capture_ldopengl(device)

        assert result is not None
        assert captured_args['width'] == 720
        assert captured_args['height'] == 1280

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_capture_ldopengl_raises_when_capture_returns_none(self, mock_system):
        """capture 返回 None 时抛出 RuntimeError"""
        device = ADBDevice()
        device._device = None  # Skip wm size
        with patch('platforms.windows.ldopengl.LDOpenGLCapture.is_available', return_value=True), \
             patch('platforms.windows.ldopengl.LDOpenGLCapture.find_ldplayer_window', return_value=12345), \
             patch('platforms.windows.ldopengl.LDOpenGLCapture.capture', return_value=None), \
             pytest.raises(RuntimeError, match="ldopengl_capture 返回空结果"):
            ADBDevice._capture_ldopengl(device)

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_capture_ldopengl_v3_skips_wm_size(self, mock_system):
        """v3 API 跳过 wm size 调用 (尺寸由 DLL 对象读取)"""
        device = ADBDevice()
        mock_adb = MagicMock()
        device._device = mock_adb

        fake_image = np.zeros((900, 1600, 3), dtype=np.uint8)
        with patch('platforms.windows.ldopengl.LDOpenGLCapture.is_available', return_value=True), \
             patch('platforms.windows.ldopengl.LDOpenGLCapture.api_version', new_callable=PropertyMock, return_value=3), \
             patch('platforms.windows.ldopengl.LDOpenGLCapture.find_ldplayer_window', return_value=12345), \
             patch('platforms.windows.ldopengl.LDOpenGLCapture.capture', return_value=fake_image) as mock_capture:
            result = ADBDevice._capture_ldopengl(device)

        assert result is not None
        assert result.shape == (900, 1600, 3)
        # wm size must NOT be called for v3 (dimensions from DLL).
        mock_adb.shell.assert_not_called()
        # capture receives width=0, height=0 (ignored by v3).
        mock_capture.assert_called_once_with(12345, 0, 0)


class TestLDOpenGLFallbackChainOrder:
    """LDOpenGL 在降级链中的位置测试"""

    def test_ldopengl_after_nemu_methods(self):
        """LDOPENGL 应在 NEMU_IPC 和 NEMU 之后"""

        import devices.adb.device as device_module
        source = Path(device_module.__file__).read_text(encoding='utf-8') + \
            Path(device_module.__file__).parent.joinpath('adb_capture.py').read_text(encoding='utf-8')
        # Find fallback_order definition
        fallback_start = source.find("fallback_order = [")
        assert fallback_start > 0
        fallback_section = source[fallback_start:fallback_start + 500]
        # Search for variable names (constants) in source, not their string values
        nemu_ipc_pos = fallback_section.find("NEMU_IPC_METHOD")
        nemu_pos = fallback_section.find("NEMU_METHOD")
        ldopengl_pos = fallback_section.find("LDOPENGL_METHOD")
        assert nemu_ipc_pos > 0
        assert nemu_pos > 0
        assert ldopengl_pos > 0
        # NEMU_IPC should be first, then NEMU, then LDOPENGL
        assert nemu_ipc_pos < nemu_pos < ldopengl_pos


class TestLDOpenGLSingleton:
    """TD-011: LDOpenGLCapture module-level singleton tests.

    The singleton prevents per-frame LoadLibrary/FreeLibrary cycles that
    eventually leave IScreenShotClass vtable pointers dangling, causing
    ACCESS_VIOLATION (0xC0000005) crashes after ~1 hour of per-second
    screenshot loops. See tech-debt-register.md TD-011.
    """

    def setup_method(self, _method):
        """Reset the singleton before each test to avoid cross-test pollution."""
        _ldopengl_mod._LDOPENGL_CAPTURE_INSTANCE = None

    def teardown_method(self, _method):
        """Reset the singleton after each test so other test classes get a
        clean state."""
        _ldopengl_mod._LDOPENGL_CAPTURE_INSTANCE = None

    def test_singleton_returns_same_instance(self):
        """get_ldopengl_capture() must return the same instance on every call."""
        c1 = get_ldopengl_capture()
        c2 = get_ldopengl_capture()
        assert c1 is c2, f"Singleton broken: {id(c1)} != {id(c2)}"
        assert c1 is _ldopengl_mod._LDOPENGL_CAPTURE_INSTANCE

    def test_singleton_is_ldopengl_capture(self):
        """Singleton instance must be an LDOpenGLCapture."""
        c = get_ldopengl_capture()
        assert isinstance(c, LDOpenGLCapture)

    def test_singleton_lock_exists(self):
        """The singleton must use a threading.Lock for thread safety."""
        import threading
        lock = _ldopengl_mod._LDOPENGL_LOCK
        assert lock is not None
        assert isinstance(lock, type(threading.Lock()))

    def test_singleton_ensures_loaded_once(self):
        """_ensure_loaded() must run only once per process (api_version stabilizes).

        The singleton starts with api_version=0. The first is_available() call
        triggers _ensure_loaded() (sets api_version to 1/2/3 or stays 0 if DLL
        unavailable). Subsequent calls MUST keep the same api_version — this
        proves the DLL is not re-loaded.
        """
        c = get_ldopengl_capture()
        c.is_available()
        v1 = c.api_version
        for _ in range(5):
            c.is_available()
        assert c.api_version == v1, (
            f"api_version changed after 5 is_available() calls: {v1} -> {c.api_version}"
        )

    def test_singleton_initialized_flag_set(self):
        """After first is_available(), _initialized must be True."""
        c = get_ldopengl_capture()
        assert c._initialized is False
        c.is_available()
        assert c._initialized is True

    def test_direct_construction_still_works(self):
        """Tests can still construct LDOpenGLCapture() directly (bypass singleton).

        Direct construction is needed for unit tests that verify initialization
        behavior in isolation (e.g. _find_dll, _ensure_loaded with mocked paths).
        """
        c = LDOpenGLCapture()
        assert isinstance(c, LDOpenGLCapture)
        assert c.api_version == 0
        assert c._initialized is False

    def test_singleton_concurrent_thread_safety(self):
        """Multiple threads calling get_ldopengl_capture() concurrently must
        all get the same instance (double-checked locking)."""
        import threading

        results: list[LDOpenGLCapture] = []
        barrier = threading.Barrier(4)

        def worker():
            barrier.wait()
            results.append(get_ldopengl_capture())

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(results) == 4
        assert all(r is results[0] for r in results), (
            "Concurrent calls returned different instances"
        )
