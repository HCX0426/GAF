"""压缩协商与发送：`_handle_hello` 处理 Hello 帧并回 Hello.ack，`send` 覆写
Channels 的发送，在协商成功后把超过阈值的文本帧压缩成二进制帧，同时负责
outbound 帧日志。

不管什么：不实现压缩算法本身（`protocol.message_compressor` 负责），
不决定何时协商（Agent 决定，本模块只应答）。

`super().send(...)` 走 MRO 下一个基类，最终落到 Channels 的
`AsyncWebsocketConsumer.send`；`WorkerConsumer` 必须保持继承自
`AsyncWebsocketConsumer`。

"""

from __future__ import annotations

import json
import logging

from channels.generic.websocket import AsyncWebsocketConsumer

from protocol.consumers_frames import frame_log_enabled
from protocol.message_compressor import (
    COMPRESSION_ALGORITHM_MSGPACK_ZLIB,
    HelloFrameError,
    MessageCompressor,
    MessageCompressorError,
    build_hello_ack_frame,
    parse_hello_capabilities,
)
from protocol.serializers import build_error_frame

logger = logging.getLogger(__name__)


class CompressionMixin(AsyncWebsocketConsumer):
    """压缩协商（spec-42）与发送侧压缩。

    压缩未协商或帧小于阈值时原样发文本，压缩失败回退文本并记 warning，
    保证瞬时压缩错误不会中断连接。
    """

    async def _handle_hello(self, frame):
        """Handle agent Hello frame: negotiate compression + send Hello.ack (spec-42).

        Agent sends this frame right after WS connect to advertise supported
        compression algorithms + threshold. Server picks one (currently only
        "msgpack+zlib" is supported on server side) and responds with Hello.ack.
        If the agent's advertised algorithms don't intersect with server-supported
        ones, server sends enabled=False and the connection falls back to JSON
        text_data end-to-end.

        Per the spec-42 wire contract, Hello/Hello.ack frames themselves are
        always JSON text_data — compression kicks in only for subsequent
        large frames (>= threshold bytes). This keeps the negotiation
        self-describing: an agent that has not yet negotiated can still
        parse the Hello.ack response and decide whether to switch modes.

        Args:
            frame: validated Hello frame; payload carries
                ``{"compression": {"algorithms": [...], "threshold": N}}``
        """
        try:
            algorithms, threshold = parse_hello_capabilities(frame)
        except HelloFrameError as e:
            logger.warning("Hello frame parse failed: %s", e)
            error_frame = build_error_frame(
                f"Hello 帧解析失败: {e}",
                trace_id=str(frame.get("trace_id", "")),
            )
            await self.send(text_data=error_frame)
            return

        # Pick the algorithm. Only "msgpack+zlib" is supported on server side.
        if COMPRESSION_ALGORITHM_MSGPACK_ZLIB in algorithms:
            selected = COMPRESSION_ALGORITHM_MSGPACK_ZLIB
        else:
            # Decline: agent must fall back to JSON text_data for all
            # subsequent frames. We still respond with Hello.ack so the
            # agent knows the server understood the Hello (vs. silently
            # dropping it).
            logger.info(
                "Compression negotiation declined: agent_algos=%s, server_supported=[%s]",
                algorithms,
                COMPRESSION_ALGORITHM_MSGPACK_ZLIB,
            )
            ack_frame = build_hello_ack_frame(
                algorithm=algorithms[0] if algorithms else "",
                threshold=threshold,
                enabled=False,
                trace_id=frame.get("trace_id"),
                seq=frame.get("seq", 1),
            )
            await self.send(text_data=json.dumps(ack_frame))
            return

        # Accept: build Hello.ack and send it BEFORE flipping
        # _compression_negotiated = True. The send() override compresses
        # frames when negotiated + size >= threshold, but Hello.ack must
        # arrive as JSON text_data so the agent can decode it before its
        # own compressor is initialized. Reversing this order (set
        # negotiated → send ack) would compress the ack when threshold is
        # small, breaking negotiation.
        ack_frame = build_hello_ack_frame(
            algorithm=selected,
            threshold=threshold,
            enabled=True,
            trace_id=frame.get("trace_id"),
            seq=frame.get("seq", 1),
        )
        # Hello.ack itself is always JSON text_data (small control frame,
        # and the agent must parse it before switching to compressed mode).
        await self.send(text_data=json.dumps(ack_frame))

        # Now flip negotiation state. From this point on, send() will
        # switch large frames to bytes_data and receive() will accept
        # compressed bytes_data from the agent.
        self._compressor = MessageCompressor(
            compress_threshold=threshold,
            use_msgpack=True,
        )
        self._compression_negotiated = True
        logger.info(
            "Compression negotiated: agent_id=%s, algorithm=%s, threshold=%d",
            self.agent_id,
            selected,
            threshold,
        )

    async def send(self, text_data=None, bytes_data=None):
        """Override send to apply compression when negotiated + frame is large (spec-42).

        Wire contract:
        - Compression NOT negotiated → pass through (JSON text_data, legacy).
        - Compression IS negotiated:
          - Small frames (text_data length < threshold) → still JSON text_data
            (avoid zlib + envelope overhead for control frames like heartbeat).
          - Large frames (text_data length >= threshold) → compressed wire
            bytes_data via MessageCompressor.compress().

        Falls back to text_data on compress failure (logged) so a transient
        compressor error never breaks the WS connection.

        Args:
            text_data: JSON-serialized frame string (from serialize_frame).
            bytes_data: Raw bytes (passed through unchanged; used by tests).
        """
        # spec 2026-08-29-logging-system-consolidation P1-1: 记录 outbound 帧
        if text_data is not None and frame_log_enabled():
            try:
                out_frame = json.loads(text_data)
                await self._log_frame(str(out_frame.get("type", "unknown")), "outbound", out_frame)
            except (json.JSONDecodeError, TypeError) as exc:
                logger.debug("outbound 帧无法解析, 跳过记录: %s", exc)

        if (
            text_data is not None
            and self._compression_negotiated
            and self._compressor is not None
            and len(text_data) >= self._compressor.compress_threshold
        ):
            try:
                frame_dict = json.loads(text_data)
                wire_bytes = self._compressor.compress(frame_dict)
                await super().send(bytes_data=wire_bytes)
                return
            except (json.JSONDecodeError, MessageCompressorError) as e:
                logger.warning(
                    "Compressed send failed, falling back to text_data: %s",
                    e,
                )
                # Fall through to default text_data send.
        await super().send(text_data=text_data, bytes_data=bytes_data)
