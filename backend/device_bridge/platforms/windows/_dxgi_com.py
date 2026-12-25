# Pure-ctypes COM constants, GUIDs, vtable helpers and structures for DXGI.

from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import uuid as _uuid

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

HRESULT = ctypes.c_long
S_OK = 0
S_FALSE = 1
E_ACCESSDENIED = ctypes.c_long(0x80070005).value
DXGI_ERROR_WAIT_TIMEOUT = ctypes.c_long(0x887A0027).value
DXGI_ERROR_ACCESS_LOST = ctypes.c_long(0x887A0026).value
DXGI_ERROR_ALREADY_EXIST = ctypes.c_long(0x887A0015).value
DXGI_ERROR_INVALID_CALL = ctypes.c_long(0x887A0001).value

COINIT_MULTITHREADED = 0
COINIT_APARTMENTTHREADED = 0x2

D3D11_SDK_VERSION = 7
D3D_DRIVER_TYPE_HARDWARE = 1
D3D11_USAGE_DEFAULT = 0
D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_BIND_RENDER_TARGET = 0x20
D3D11_MAP_READ = 1
D3D11_RESOURCE_MISC_GDI_COMPATIBLE = 0x20

DXGI_FORMAT_B8G8R8A8_UNORM = 87
DXGI_MODE_SCALING_UNSPECIFIED = 0
DXGI_MODE_SCANLINE_ORDER_UNSPECIFIED = 0
DXGI_MODE_ROTATION_IDENTITY = 1

DXGI_MAP_READ = 1

DEFAULT_FRAME_TIMEOUT_MS = 1000

# When the desktop has not changed since DuplicateOutput was created, the first
# AcquireNextFrame returns S_OK with AccumulatedFrames=0 and an empty/black
# source texture. Retry until AccumulatedFrames > 0 (real desktop content).
EMPTY_FRAME_MAX_RETRIES = 5

# After recreating the IDXGIOutputDuplication (workaround for ReleaseFrame
# crash — see _recreate_duplication), wait briefly for the desktop to
# accumulate changes before calling AcquireNextFrame. Without this delay,
# the first AcquireNextFrame returns AccumulatedFrames=0 (empty/black frame).
RECREATE_SETTLE_TIME_SEC = 0.05

# ---------------------------------------------------------------------------
# GUID definitions for COM interfaces
# ---------------------------------------------------------------------------

IID_IUnknown = _uuid.UUID("{00000000-0000-0000-C000-000000000046}")
IID_ID3D11Device = _uuid.UUID("{DB6F6DDB-AC77-4E88-8253-819DF9BBF140}")
IID_ID3D11DeviceContext = _uuid.UUID("{C0BFA96C-E089-44FB-8EAF-26F8796190DA}")
IID_ID3D11Texture2D = _uuid.UUID("{6F15AAF2-D208-4E89-9AB4-489535D34F9C}")
IID_IDXGIObject = _uuid.UUID("{AEC22FB8-76F3-4639-9BE0-4B7661B4656C}")
IID_IDXGIDevice = _uuid.UUID("{54EC77FA-1377-44E6-8C32-88FD5F44C84C}")
IID_IDXGIAdapter = _uuid.UUID("{2411E733-1AC1-4F93-BB38-61C280C49694}")
IID_IDXGIOutput = _uuid.UUID("{AE02EFB9-BC4C-447B-A64A-C06CF5F066D0}")
# IID_IDXGIOutput1 — required for DuplicateOutput (which lives on IDXGIOutput1,
# not on the base IDXGIOutput interface). Must QI from IDXGIOutput before call.
IID_IDXGIOutput1 = _uuid.UUID("{00CDADB8-9C1C-4E85-A2F2-64E930D4F4D8}")
IID_IDXGIOutputDuplication = _uuid.UUID("{191CFAC3-A341-470D-B26E-A864F428319C}")
IID_IDXGIResource = _uuid.UUID("{035F3AB4-482E-4E50-B41F-8A7F8BD8960B}")
IID_IDXGISurface = _uuid.UUID("{CAF8B8B1-513F-4357-8B26-509AE28C88DC}")


