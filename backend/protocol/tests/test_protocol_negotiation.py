"""压缩协商协议（协商 / 发送侧 / 接收侧）。

从 ``test_protocol.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json
from unittest.mock import MagicMock

import pytest
from channels.testing import WebsocketCommunicator
from django.test import TestCase, override_settings

from protocol.constants import MessageType
from protocol.consumers import WorkerConsumer
from protocol.message_compressor import (
    COMPRESSION_ALGORITHM_MSGPACK_ZLIB,
    DEFAULT_COMPRESS_THRESHOLD,
    MessageCompressor,
    build_hello_frame,
)
from protocol.serializers import serialize_frame
from protocol.tests import TEST_WS_PATH
from protocol.tests.protocol_test_helpers import _decode_response

pytestmark = pytest.mark.unit

class TestCompressionNegotiation(TestCase):
    """End-to-end Hello/Hello.ack negotiation via WebsocketCommunicator."""

    async def _connect(self, *, agent_id: str = "test-agent-compression"):
        """Connect a WS communicator with a stubbed agent scope.

        Drains the initial connect ack frame so subsequent receive_from()
        calls return the frame we actually want to assert on.
        """
        communicator = WebsocketCommunicator(
            WorkerConsumer.as_asgi(), TEST_WS_PATH,
        )
        communicator.scope["agent"] = MagicMock(agent_id=agent_id)
        await communicator.connect()
        await communicator.receive_from()  # drain connect ack
        return communicator

    async def _send_hello(
        self,
        communicator,
        *,
        algorithms: list[str],
        threshold: int = DEFAULT_COMPRESS_THRESHOLD,
    ) -> dict:
        """Send a Hello frame and return the parsed Hello.ack response."""
        hello_frame = build_hello_frame(algorithms, threshold=threshold)
        await communicator.send_to(text_data=json.dumps(hello_frame))
        ack_raw = await communicator.receive_from()
        # Hello.ack is always JSON text_data per the spec-42 wire contract
        # (negotiation frames are never compressed).
        return json.loads(ack_raw)

    # ── Accept path ──────────────────────────────────────────────────

    async def test_hello_with_supported_algorithm_negotiates(self):
        """Agent advertises msgpack+zlib → server accepts (enabled=True)."""
        communicator = await self._connect()
        try:
            ack = await self._send_hello(
                communicator,
                algorithms=[COMPRESSION_ALGORITHM_MSGPACK_ZLIB],
                threshold=1024,
            )
            self.assertEqual(ack["type"], MessageType.HELLO_ACK)
            compression = ack["payload"]["compression"]
            self.assertEqual(compression["algorithm"], COMPRESSION_ALGORITHM_MSGPACK_ZLIB)
            self.assertEqual(compression["threshold"], 1024)
            self.assertIs(compression["enabled"], True)
        finally:
            await communicator.disconnect()

    async def test_hello_picks_msgpack_zlib_when_advertised_alongside_others(self):
        """Server prefers msgpack+zlib even when agent lists multiple algos."""
        communicator = await self._connect()
        try:
            ack = await self._send_hello(
                communicator,
                algorithms=["zstd", COMPRESSION_ALGORITHM_MSGPACK_ZLIB, "gzip"],
            )
            self.assertEqual(ack["payload"]["compression"]["algorithm"],
                             COMPRESSION_ALGORITHM_MSGPACK_ZLIB)
            self.assertTrue(ack["payload"]["compression"]["enabled"])
        finally:
            await communicator.disconnect()

    # ── Decline path ─────────────────────────────────────────────────

    async def test_hello_with_unsupported_algorithm_declines(self):
        """Agent advertises only unknown algos → server declines (enabled=False)."""
        communicator = await self._connect()
        try:
            ack = await self._send_hello(
                communicator,
                algorithms=["zstd", "gzip"],  # neither is server-supported
            )
            self.assertEqual(ack["type"], MessageType.HELLO_ACK)
            compression = ack["payload"]["compression"]
            self.assertIs(compression["enabled"], False)
            # algorithm field should echo one of the agent's algorithms
            self.assertIn(compression["algorithm"], ["zstd", "gzip"])
        finally:
            await communicator.disconnect()

    # ── Malformed Hello ──────────────────────────────────────────────

    async def test_malformed_hello_returns_error_frame_and_stays_unnegotiated(self):
        """Malformed Hello (missing compression) → error frame, negotiation off."""
        communicator = await self._connect()
        try:
            # Build a frame with type=hello but missing compression payload.
            bad_hello = {
                "trace_id": "00000000-0000-0000-0000-000000000001",
                "type": "hello",
                "seq": 1,
                "timestamp": "2026-07-20T00:00:00Z",
                "payload": {},  # missing "compression"
            }
            await communicator.send_to(text_data=json.dumps(bad_hello))
            response_raw = await communicator.receive_from()
            response = json.loads(response_raw)
            # Server should return an error frame (agent.status + status=error).
            self.assertEqual(response["type"], MessageType.WORKER_STATUS)
            self.assertEqual(response["payload"]["status"], "error")
            # And the consumer should remain non-negotiated.
            # (No direct access to consumer instance via communicator, but
            # we can verify by sending a normal frame and confirming
            # text_data round-trips — i.e., no compression kicked in.)
        finally:
            await communicator.disconnect()

    # ── Backward compat: legacy agent ───────────────────────────────

    async def test_legacy_agent_without_hello_stays_json(self):
        """Agent never sends Hello → all frames stay JSON text_data."""
        communicator = await self._connect()
        try:
            # Send a heartbeat directly (no Hello first).
            heartbeat = serialize_frame(
                msg_type=MessageType.WORKER_HEARTBEAT,
                payload={"status": "idle", "stats": {"cpu": 10, "memory": 20, "fps": 30}},
            )
            await communicator.send_to(text_data=heartbeat)
            # Expect an event.ack back as text_data (not bytes_data).
            ack_raw = await communicator.receive_from()
            # Should be a JSON string, not bytes.
            self.assertIsInstance(ack_raw, str)
            ack = json.loads(ack_raw)
            self.assertEqual(ack["type"], MessageType.EVENT_ACK)
        finally:
            await communicator.disconnect()


@override_settings(
    CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}},
)
class TestSendCompressionPath(TestCase):
    """Verify WorkerConsumer.send() switches to bytes_data post-negotiation."""

    async def _connect_and_negotiate(
        self,
        *,
        threshold: int = 64,  # low threshold so we can trigger compression easily
    ):
        """Connect + negotiate compression; return (communicator, consumer)."""
        communicator = WebsocketCommunicator(
            WorkerConsumer.as_asgi(), TEST_WS_PATH,
        )
        communicator.scope["agent"] = MagicMock(agent_id="test-agent-send")
        await communicator.connect()
        await communicator.receive_from()  # drain connect ack

        # Negotiate.
        hello_frame = build_hello_frame(
            [COMPRESSION_ALGORITHM_MSGPACK_ZLIB], threshold=threshold,
        )
        await communicator.send_to(text_data=json.dumps(hello_frame))
        await communicator.receive_from()  # drain Hello.ack

        return communicator

    async def test_large_frame_post_negotiation_sent_as_bytes(self):
        """After negotiation, large frames go out as compressed bytes_data.

        With threshold=32 even a small event.ack frame triggers compression,
        so the response should be bytes (proving send() took the compressed
        path). We then decompress and verify the content is the expected ack.
        """
        communicator = await self._connect_and_negotiate(threshold=32)
        try:
            heartbeat = serialize_frame(
                msg_type=MessageType.WORKER_HEARTBEAT,
                payload={"status": "idle", "stats": {"cpu": 1, "memory": 2, "fps": 3}},
            )
            await communicator.send_to(text_data=heartbeat)
            response = await communicator.receive_from()
            # With threshold=32 the ack frame (~150 bytes JSON) triggers
            # compression → response must be bytes.
            self.assertIsInstance(response, bytes,
                                 "Large ack frame should be compressed bytes_data")
            ack = _decode_response(response, threshold=32)
            self.assertEqual(ack["type"], MessageType.EVENT_ACK)
            self.assertEqual(ack["payload"]["ack_type"], MessageType.WORKER_HEARTBEAT)
        finally:
            await communicator.disconnect()

    async def test_small_frame_post_negotiation_stays_text(self):
        """After negotiation, frames < threshold still go out as JSON text_data."""
        communicator = await self._connect_and_negotiate(threshold=4096)
        try:
            # Send a heartbeat with a tiny payload — well under 4096 bytes.
            heartbeat = serialize_frame(
                msg_type=MessageType.WORKER_HEARTBEAT,
                payload={"status": "idle"},
            )
            await communicator.send_to(text_data=heartbeat)
            # The consumer's event.ack response should also be small → text_data.
            response = await communicator.receive_from()
            self.assertIsInstance(response, str)
            ack = json.loads(response)
            self.assertEqual(ack["type"], MessageType.EVENT_ACK)
        finally:
            await communicator.disconnect()


@override_settings(
    CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}},
)
class TestReceiveCompressionPath(TestCase):
    """Verify WorkerConsumer.receive() handles compressed bytes_data post-negotiation."""

    async def _connect_and_negotiate(
        self,
        *,
        threshold: int = 64,
        agent_id: str = "test-agent-recv",
    ):
        """Connect + negotiate compression; return communicator."""
        communicator = WebsocketCommunicator(
            WorkerConsumer.as_asgi(), TEST_WS_PATH,
        )
        communicator.scope["agent"] = MagicMock(agent_id=agent_id)
        await communicator.connect()
        await communicator.receive_from()  # drain connect ack

        hello_frame = build_hello_frame(
            [COMPRESSION_ALGORITHM_MSGPACK_ZLIB], threshold=threshold,
        )
        await communicator.send_to(text_data=json.dumps(hello_frame))
        await communicator.receive_from()  # drain Hello.ack

        return communicator

    async def test_compressed_heartbeat_round_trips_through_consumer(self):
        """Agent sends a compressed heartbeat → server decompresses + acks."""
        communicator = await self._connect_and_negotiate(threshold=32)
        try:
            # Build a heartbeat frame larger than threshold so the agent
            # would compress it on its end. Here we simulate the agent
            # side by manually compressing.
            heartbeat_payload = {
                "status": "idle",
                "stats": {"cpu": 10, "memory": 20, "fps": 30},
                "padding": "x" * 200,  # ensure body > 32 bytes
            }
            heartbeat_frame = {
                "trace_id": "00000000-0000-0000-0000-000000000002",
                "type": MessageType.WORKER_HEARTBEAT,
                "seq": 1,
                "timestamp": "2026-07-20T00:00:00Z",
                "payload": heartbeat_payload,
            }
            # Use a compressor matching the negotiated config.
            compressor = MessageCompressor(compress_threshold=32, use_msgpack=True)
            wire_bytes = compressor.compress(heartbeat_frame)
            # Send as bytes_data.
            await communicator.send_to(bytes_data=wire_bytes)

            # Consumer should decompress + dispatch → send event.ack back.
            # The ack frame may itself be compressed (threshold=32), so
            # decode either format.
            ack_raw = await communicator.receive_from()
            ack = _decode_response(ack_raw, threshold=32)
            self.assertEqual(ack["type"], MessageType.EVENT_ACK)
            self.assertEqual(ack["payload"]["ack_type"], MessageType.WORKER_HEARTBEAT)
        finally:
            await communicator.disconnect()

    async def test_compressed_frame_with_invalid_bytes_returns_error(self):
        """Garbage bytes_data post-negotiation → error frame, connection survives."""
        communicator = await self._connect_and_negotiate(threshold=32)
        try:
            # Send garbage bytes — not a valid compressor envelope.
            await communicator.send_to(bytes_data=b"not-a-valid-compressor-envelope")
            # Consumer should send an error frame (text or compressed bytes
            # depending on threshold — decode either way) and continue.
            response = await communicator.receive_from()
            error = _decode_response(response, threshold=32)
            self.assertEqual(error["type"], MessageType.WORKER_STATUS)
            self.assertEqual(error["payload"]["status"], "error")
        finally:
            await communicator.disconnect()

    async def test_mixed_mode_text_and_bytes_both_work_post_negotiation(self):
        """Post-negotiation, agent can send text_data AND bytes_data in any mix."""
        communicator = await self._connect_and_negotiate(threshold=32)
        try:
            # 1. Send a text_data heartbeat (small control frame path).
            small_heartbeat = serialize_frame(
                msg_type=MessageType.WORKER_HEARTBEAT,
                payload={"status": "idle"},
            )
            await communicator.send_to(text_data=small_heartbeat)
            ack1_raw = await communicator.receive_from()
            ack1 = _decode_response(ack1_raw, threshold=32)
            self.assertEqual(ack1["type"], MessageType.EVENT_ACK)

            # 2. Send a compressed bytes_data heartbeat (large frame path).
            large_payload = {
                "status": "idle",
                "stats": {"cpu": 10, "memory": 20, "fps": 30},
                "padding": "y" * 200,
            }
            heartbeat_frame = {
                "trace_id": "00000000-0000-0000-0000-000000000003",
                "type": MessageType.WORKER_HEARTBEAT,
                "seq": 2,
                "timestamp": "2026-07-20T00:00:00Z",
                "payload": large_payload,
            }
            compressor = MessageCompressor(compress_threshold=32, use_msgpack=True)
            wire_bytes = compressor.compress(heartbeat_frame)
            await communicator.send_to(bytes_data=wire_bytes)
            ack2_raw = await communicator.receive_from()
            ack2 = _decode_response(ack2_raw, threshold=32)

            # Both acks should be valid event.ack frames.
            for ack in (ack1, ack2):
                self.assertEqual(ack["type"], MessageType.EVENT_ACK)
        finally:
            await communicator.disconnect()
