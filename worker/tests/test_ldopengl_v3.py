"""LDOpenGL v3 API（LDPlayer 14 vtable-based PID capture）与 ensure_loaded。

从 ``test_ldopengl.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import ctypes
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from platforms.windows.ldopengl import LDOpenGLCapture

pytestmark = pytest.mark.e2e

class TestLDOpenGLV2EnsureLoaded:
    """P1-1 _ensure_loaded() v2/v1 fallback tests.

    Note: MagicMock auto-creates attributes, so we must explicitly delete
    CreateScreenShotInstance to simulate a v2-only DLL (no v3 symbol).
    """

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_ensure_loaded_prefers_v2(self, mock_system):
        """When v3 absent and v2 symbols present, _ensure_loaded picks v2."""
        cap = LDOpenGLCapture()

        mock_dll = MagicMock()
        # v3 symbol absent (MagicMock auto-creates it, so delete explicitly).
        del mock_dll.CreateScreenShotInstance
        # v2 symbols present
        mock_dll.ldopengl_capture_frame = MagicMock()
        mock_dll.ldopengl_get_frame_info = MagicMock()
        mock_dll.ldopengl_copy_frame = MagicMock()
        mock_dll.ldopengl_release_frame = MagicMock()
        # v1 symbol also present (should NOT be used)
        mock_dll.ldopengl_capture = MagicMock()

        with patch.object(cap, '_find_dll', return_value=Path("C:/fake/ldopengl64.dll")), \
             patch('ctypes.CDLL', return_value=mock_dll):
            cap._ensure_loaded()

        assert cap.api_version == 2
        assert cap._capture_frame_fn is not None
        assert cap._capture_fn is None  # v1 not loaded

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_ensure_loaded_falls_back_to_v1(self, mock_system):
        """When v3/v2 symbols are missing, _ensure_loaded falls back to v1."""
        cap = LDOpenGLCapture()

        mock_dll = MagicMock()
        # v3 symbol absent
        del mock_dll.CreateScreenShotInstance
        # v2 symbols absent — accessing them raises AttributeError
        del mock_dll.ldopengl_capture_frame
        del mock_dll.ldopengl_get_frame_info
        del mock_dll.ldopengl_copy_frame
        del mock_dll.ldopengl_release_frame
        # v1 symbol present
        mock_dll.ldopengl_capture = MagicMock()

        with patch.object(cap, '_find_dll', return_value=Path("C:/fake/ldopengl64.dll")), \
             patch('ctypes.CDLL', return_value=mock_dll):
            cap._ensure_loaded()

        assert cap.api_version == 1
        assert cap._capture_fn is not None
        assert cap._capture_frame_fn is None  # v2 not loaded


class TestLDOpenGLV3EnsureLoaded:
    """v3 _ensure_loaded() detection tests — LDPlayer 14 CreateScreenShotInstance."""

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_ensure_loaded_prefers_v3(self, mock_system):
        """When CreateScreenShotInstance is present, _ensure_loaded picks v3."""
        cap = LDOpenGLCapture()

        mock_dll = MagicMock()
        # v3 symbol present
        mock_dll.CreateScreenShotInstance = MagicMock()
        # v2/v1 symbols also present (should NOT be used)
        mock_dll.ldopengl_capture_frame = MagicMock()
        mock_dll.ldopengl_capture = MagicMock()

        with patch.object(cap, '_find_dll', return_value=Path("C:/fake/ldopengl64.dll")), \
             patch('ctypes.CDLL', return_value=mock_dll):
            cap._ensure_loaded()

        assert cap.api_version == 3
        assert cap._create_instance_fn is not None
        assert cap._capture_frame_fn is None  # v2 not loaded
        assert cap._capture_fn is None  # v1 not loaded

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_ensure_loaded_falls_back_to_v2_when_v3_absent(self, mock_system):
        """When CreateScreenShotInstance is absent, fall back to v2."""
        cap = LDOpenGLCapture()

        mock_dll = MagicMock()
        # v3 symbol absent
        del mock_dll.CreateScreenShotInstance
        # v2 symbols present
        mock_dll.ldopengl_capture_frame = MagicMock()
        mock_dll.ldopengl_get_frame_info = MagicMock()
        mock_dll.ldopengl_copy_frame = MagicMock()
        mock_dll.ldopengl_release_frame = MagicMock()

        with patch.object(cap, '_find_dll', return_value=Path("C:/fake/ldopengl64.dll")), \
             patch('ctypes.CDLL', return_value=mock_dll):
            cap._ensure_loaded()

        assert cap.api_version == 2
        assert cap._create_instance_fn is None
        assert cap._capture_frame_fn is not None


class TestLDOpenGLV3API:
    """v3 API tests — CreateScreenShotInstance + vtable cap/release.

    The v3 API (LDPlayer 14) uses a COM-style vtable: the DLL returns an
    IScreenShotClass object whose first 8 bytes store a pointer to the
    vtable. vtable[1] is cap() — returns a BGR frame buffer (3 bytes/pixel);
    vtable[2] is release() — frees the object and frame buffer.

    Dimensions come from `ldconsole list2` (mocked), not the object layout.
    The image is vertically flipped (OpenGL origin at bottom-left).

    These tests construct real ctypes objects (vtable + instance + frame
    buffer) so the production code path exercises actual memory reads,
    ctypes.cast, and ctypes.memmove.
    """

    def _build_v3_object(self, width, height, frame_ptr, capture_cb, destroy_cb):
        """Build a real IScreenShotClass-like object in ctypes memory.

        Returns (obj_ptr, obj_buf, cap_calls, release_calls).
        Caller MUST keep obj_buf alive (it owns the vtable, callback
        trampolines, and the object memory itself).

        Note: width/height are accepted for API symmetry but are NOT written
        to the object — the production v3 path reads dimensions from
        `ldconsole list2`, not object offsets.
        """
        cap_fn = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)
        release_fn = ctypes.WINFUNCTYPE(None, ctypes.c_void_p)

        cap_calls = []
        release_calls = []

        def cap_callback(this):
            cap_calls.append(this)
            return frame_ptr

        def release_callback(this):
            release_calls.append(this)

        # Keep callback objects alive (else trampoline is freed).
        cap_cb_ref = cap_fn(cap_callback)
        release_cb_ref = release_fn(release_callback)

        # Allocate vtable (3 entries: [0]=destructor, [1]=cap, [2]=release).
        vtable = (ctypes.c_void_p * 3)(
            0,
            ctypes.cast(cap_cb_ref, ctypes.c_void_p).value,
            ctypes.cast(release_cb_ref, ctypes.c_void_p).value,
        )
        vtable_addr = ctypes.cast(vtable, ctypes.c_void_p).value

        # Allocate the "object" — only needs to hold the vtable pointer at
        # offset 0. Use 0x40 for headroom (no width/height offsets needed).
        obj_buf = (ctypes.c_ubyte * 0x40)()
        obj_ptr = ctypes.cast(obj_buf, ctypes.c_void_p).value

        # Write vtable pointer at offset 0.
        ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.c_void_p))[0] = vtable_addr

        # Stash callback refs on obj_buf so they stay alive as long as obj_buf.
        obj_buf._keep = (cap_cb_ref, release_cb_ref, vtable)

        return obj_ptr, obj_buf, cap_calls, release_calls

    def test_api_version_three_for_v3_load(self):
        """api_version is 3 after loading v3 symbols."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 3
        assert cap.api_version == 3

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_is_available_true_for_v3(self, mock_system):
        """is_available() returns True when v3 API is loaded."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 3
        assert cap.is_available() is True

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v3_capture_success(self, mock_system):
        """v3 capture() returns BGR numpy array via vtable cap/release."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 3

        width, height = 2, 1
        # IScreenShotClass returns BGR (3 bytes/pixel), not BGRA.
        bgr_data = bytes([
            11, 22, 33,  # pixel 0: B=11, G=22, R=33
            44, 55, 66,  # pixel 1
        ])

        # Allocate the frame buffer — must stay alive until memmove completes.
        frame_buf = (ctypes.c_ubyte * len(bgr_data))(*bgr_data)
        frame_ptr = ctypes.cast(frame_buf, ctypes.c_void_p).value

        obj_ptr, _obj_buf, cap_calls, release_calls = self._build_v3_object(
            width, height, frame_ptr, None, None,
        )

        def create_instance(unused, pid):
            return obj_ptr

        cap._create_instance_fn = create_instance

        with patch.object(LDOpenGLCapture, '_get_pid_from_hwnd', return_value=1234), \
             patch.object(LDOpenGLCapture, '_get_resolution_from_ldconsole', return_value=(width, height)):
            result = cap.capture(hwnd=99999, width=0, height=0)

        assert result is not None
        assert result.shape == (height, width, 3)
        # BGR: pixel 0 should be [11, 22, 33] (height=1, so flip is a no-op)
        assert result[0, 0, 0] == 11  # B
        assert result[0, 0, 1] == 22  # G
        assert result[0, 0, 2] == 33  # R
        # cap must be called once with the object pointer
        assert len(cap_calls) == 1
        assert cap_calls[0] == obj_ptr
        # release must be called once with the object pointer
        assert len(release_calls) == 1
        assert release_calls[0] == obj_ptr

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v3_pid_zero_returns_none(self, mock_system):
        """v3 returns None when GetWindowThreadProcessId returns 0."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 3
        cap._create_instance_fn = MagicMock(return_value=0)

        with patch.object(LDOpenGLCapture, '_get_pid_from_hwnd', return_value=0):
            result = cap.capture(hwnd=99999, width=0, height=0)

        assert result is None
        # CreateScreenShotInstance must NOT be called when PID is 0.
        cap._create_instance_fn.assert_not_called()

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v3_null_instance_returns_none(self, mock_system):
        """v3 returns None when CreateScreenShotInstance returns NULL."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 3

        def create_instance(unused, pid):
            return 0  # NULL

        cap._create_instance_fn = create_instance

        with patch.object(LDOpenGLCapture, '_get_pid_from_hwnd', return_value=1234), \
             patch.object(LDOpenGLCapture, '_get_resolution_from_ldconsole', return_value=(2, 1)):
            result = cap.capture(hwnd=99999, width=0, height=0)

        assert result is None

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v3_invalid_dimensions_returns_none(self, mock_system):
        """v3 returns None when dimensions cannot be resolved (no object allocated).

        Behavioral change from IReadPixelsClass → IScreenShotClass: dimensions
        are now resolved from `ldconsole list2` (with window client size
        fallback) BEFORE the object is created. So invalid dimensions → no
        CreateScreenShotInstance call → no release needed.
        """
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 3
        cap._create_instance_fn = MagicMock()

        with patch.object(LDOpenGLCapture, '_get_pid_from_hwnd', return_value=1234), \
             patch.object(LDOpenGLCapture, '_get_resolution_from_ldconsole', return_value=(0, 0)), \
             patch.object(LDOpenGLCapture, '_get_window_client_size', return_value=(0, 0)):
            result = cap.capture(hwnd=99999, width=0, height=0)

        assert result is None
        # create_instance must NOT be called (dimensions checked before creation).
        cap._create_instance_fn.assert_not_called()

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v3_null_frame_returns_none(self, mock_system):
        """v3 returns None when cap() returns NULL (release still called)."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 3

        width, height = 2, 1
        # frame_ptr = 0 means cap returns NULL.
        obj_ptr, _obj_buf, cap_calls, release_calls = self._build_v3_object(
            width, height, 0, None, None,
        )

        def create_instance(unused, pid):
            return obj_ptr

        cap._create_instance_fn = create_instance

        with patch.object(LDOpenGLCapture, '_get_pid_from_hwnd', return_value=1234), \
             patch.object(LDOpenGLCapture, '_get_resolution_from_ldconsole', return_value=(width, height)):
            result = cap.capture(hwnd=99999, width=0, height=0)

        assert result is None
        # cap must be called once.
        assert len(cap_calls) == 1
        # release MUST be called (object was allocated).
        assert len(release_calls) == 1
        assert release_calls[0] == obj_ptr

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v3_release_called_even_on_success(self, mock_system):
        """v3 release() is called even after a successful cap (finally block)."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 3

        width, height = 1, 1
        # IScreenShotClass returns BGR (3 bytes/pixel).
        bgr_data = bytes([10, 20, 30])
        frame_buf = (ctypes.c_ubyte * len(bgr_data))(*bgr_data)
        frame_ptr = ctypes.cast(frame_buf, ctypes.c_void_p).value

        obj_ptr, _obj_buf, cap_calls, release_calls = self._build_v3_object(
            width, height, frame_ptr, None, None,
        )

        def create_instance(unused, pid):
            return obj_ptr

        cap._create_instance_fn = create_instance

        with patch.object(LDOpenGLCapture, '_get_pid_from_hwnd', return_value=1234), \
             patch.object(LDOpenGLCapture, '_get_resolution_from_ldconsole', return_value=(width, height)):
            result = cap.capture(hwnd=99999, width=0, height=0)

        assert result is not None
        assert len(cap_calls) == 1
        assert len(release_calls) == 1