def _uuid_to_guid(u: _uuid.UUID) -> bytes:
    """Convert a UUID object to the raw 16-byte GUID representation used by COM"""
    return bytes(u.bytes_le)


# ---------------------------------------------------------------------------
# Helper functions for COM vtable method calls
# ---------------------------------------------------------------------------


def _com_call(vtable_idx: int, restype, *argtypes):
    """Create a COM vtable method callable with the given signature.

    The returned callable expects the COM interface pointer as its first
    argument, resolves the vtable entry at ``vtable_idx``, and invokes the
    method with the interface pointer plus any additional arguments.

    Args:
        vtable_idx: Zero-based index into the interface vtable
        restype: Return type of the method
        *argtypes: Parameter types for the method (excluding the this pointer)

    Returns:
        A callable that takes (interface_ptr, *args) and returns the HRESULT.
    """
    prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)

    def caller(interface_ptr: ctypes.c_void_p | int, *args):
        # Resolve the vtable function pointer from the interface pointer.
        ptr_value = interface_ptr.value if isinstance(interface_ptr, ctypes.c_void_p) else interface_ptr
        vtable_pptr = ctypes.cast(ptr_value, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))
        vtable_ptr = vtable_pptr.contents
        fn_ptr = vtable_ptr[vtable_idx]
        fn = prototype(fn_ptr)
        # Pass the raw integer value, NOT the c_void_p object. A c_void_p that
        # was filled via ctypes.byref() (e.g. self._output_dup after
        # DuplicateOutput) can cause access violations when passed directly to
        # a WINFUNCTYPE callable — observed with IDXGIOutputDuplication::
        # ReleaseFrame crashing with "access violation reading 0xFFFFFFFF..."
        # Passing the int value avoids this entirely.
        return fn(ptr_value, *args)

    return caller


def _com_release(ptr: ctypes.c_void_p | int) -> None:
    """Release a COM interface pointer (calls IUnknown::Release)

    Args:
        ptr: COM interface pointer to release
    """
    if not ptr:
        return
    try:
        release_fn = _com_call(2, ctypes.c_uint)
        release_fn(ptr)
    except Exception:
        logger.debug("COM Release failed", exc_info=True)


def _create_guid_struct():
    """Create a GUID structure for COM interface identification"""

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    return _GUID


_GUID = _create_guid_struct()


def _fill_guid(guid_bytes: bytes) -> _GUID:
    """Fill a GUID structure from raw bytes"""
    g = _GUID()
    ctypes.memmove(ctypes.byref(g), guid_bytes, ctypes.sizeof(_GUID))
    return g


# ---------------------------------------------------------------------------
# Structure definitions for D3D11 and DXGI APIs
# ---------------------------------------------------------------------------


class D3D11_TEXTURE2D_DESC(ctypes.Structure):  # noqa: N801
    """Describes a 2D texture resource for D3D11 device creation"""

    _fields_ = [
        ("Width", ctypes.c_uint),
        ("Height", ctypes.c_uint),
        ("MipLevels", ctypes.c_uint),
        ("ArraySize", ctypes.c_uint),
        ("Format", ctypes.c_int),
        ("SampleDesc_Count", ctypes.c_uint),
        ("SampleDesc_Quality", ctypes.c_uint),
        ("Usage", ctypes.c_uint),
        ("BindFlags", ctypes.c_uint),
        ("CPUAccessFlags", ctypes.c_uint),
        ("MiscFlags", ctypes.c_uint),
    ]


class D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):  # noqa: N801
    """Represents mapped subresource data from ID3D11DeviceContext::Map"""

    _fields_ = [
        ("pData", ctypes.c_void_p),
        ("RowPitch", ctypes.c_uint),
        ("DepthPitch", ctypes.c_uint),
    ]


class DXGI_MAPPED_RECT(ctypes.Structure):  # noqa: N801
    """Represents mapped surface data from IDXGISurface::Map"""

    _fields_ = [
        ("Pitch", ctypes.c_uint),
        ("pBits", ctypes.c_void_p),
    ]


