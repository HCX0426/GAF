"""``test_protocol_*.py`` 共用的辅助（TD-437 拆分时抽出）。

拆 ``test_protocol.py`` 之前 ``_decode_response`` 与线格式常量住在压缩器那一段，
却被协商段与 E2E 段直接调用 —— 靠「同一文件内可见」掩盖了跨段依赖。
按场景分文件后它们需要一个共同落点。

放 ``tests/`` 下而不是 ``conftest.py``：这些是普通函数与常量不是 fixture，
显式 import 比隐式注入更容易看出每个文件真正依赖什么。
"""
from __future__ import annotations

import json

from protocol.message_compressor import DEFAULT_COMPRESS_THRESHOLD, MessageCompressor


def _decode_response(response, *, threshold: int = DEFAULT_COMPRESS_THRESHOLD) -> dict:
    """Decode a WS response that could be text (JSON) or bytes (compressed).

    Post-negotiation the server may send either wire format depending on
    frame size vs. threshold. Tests that don't care which path was taken
    can use this helper to get the parsed dict either way.

    Args:
        response: Either ``str`` (JSON text_data) or ``bytes`` (compressed
            wire bytes from MessageCompressor.compress()).
        threshold: Compression threshold — only used to instantiate the
            decompressor (decompression doesn't depend on it, but we pass
            it for consistency with the negotiated config).

    Returns:
        Parsed frame dict.
    """
    if isinstance(response, bytes):
        compressor = MessageCompressor(compress_threshold=threshold, use_msgpack=True)
        return compressor.decompress(response)
    return json.loads(response)


# Wire-format constants — mirror the private module constants so the test
# is independent of the exact values used by the implementation (we only
# care that the layout is stable and self-describing).
_FORMAT_JSON = 0x01
_FORMAT_MSGPACK = 0x02
_FLAG_RAW = 0x00
_FLAG_ZLIB = 0x01
_HEADER_SIZE = 5
