"""压缩协商端到端测试。

从 ``test_protocol.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json
from unittest.mock import MagicMock

import pytest
from channels.testing import WebsocketCommunicator
from django.test import TestCase

from protocol.constants import MessageType
from protocol.consumers import WorkerConsumer
from protocol.message_compressor import (
    COMPRESSION_ALGORITHM_MSGPACK_ZLIB,
    DEFAULT_COMPRESS_THRESHOLD,
    MessageCompressor,
    build_hello_frame,
    parse_hello_ack_capabilities,
)
from protocol.serializers import serialize_frame
from protocol.tests import TEST_WS_PATH
from protocol.tests.protocol_test_helpers import _decode_response

pytestmark = pytest.mark.unit

class TestCompressionE2E(TestCase):
    """Full-flow E2E: negotiate → compress → verify wire properties."""

    async def _connect_and_negotiate(
        self,
        *,
        agent_id: str = "test-agent-e2e",
        threshold: int = DEFAULT_COMPRESS_THRESHOLD,
    ):
        """Connect + send Hello + drain Hello.ack. Returns (communicator, ack_frame)."""
        communicator = WebsocketCommunicator(
            WorkerConsumer.as_asgi(), TEST_WS_PATH,
        )
        communicator.scope["agent"] = MagicMock(agent_id=agent_id)
        await communicator.connect()
        await communicator.receive_from()  # drain connect ack

        hello = build_hello_frame(
            algorithms=[COMPRESSION_ALGORITHM_MSGPACK_ZLIB],
            threshold=threshold,
        )
        await communicator.send_to(text_data=json.dumps(hello))
        ack_raw = await communicator.receive_from()
        ack_frame = json.loads(ack_raw)  # Hello.ack is always JSON text
        return communicator, ack_frame

    async def test_full_negotiation_enables_compression(self):
        """Hello + Hello.ack flips server into compressed mode."""
        communicator, ack_frame = await self._connect_and_negotiate()
        try:
            self.assertEqual(ack_frame["type"], "hello.ack")
            algorithm, threshold, enabled = parse_hello_ack_capabilities(ack_frame)
            self.assertTrue(enabled)
            self.assertEqual(algorithm, COMPRESSION_ALGORITHM_MSGPACK_ZLIB)
            self.assertEqual(threshold, DEFAULT_COMPRESS_THRESHOLD)
        finally:
            await communicator.disconnect()

    async def test_large_frame_post_negotiation_is_compressed(self):
        """Frames >= threshold are sent as compressed bytes (not JSON text)."""
        # Use a small threshold so even a modest payload triggers compression.
        communicator, _ = await self._connect_and_negotiate(threshold=64)
        try:
            # Send a heartbeat; server's event.ack response is small (~150 bytes
            # JSON), which is still > 64 → compressed.
            heartbeat = serialize_frame(msg_type=MessageType.WORKER_HEARTBEAT)
            await communicator.send_to(text_data=heartbeat)

            response = await communicator.receive_from()
            self.assertIsInstance(
                response, bytes,
                "post-negotiation response >= threshold must be compressed bytes",
            )
            # Decompresses cleanly and matches expected ack structure.
            decoded = MessageCompressor(compress_threshold=64).decompress(response)
            self.assertEqual(decoded["type"], MessageType.EVENT_ACK)
        finally:
            await communicator.disconnect()

    async def test_compression_ratio_for_large_payload(self):
        """Wire size of a compressed large frame is <= 50% of JSON size.

        spec-42 acceptance: screenshot-like ~10KB payloads must see
        bandwidth reduction >= 50%. We build a comparable payload here
        (no base64 image, but a deeply nested structure with repeated
        strings) and verify the ratio.
        """
        # Build a ~10KB JSON-serializable payload (nested dict + list).
        big_payload = {
            "type": "task.result",
            "trace_id": "test-trace-id-e2e-0001",
            "seq": 42,
            "timestamp": "2026-07-20T12:00:00Z",
            "payload": {
                "execution_id": "exec-001",
                "success": True,
                "elapsed_time": 1.5,
                "steps": [
                    {"step_id": i, "name": f"step-{i}", "result": "ok" * 20}
                    for i in range(50)
                ],
                "screenshot_metadata": {
                    "width": 1920,
                    "height": 1080,
                    "format": "png",
                    "hash": "abc123" * 50,
                },
            },
        }
        json_size = len(json.dumps(big_payload).encode("utf-8"))
        self.assertGreater(json_size, 5000, "test payload must be > 5KB")

        # Compress with msgpack + zlib (server's chosen algorithm).
        compressor = MessageCompressor(compress_threshold=1, use_msgpack=True)
        wire_bytes = compressor.compress(big_payload)
        wire_size = len(wire_bytes)

        # Acceptance: wire_size <= 50% of json_size.
        ratio = wire_size / json_size
        self.assertLess(
            ratio, 0.5,
            f"compression ratio {ratio:.2%} does not meet <50% target "
            f"(json={json_size}B, wire={wire_size}B)",
        )

        # Round-trip integrity.
        decoded = compressor.decompress(wire_bytes)
        self.assertEqual(decoded, big_payload)

    async def test_round_trip_integrity_post_negotiation(self):
        """Compressed frames round-trip with no data loss."""
        communicator, _ = await self._connect_and_negotiate(threshold=32)
        try:
            # Send a heartbeat with a distinct trace_id we can verify back.
            heartbeat = serialize_frame(
                msg_type=MessageType.WORKER_HEARTBEAT,
                payload={"marker": "round-trip-test"},
            )
            await communicator.send_to(text_data=heartbeat)

            response = await communicator.receive_from()
            decoded = _decode_response(response, threshold=32)

            self.assertEqual(decoded["type"], MessageType.EVENT_ACK)
            self.assertEqual(
                decoded["payload"]["ack_type"],
                MessageType.WORKER_HEARTBEAT,
            )
        finally:
            await communicator.disconnect()

    async def test_legacy_agent_stays_json_end_to_end(self):
        """Agent that never sends Hello keeps the connection on JSON text."""
        communicator = WebsocketCommunicator(
            WorkerConsumer.as_asgi(), TEST_WS_PATH,
        )
        communicator.scope["agent"] = MagicMock(agent_id="legacy-agent")
        await communicator.connect()
        try:
            await communicator.receive_from()  # drain connect ack

            # Send a heartbeat directly (no Hello first).
            heartbeat = serialize_frame(msg_type=MessageType.WORKER_HEARTBEAT)
            await communicator.send_to(text_data=heartbeat)

            response = await communicator.receive_from()
            # Legacy path: response is JSON text, not compressed bytes.
            self.assertIsInstance(response, str)
            decoded = json.loads(response)
            self.assertEqual(decoded["type"], MessageType.EVENT_ACK)
        finally:
            await communicator.disconnect()

    async def test_small_frame_post_negotiation_stays_text(self):
        """Small frames (< threshold) post-negotiation avoid zlib overhead.

        The server's Hello.ack response itself is the canonical example:
        it's sent right after negotiation, as JSON text, because the
        payload is small and Hello.ack must be self-describing for the
        agent to decode it before any compressor is initialized.
        """
        communicator, _ = await self._connect_and_negotiate()
        # The _connect_and_negotiate helper already received Hello.ack as
        # JSON text — the fact that we got here without error proves
        # small frames stay text. The explicit assertion below documents
        # the invariant for future readers.
        try:
            # Send a tiny custom frame that the server will reject with an
            # error frame. Error frames are small and should stay JSON.
            await communicator.send_to(text_data="not a valid frame {{{")
            response = await communicator.receive_from()
            # Small error frame → JSON text (not bytes).
            self.assertIsInstance(response, str)
        finally:
            await communicator.disconnect()