class DXGI_MODE_DESC(ctypes.Structure):  # noqa: N801
    """Describes display mode properties for a DXGI output"""

    _fields_ = [
        ("Width", ctypes.c_uint),
        ("Height", ctypes.c_uint),
        ("RefreshRate_Numerator", ctypes.c_uint),
        ("RefreshRate_Denominator", ctypes.c_uint),
        ("Format", ctypes.c_int),
        ("Scaling", ctypes.c_int),
        ("ScanlineOrdering", ctypes.c_int),
    ]


class DXGI_OUTPUT_DESC(ctypes.Structure):  # noqa: N801
    """Describes an output (monitor) attached to an adapter

    Attributes:
        DeviceName: The name of the output device (e.g., \\\\.\\DISPLAY1)
        DesktopCoordinates: The coordinates of the output on the desktop
        AttachedToDesktop: Whether the output is part of the desktop
        Rotation: How the output image is physically rotated
        Monitor: Handle to the HMONITOR associated with this output
    """

    _fields_ = [
        # WCHAR DeviceName[32] — 64 bytes (WCHAR is 2 bytes on Windows).
        # Using c_char*32 here previously caused a 32-byte layout shift that
        # corrupted all subsequent fields (DesktopCoordinates etc.), yielding
        # 0x0 dimensions.
        ("DeviceName", ctypes.c_wchar * 32),
        ("DesktopCoordinates", ctypes.wintypes.RECT),
        ("AttachedToDesktop", ctypes.c_bool),
        ("Rotation", ctypes.c_int),
        ("Monitor", ctypes.wintypes.HANDLE),
    ]


class DXGI_OUTDUPL_FRAME_INFO(ctypes.Structure):  # noqa: N801
    """Contains frame information from IDXGIOutputDuplication::AcquireNextFrame

    Attributes:
        LastPresentTime: Time of the last present operation
        LastMouseUpdateTime: Time of the last mouse position update
        AccumulatedFrames: Number of frames accumulated since last AcquireNextFrame
        RectsCoalesced: Whether dirty/move rects were coalesced
        ProtectedContentMask: Mask indicating protected content regions
        PointerPosition: Current pointer position and visibility
        TotalMetadataBufferSize: Size of metadata buffer needed
        PointerShapeBufferSize: Size of pointer shape buffer needed

    Note: Windows BOOL is 4 bytes (int-sized), not 1 byte. Using c_bool for
    BOOL fields caused a 3-byte-per-field layout shift that corrupted all
    fields after the first BOOL (RectsCoalesced).
    """

    _fields_ = [
        ("LastPresentTime_LowPart", ctypes.c_ulong),
        ("LastPresentTime_HighPart", ctypes.c_long),
        ("LastMouseUpdateTime_LowPart", ctypes.c_ulong),
        ("LastMouseUpdateTime_HighPart", ctypes.c_long),
        ("AccumulatedFrames", ctypes.c_uint),
        # BOOL is 4 bytes on Windows (c_int), NOT 1 byte (c_bool).
        ("RectsCoalesced", ctypes.c_int),
        ("ProtectedContentMask_Present", ctypes.c_int),
        ("PointerPosition_Position_x", ctypes.c_int),
        ("PointerPosition_Position_y", ctypes.c_int),
        ("PointerPosition_Visible", ctypes.c_int),
        ("TotalMetadataBufferSize", ctypes.c_uint),
        ("PointerShapeBufferSize", ctypes.c_uint),
    ]


class _DXGI_OUTDUPL_POINTER_POSITION(ctypes.Structure):  # noqa: N801
    """Nested structure for pointer position within frame info"""

    _fields_ = [
        ("Position_x", ctypes.c_int),
        ("Position_y", ctypes.c_int),
        ("Visible", ctypes.c_bool),
    ]


class _DXGI_OUTDUPL_POINTER_SHAPE_INFO(ctypes.Structure):  # noqa: N801
    """Nested structure for pointer shape info within frame info"""

    _fields_ = [
        ("Type", ctypes.c_uint),
        ("Width", ctypes.c_uint),
        ("Height", ctypes.c_uint),
        ("Pitch", ctypes.c_uint),
        ("HotSpot_x", ctypes.c_int),
        ("HotSpot_y", ctypes.c_int),
    ]


# ---------------------------------------------------------------------------
# DXGICapture main class
# ---------------------------------------------------------------------------
