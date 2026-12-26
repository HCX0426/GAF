"""LDOpenGL v2 API 测试。

从 ``test_ldopengl.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
from unittest.mock import MagicMock, patch

import pytest
from platforms.windows.ldopengl import LDOpenGLCapture

pytestmark = pytest.mark.e2e

class TestLDOpenGLV2API:
    """P1-1 v2 API tests — ldopengl_capture_frame + get_frame_info +
    copy_frame + release_frame (4-step process).

    The v2 API is preferred over v1 because the DLL manages the frame
    buffer internally and queries emulator dimensions on its own.
    """

    def test_api_version_property_default_zero(self):
        """api_version defaults to 0 (not loaded) before _ensure_loaded."""
        cap = LDOpenGLCapture()
        assert cap.api_version == 0

    def test_api_version_one_for_v1_load(self):
        """api_version is 1 after loading v1 symbols only."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 1
        assert cap.api_version == 1

    def test_api_version_two_for_v2_load(self):
        """api_version is 2 after loading v2 symbols."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 2
        assert cap.api_version == 2

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_is_available_true_for_v2(self, mock_system):
        """is_available() returns True when v2 API is loaded."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 2
        # _ensure_loaded is a no-op once _initialized is True
        assert cap.is_available() is True

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_is_available_true_for_v1(self, mock_system):
        """is_available() returns True when v1 API is loaded."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 1
        assert cap.is_available() is True

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v2_capture_success(self, mock_system):
        """v2 capture() returns BGR numpy array via 4-step process."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 2

        width, height = 2, 1
        bgra_data = bytes([
            11, 22, 33, 255,  # pixel 0: B=11, G=22, R=33
            44, 55, 66, 255,  # pixel 1
        ])
        frame_handle_value = 0xDEADBEEF  # arbitrary non-zero handle

        # Track that release_frame is always called
        release_calls = []

        def fake_capture_frame(hwnd, handle_ptr):
            handle_ptr._obj.value = frame_handle_value
            return 0

        def fake_get_frame_info(handle, w_ptr, h_ptr, inner_ret_ptr):
            w_ptr._obj.value = width
            h_ptr._obj.value = height
            inner_ret_ptr._obj.value = 0
            return 0

        def fake_copy_frame(handle, buffer, length):
            for i, b in enumerate(bgra_data):
                buffer[i] = b
            return 0

        def fake_release_frame(handle):
            release_calls.append(handle.value)
            return 0

        cap._capture_frame_fn = fake_capture_frame
        cap._get_frame_info_fn = fake_get_frame_info
        cap._copy_frame_fn = fake_copy_frame
        cap._release_frame_fn = fake_release_frame

        result = cap.capture(hwnd=12345, width=720, height=1280)
        # v2 ignores width/height args — they're queried via get_frame_info

        assert result is not None
        assert result.shape == (height, width, 3)
        # BGR (drop alpha): pixel 0 should be [11, 22, 33]
        assert result[0, 0, 0] == 11  # B
        assert result[0, 0, 1] == 22  # G
        assert result[0, 0, 2] == 33  # R
        # Release must be called exactly once with the original handle.
        assert len(release_calls) == 1
        assert release_calls[0] == frame_handle_value

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v2_capture_frame_failure_returns_none(self, mock_system):
        """v2 capture() returns None when capture_frame returns non-zero."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 2

        release_calls = []

        def fake_capture_frame(hwnd, handle_ptr):
            handle_ptr._obj.value = 0  # 0 = no frame allocated
            return 1  # non-zero error

        def fake_release_frame(handle):
            release_calls.append(handle.value)
            return 0

        cap._capture_frame_fn = fake_capture_frame
        cap._get_frame_info_fn = MagicMock()
        cap._copy_frame_fn = MagicMock()
        cap._release_frame_fn = fake_release_frame

        result = cap.capture(hwnd=12345, width=720, height=1280)
        assert result is None
        # No frame was allocated, so no release needed.
        assert release_calls == []

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v2_capture_frame_zero_handle_returns_none(self, mock_system):
        """v2 capture() returns None when frame handle is 0 (allocation failed)."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 2

        release_calls = []

        def fake_capture_frame(hwnd, handle_ptr):
            handle_ptr._obj.value = 0  # 0 = allocation failed
            return 0  # success code, but no frame

        def fake_release_frame(handle):
            release_calls.append(handle.value)
            return 0

        cap._capture_frame_fn = fake_capture_frame
        cap._get_frame_info_fn = MagicMock()
        cap._copy_frame_fn = MagicMock()
        cap._release_frame_fn = fake_release_frame

        result = cap.capture(hwnd=12345, width=720, height=1280)
        assert result is None
        assert release_calls == []

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v2_get_frame_info_failure_returns_none(self, mock_system):
        """v2 capture() returns None when get_frame_info returns non-zero."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 2

        release_calls = []

        def fake_capture_frame(hwnd, handle_ptr):
            handle_ptr._obj.value = 0xABCDEF
            return 0

        def fake_get_frame_info(handle, w_ptr, h_ptr, inner_ret_ptr):
            return 1  # non-zero error

        def fake_release_frame(handle):
            release_calls.append(handle.value)
            return 0

        cap._capture_frame_fn = fake_capture_frame
        cap._get_frame_info_fn = fake_get_frame_info
        cap._copy_frame_fn = MagicMock()
        cap._release_frame_fn = fake_release_frame

        result = cap.capture(hwnd=12345, width=720, height=1280)
        assert result is None
        # Release MUST still be called (handle was allocated).
        assert len(release_calls) == 1

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v2_invalid_dimensions_returns_none(self, mock_system):
        """v2 capture() returns None when dimensions are 0x0 or negative."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 2

        release_calls = []

        def fake_capture_frame(hwnd, handle_ptr):
            handle_ptr._obj.value = 0x100
            return 0

        def fake_get_frame_info(handle, w_ptr, h_ptr, inner_ret_ptr):
            w_ptr._obj.value = 0
            h_ptr._obj.value = 0
            inner_ret_ptr._obj.value = 0
            return 0

        def fake_release_frame(handle):
            release_calls.append(handle.value)
            return 0

        cap._capture_frame_fn = fake_capture_frame
        cap._get_frame_info_fn = fake_get_frame_info
        cap._copy_frame_fn = MagicMock()
        cap._release_frame_fn = fake_release_frame

        result = cap.capture(hwnd=12345, width=720, height=1280)
        assert result is None
        # Release MUST still be called.
        assert len(release_calls) == 1

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v2_copy_frame_failure_returns_none(self, mock_system):
        """v2 capture() returns None when copy_frame returns non-zero."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 2

        release_calls = []

        def fake_capture_frame(hwnd, handle_ptr):
            handle_ptr._obj.value = 0x200
            return 0

        def fake_get_frame_info(handle, w_ptr, h_ptr, inner_ret_ptr):
            w_ptr._obj.value = 4
            h_ptr._obj.value = 2
            inner_ret_ptr._obj.value = 0
            return 0

        def fake_copy_frame(handle, buffer, length):
            return 1  # non-zero error

        def fake_release_frame(handle):
            release_calls.append(handle.value)
            return 0

        cap._capture_frame_fn = fake_capture_frame
        cap._get_frame_info_fn = fake_get_frame_info
        cap._copy_frame_fn = fake_copy_frame
        cap._release_frame_fn = fake_release_frame

        result = cap.capture(hwnd=12345, width=720, height=1280)
        assert result is None
        # Release MUST still be called.
        assert len(release_calls) == 1

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v2_release_always_called_on_success(self, mock_system):
        """v2 release_frame is called even after successful copy (finally block)."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 2

        release_calls = []

        def fake_capture_frame(hwnd, handle_ptr):
            handle_ptr._obj.value = 0x300
            return 0

        def fake_get_frame_info(handle, w_ptr, h_ptr, inner_ret_ptr):
            w_ptr._obj.value = 1
            h_ptr._obj.value = 1
            inner_ret_ptr._obj.value = 0
            return 0

        def fake_copy_frame(handle, buffer, length):
            buffer[0] = 10  # B
            buffer[1] = 20  # G
            buffer[2] = 30  # R
            buffer[3] = 255  # A
            return 0

        def fake_release_frame(handle):
            release_calls.append(handle.value)
            return 0

        cap._capture_frame_fn = fake_capture_frame
        cap._get_frame_info_fn = fake_get_frame_info
        cap._copy_frame_fn = fake_copy_frame
        cap._release_frame_fn = fake_release_frame

        result = cap.capture(hwnd=12345, width=720, height=1280)
        assert result is not None
        assert len(release_calls) == 1

    @patch('platforms.windows.ldopengl.platform.system', return_value='Windows')
    def test_v2_release_called_even_if_release_raises(self, mock_system):
        """v2: if release_frame itself raises, the exception is swallowed
        (logged as warning) so it doesn't mask the captured frame."""
        cap = LDOpenGLCapture()
        cap._initialized = True
        cap._api_version = 2

        def fake_capture_frame(hwnd, handle_ptr):
            handle_ptr._obj.value = 0x400
            return 0

        def fake_get_frame_info(handle, w_ptr, h_ptr, inner_ret_ptr):
            w_ptr._obj.value = 1
            h_ptr._obj.value = 1
            inner_ret_ptr._obj.value = 0
            return 0

        def fake_copy_frame(handle, buffer, length):
            buffer[0] = 99
            buffer[1] = 88
            buffer[2] = 77
            buffer[3] = 255
            return 0

        def fake_release_frame(handle):
            raise OSError("release failed")

        cap._capture_frame_fn = fake_capture_frame
        cap._get_frame_info_fn = fake_get_frame_info
        cap._copy_frame_fn = fake_copy_frame
        cap._release_frame_fn = fake_release_frame

        # Should not raise — release failure is logged but swallowed.
        result = cap.capture(hwnd=12345, width=720, height=1280)
        assert result is not None
        assert result.shape == (1, 1, 3)
