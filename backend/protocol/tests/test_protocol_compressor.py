"""MessageCompressor 往返 / 错误 / 性质与 hello 帧能力解析。

从 ``test_protocol.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json
import uuid
import zlib

import pytest
from django.test import SimpleTestCase

from protocol.constants import MessageType
from protocol.message_compressor import (
    COMPRESSION_ALGORITHM_MSGPACK_ZLIB,
    DEFAULT_COMPRESS_THRESHOLD,
    HelloFrameError,
    MessageCompressor,
    MessageCompressorError,
    build_hello_ack_frame,
    build_hello_frame,
    parse_hello_ack_capabilities,
    parse_hello_capabilities,
)
from protocol.tests.protocol_test_helpers import (
    _FLAG_RAW,
    _FLAG_ZLIB,
    _FORMAT_JSON,
    _FORMAT_MSGPACK,
    _HEADER_SIZE,
)

pytestmark = pytest.mark.unit

class TestMessageCompressorRoundTrip(SimpleTestCase):
    """Verify MessageCompressor.compress → decompress returns original payload."""

    def test_small_payload_json_round_trip(self):
        """Small payload (below threshold) uses JSON + raw (no zlib)."""
        compressor = MessageCompressor(compress_threshold=1024, use_msgpack=False)
        payload = {"type": "agent.heartbeat", "seq": 1}
        wire = compressor.compress(payload)

        # Header layout: [format=json][flag=raw][reserved x3]
        self.assertEqual(wire[0], _FORMAT_JSON)
        self.assertEqual(wire[1], _FLAG_RAW)
        self.assertEqual(wire[2:5], b"\x00\x00\x00")

        result = compressor.decompress(wire)
        self.assertEqual(result, payload)

    def test_large_payload_json_zlib_round_trip(self):
        """Large JSON payload (above threshold) uses JSON + zlib."""
        compressor = MessageCompressor(compress_threshold=64, use_msgpack=False)
        # Build a payload > 64 bytes when serialized.
        payload = {"type": "task.dispatch", "data": "x" * 200}
        wire = compressor.compress(payload)

        self.assertEqual(wire[0], _FORMAT_JSON)
        self.assertEqual(wire[1], _FLAG_ZLIB)

        result = compressor.decompress(wire)
        self.assertEqual(result, payload)

    def test_msgpack_round_trip_when_available(self):
        """When msgpack is installed, large payload uses msgpack + zlib."""
        try:
            import msgpack  # noqa: F401  # type: ignore[import-not-found]
        except ImportError:
            self.skipTest("msgpack not installed — skipping msgpack path test")

        compressor = MessageCompressor(compress_threshold=32, use_msgpack=True)
        payload = {"type": "screenshot.frame", "data": b"\x00" * 200}
        wire = compressor.compress(payload)

        self.assertEqual(wire[0], _FORMAT_MSGPACK)
        self.assertEqual(wire[1], _FLAG_ZLIB)

        result = compressor.decompress(wire)
        # msgpack preserves bytes as bytes (use_bin_type=True / raw=False).
        self.assertEqual(result, payload)

    def test_threshold_boundary_no_compression(self):
        """Payload strictly below threshold is not compressed."""
        body = json.dumps({"x": "y" * 50}, ensure_ascii=False).encode("utf-8")
        # Implementation uses `>=`, so body == threshold triggers compression.
        # For the "no compression" path we need body < threshold.
        threshold = len(body) + 1
        compressor = MessageCompressor(compress_threshold=threshold, use_msgpack=False)
        wire = compressor.compress({"x": "y" * 50})
        self.assertEqual(wire[1], _FLAG_RAW)

    def test_threshold_boundary_compression_at_equal(self):
        """Payload size == threshold triggers compression (>= semantics)."""
        body = json.dumps({"x": "y" * 50}, ensure_ascii=False).encode("utf-8")
        # body == threshold → compression triggers.
        threshold = len(body)
        compressor = MessageCompressor(compress_threshold=threshold, use_msgpack=False)
        wire = compressor.compress({"x": "y" * 50})
        self.assertEqual(wire[1], _FLAG_ZLIB)

    def test_none_payload_treated_as_empty_dict(self):
        """compress(None) should serialize as {} per implementation contract."""
        compressor = MessageCompressor(use_msgpack=False)
        wire = compressor.compress(None)
        result = compressor.decompress(wire)
        self.assertEqual(result, {})


class TestMessageCompressorErrors(SimpleTestCase):
    """Verify error handling for malformed wire bytes and bad constructor args."""

    def test_decompress_rejects_non_bytes(self):
        compressor = MessageCompressor()
        with self.assertRaises(MessageCompressorError) as ctx:
            compressor.decompress("not bytes")  # type: ignore[arg-type]
        self.assertIn("expected bytes", str(ctx.exception))

    def test_decompress_rejects_short_data(self):
        compressor = MessageCompressor()
        with self.assertRaises(MessageCompressorError) as ctx:
            compressor.decompress(b"\x00\x00")
        self.assertIn("data too short", str(ctx.exception))

    def test_decompress_rejects_unknown_format_byte(self):
        compressor = MessageCompressor()
        # Header with invalid format byte 0xFF, raw flag, 3 reserved + body.
        bad = bytes([0xFF, _FLAG_RAW]) + b"\x00\x00\x00" + b"{}"
        with self.assertRaises(MessageCompressorError) as ctx:
            compressor.decompress(bad)
        self.assertIn("unknown format byte", str(ctx.exception))

    def test_decompress_rejects_unknown_flag_byte(self):
        compressor = MessageCompressor()
        bad = bytes([_FORMAT_JSON, 0xFF]) + b"\x00\x00\x00" + b"{}"
        with self.assertRaises(MessageCompressorError) as ctx:
            compressor.decompress(bad)
        self.assertIn("unknown flag byte", str(ctx.exception))

    def test_decompress_rejects_corrupted_zlib_body(self):
        compressor = MessageCompressor()
        # Header says JSON + zlib but body is not valid zlib stream.
        bad = bytes([_FORMAT_JSON, _FLAG_ZLIB]) + b"\x00\x00\x00" + b"not-zlib"
        with self.assertRaises(MessageCompressorError) as ctx:
            compressor.decompress(bad)
        self.assertIn("zlib decompress failed", str(ctx.exception))

    def test_decompress_rejects_invalid_json_body(self):
        compressor = MessageCompressor()
        bad = bytes([_FORMAT_JSON, _FLAG_RAW]) + b"\x00\x00\x00" + b"not-json"
        with self.assertRaises(MessageCompressorError) as ctx:
            compressor.decompress(bad)
        self.assertIn("json decode failed", str(ctx.exception))

    def test_constructor_rejects_negative_threshold(self):
        with self.assertRaises(ValueError):
            MessageCompressor(compress_threshold=-1)

    def test_constructor_rejects_invalid_zlib_level(self):
        with self.assertRaises(ValueError):
            MessageCompressor(zlib_level=99)

    def test_compress_rejects_non_serializable_payload(self):
        compressor = MessageCompressor(use_msgpack=False)
        with self.assertRaises(MessageCompressorError) as ctx:
            compressor.compress({"bad": object()})
        self.assertIn("serialization failed", str(ctx.exception))


class TestMessageCompressorProperties(SimpleTestCase):
    """Verify public property accessors."""

    def test_compress_threshold_property(self):
        compressor = MessageCompressor(compress_threshold=512)
        self.assertEqual(compressor.compress_threshold, 512)

    def test_uses_msgpack_property_false_when_forced_json(self):
        compressor = MessageCompressor(use_msgpack=False)
        self.assertFalse(compressor.uses_msgpack)

    def test_uses_msgpack_property_reflects_availability(self):
        try:
            import msgpack  # noqa: F401  # type: ignore[import-not-found]
        except ImportError:
            compressor = MessageCompressor(use_msgpack=True)
            self.assertFalse(compressor.uses_msgpack)
        else:
            compressor = MessageCompressor(use_msgpack=True)
            self.assertTrue(compressor.uses_msgpack)


# ────────────────────────────────────────────────────────────────────
# Hello / Hello.ack frame helpers (spec-42)
# ────────────────────────────────────────────────────────────────────


class TestBuildHelloFrame(SimpleTestCase):
    """Tests for build_hello_frame."""

    def test_defaults_with_single_algorithm(self):
        frame = build_hello_frame([COMPRESSION_ALGORITHM_MSGPACK_ZLIB])
        self.assertEqual(frame["type"], "hello")
        self.assertEqual(frame["seq"], 1)
        self.assertIn("trace_id", frame)
        self.assertIn("timestamp", frame)
        compression = frame["payload"]["compression"]
        self.assertEqual(compression["algorithms"], [COMPRESSION_ALGORITHM_MSGPACK_ZLIB])
        self.assertEqual(compression["threshold"], DEFAULT_COMPRESS_THRESHOLD)

    def test_custom_threshold_and_trace_id_and_seq(self):
        custom_id = "11111111-1111-1111-1111-111111111111"
        frame = build_hello_frame(
            algorithms=["algo-a", "algo-b"],
            threshold=2048,
            trace_id=custom_id,
            seq=42,
        )
        self.assertEqual(frame["trace_id"], custom_id)
        self.assertEqual(frame["seq"], 42)
        self.assertEqual(frame["payload"]["compression"]["algorithms"], ["algo-a", "algo-b"])
        self.assertEqual(frame["payload"]["compression"]["threshold"], 2048)

    def test_generated_trace_id_is_valid_uuid(self):

        frame = build_hello_frame(["algo"])
        # Should not raise.
        uuid.UUID(frame["trace_id"])

    def test_timestamp_is_iso_with_z_suffix(self):
        frame = build_hello_frame(["algo"])
        ts = frame["timestamp"]
        self.assertTrue(ts.endswith("Z"), f"timestamp should end with 'Z', got: {ts!r}")

    def test_empty_algorithms_raises(self):
        with self.assertRaises(HelloFrameError) as ctx:
            build_hello_frame([])
        self.assertIn("non-empty", str(ctx.exception))

    def test_negative_threshold_raises(self):
        with self.assertRaises(HelloFrameError):
            build_hello_frame(["algo"], threshold=-1)

    def test_non_int_threshold_raises(self):
        with self.assertRaises(HelloFrameError):
            build_hello_frame(["algo"], threshold="1024")  # type: ignore[arg-type]

    def test_algorithms_list_is_copied(self):
        """Mutating the input list after build must not affect the frame."""
        original = ["algo-a"]
        frame = build_hello_frame(original)
        original.append("algo-b")
        self.assertEqual(frame["payload"]["compression"]["algorithms"], ["algo-a"])


class TestBuildHelloAckFrame(SimpleTestCase):
    """Tests for build_hello_ack_frame."""

    def test_defaults_with_enabled_true(self):
        frame = build_hello_ack_frame(COMPRESSION_ALGORITHM_MSGPACK_ZLIB)
        self.assertEqual(frame["type"], "hello.ack")
        self.assertEqual(frame["seq"], 1)
        compression = frame["payload"]["compression"]
        self.assertEqual(compression["algorithm"], COMPRESSION_ALGORITHM_MSGPACK_ZLIB)
        self.assertEqual(compression["threshold"], DEFAULT_COMPRESS_THRESHOLD)
        self.assertIs(compression["enabled"], True)

    def test_disabled_flag(self):
        frame = build_hello_ack_frame(
            algorithm=COMPRESSION_ALGORITHM_MSGPACK_ZLIB,
            enabled=False,
        )
        self.assertIs(frame["payload"]["compression"]["enabled"], False)

    def test_custom_threshold_and_trace_id(self):
        custom_id = "22222222-2222-2222-2222-222222222222"
        frame = build_hello_ack_frame(
            algorithm="zstd",
            threshold=4096,
            trace_id=custom_id,
            seq=7,
        )
        self.assertEqual(frame["trace_id"], custom_id)
        self.assertEqual(frame["seq"], 7)
        self.assertEqual(frame["payload"]["compression"]["algorithm"], "zstd")
        self.assertEqual(frame["payload"]["compression"]["threshold"], 4096)

    def test_empty_algorithm_raises(self):
        with self.assertRaises(HelloFrameError) as ctx:
            build_hello_ack_frame("")
        self.assertIn("non-empty", str(ctx.exception))

    def test_negative_threshold_raises(self):
        with self.assertRaises(HelloFrameError):
            build_hello_ack_frame("algo", threshold=-5)

    def test_non_int_threshold_raises(self):
        with self.assertRaises(HelloFrameError):
            build_hello_ack_frame("algo", threshold=1.5)  # type: ignore[arg-type]


class TestParseHelloCapabilities(SimpleTestCase):
    """Tests for parse_hello_capabilities."""

    def test_valid_frame_round_trip(self):
        frame = build_hello_frame(["msgpack+zlib", "zstd"], threshold=2048)
        algorithms, threshold = parse_hello_capabilities(frame)
        self.assertEqual(algorithms, ["msgpack+zlib", "zstd"])
        self.assertEqual(threshold, 2048)

    def test_valid_frame_default_threshold(self):
        frame = build_hello_frame(["msgpack+zlib"])
        algorithms, threshold = parse_hello_capabilities(frame)
        self.assertEqual(algorithms, ["msgpack+zlib"])
        self.assertEqual(threshold, DEFAULT_COMPRESS_THRESHOLD)

    def test_non_dict_input_raises(self):
        with self.assertRaises(HelloFrameError) as ctx:
            parse_hello_capabilities("not a dict")  # type: ignore[arg-type]
        self.assertIn("expected dict", str(ctx.exception))

    def test_wrong_type_raises(self):
        frame = {"type": "agent.heartbeat", "payload": {}}
        with self.assertRaises(HelloFrameError) as ctx:
            parse_hello_capabilities(frame)
        self.assertIn("not a hello frame", str(ctx.exception))

    def test_missing_payload_raises(self):
        frame = {"type": "hello"}
        with self.assertRaises(HelloFrameError) as ctx:
            parse_hello_capabilities(frame)
        self.assertIn("payload must be dict", str(ctx.exception))

    def test_payload_not_dict_raises(self):
        frame = {"type": "hello", "payload": "not a dict"}
        with self.assertRaises(HelloFrameError):
            parse_hello_capabilities(frame)

    def test_missing_compression_raises(self):
        frame = {"type": "hello", "payload": {}}
        with self.assertRaises(HelloFrameError) as ctx:
            parse_hello_capabilities(frame)
        self.assertIn("compression must be dict", str(ctx.exception))

    def test_compression_not_dict_raises(self):
        frame = {"type": "hello", "payload": {"compression": "not a dict"}}
        with self.assertRaises(HelloFrameError):
            parse_hello_capabilities(frame)

    def test_empty_algorithms_raises(self):
        frame = {
            "type": "hello",
            "payload": {"compression": {"algorithms": [], "threshold": 1024}},
        }
        with self.assertRaises(HelloFrameError) as ctx:
            parse_hello_capabilities(frame)
        self.assertIn("algorithms must be a non-empty list", str(ctx.exception))

    def test_algorithms_not_list_raises(self):
        frame = {
            "type": "hello",
            "payload": {"compression": {"algorithms": "not a list", "threshold": 1024}},
        }
        with self.assertRaises(HelloFrameError):
            parse_hello_capabilities(frame)

    def test_invalid_threshold_raises(self):
        frame = {
            "type": "hello",
            "payload": {"compression": {"algorithms": ["x"], "threshold": -1}},
        }
        with self.assertRaises(HelloFrameError):
            parse_hello_capabilities(frame)

    def test_missing_threshold_uses_default(self):
        frame = {
            "type": "hello",
            "payload": {"compression": {"algorithms": ["x"]}},
        }
        algorithms, threshold = parse_hello_capabilities(frame)
        self.assertEqual(algorithms, ["x"])
        self.assertEqual(threshold, DEFAULT_COMPRESS_THRESHOLD)


class TestParseHelloAckCapabilities(SimpleTestCase):
    """Tests for parse_hello_ack_capabilities."""

    def test_valid_frame_round_trip(self):
        frame = build_hello_ack_frame(
            algorithm="msgpack+zlib",
            threshold=2048,
            enabled=True,
        )
        algorithm, threshold, enabled = parse_hello_ack_capabilities(frame)
        self.assertEqual(algorithm, "msgpack+zlib")
        self.assertEqual(threshold, 2048)
        self.assertIs(enabled, True)

    def test_valid_frame_disabled(self):
        frame = build_hello_ack_frame("msgpack+zlib", enabled=False)
        algorithm, threshold, enabled = parse_hello_ack_capabilities(frame)
        self.assertEqual(algorithm, "msgpack+zlib")
        self.assertIs(enabled, False)

    def test_non_dict_input_raises(self):
        with self.assertRaises(HelloFrameError) as ctx:
            parse_hello_ack_capabilities(None)  # type: ignore[arg-type]
        self.assertIn("expected dict", str(ctx.exception))

    def test_wrong_type_raises(self):
        frame = {"type": "hello", "payload": {}}
        with self.assertRaises(HelloFrameError) as ctx:
            parse_hello_ack_capabilities(frame)
        self.assertIn("not a hello.ack frame", str(ctx.exception))

    def test_missing_payload_raises(self):
        frame = {"type": "hello.ack"}
        with self.assertRaises(HelloFrameError) as ctx:
            parse_hello_ack_capabilities(frame)
        self.assertIn("payload must be dict", str(ctx.exception))

    def test_missing_compression_raises(self):
        frame = {"type": "hello.ack", "payload": {}}
        with self.assertRaises(HelloFrameError) as ctx:
            parse_hello_ack_capabilities(frame)
        self.assertIn("compression must be dict", str(ctx.exception))

    def test_missing_algorithm_raises(self):
        frame = {
            "type": "hello.ack",
            "payload": {"compression": {"threshold": 1024, "enabled": True}},
        }
        with self.assertRaises(HelloFrameError) as ctx:
            parse_hello_ack_capabilities(frame)
        self.assertIn("algorithm must be non-empty str", str(ctx.exception))

    def test_empty_algorithm_raises(self):
        frame = {
            "type": "hello.ack",
            "payload": {"compression": {"algorithm": "", "threshold": 1024}},
        }
        with self.assertRaises(HelloFrameError):
            parse_hello_ack_capabilities(frame)

    def test_algorithm_not_str_raises(self):
        frame = {
            "type": "hello.ack",
            "payload": {"compression": {"algorithm": 123, "threshold": 1024}},
        }
        with self.assertRaises(HelloFrameError):
            parse_hello_ack_capabilities(frame)

    def test_invalid_threshold_raises(self):
        frame = {
            "type": "hello.ack",
            "payload": {"compression": {"algorithm": "x", "threshold": -1}},
        }
        with self.assertRaises(HelloFrameError):
            parse_hello_ack_capabilities(frame)

    def test_missing_threshold_uses_default(self):
        frame = {
            "type": "hello.ack",
            "payload": {"compression": {"algorithm": "x", "enabled": True}},
        }
        algorithm, threshold, enabled = parse_hello_ack_capabilities(frame)
        self.assertEqual(algorithm, "x")
        self.assertEqual(threshold, DEFAULT_COMPRESS_THRESHOLD)
        self.assertIs(enabled, True)

    def test_missing_enabled_defaults_true(self):
        frame = {
            "type": "hello.ack",
            "payload": {"compression": {"algorithm": "x", "threshold": 1024}},
        }
        _, _, enabled = parse_hello_ack_capabilities(frame)
        self.assertIs(enabled, True)


# ────────────────────────────────────────────────────────────────────
# Wire-format envelope stability
# ────────────────────────────────────────────────────────────────────


class TestWireFormatEnvelope(SimpleTestCase):
    """Verify the 5-byte envelope is self-describing and stable."""

    def test_header_size_is_5_bytes(self):
        compressor = MessageCompressor(use_msgpack=False)
        wire = compressor.compress({"x": 1})
        self.assertGreaterEqual(len(wire), _HEADER_SIZE)

    def test_reserved_bytes_are_zero(self):
        compressor = MessageCompressor(use_msgpack=False)
        wire = compressor.compress({"x": 1})
        self.assertEqual(wire[2:5], b"\x00\x00\x00")

    def test_format_byte_distinct_for_json_vs_msgpack(self):
        json_compressor = MessageCompressor(use_msgpack=False)
        json_wire = json_compressor.compress({"x": 1})
        self.assertEqual(json_wire[0], _FORMAT_JSON)

        try:
            import msgpack  # noqa: F401  # type: ignore[import-not-found]
        except ImportError:
            self.skipTest("msgpack not installed")
        msgpack_compressor = MessageCompressor(use_msgpack=True)
        msgpack_wire = msgpack_compressor.compress({"x": 1})
        self.assertEqual(msgpack_wire[0], _FORMAT_MSGPACK)
        self.assertNotEqual(json_wire[0], msgpack_wire[0])

    def test_compressed_body_is_valid_zlib_stream(self):
        """Body of a compressed frame should be a valid zlib stream."""
        compressor = MessageCompressor(compress_threshold=32, use_msgpack=False)
        wire = compressor.compress({"data": "x" * 100})
        self.assertEqual(wire[1], _FLAG_ZLIB)
        body = wire[_HEADER_SIZE:]
        # Should not raise — confirms body is a valid zlib stream.
        decompressed = zlib.decompress(body)
        self.assertEqual(json.loads(decompressed.decode("utf-8")), {"data": "x" * 100})


# ────────────────────────────────────────────────────────────────────
# Constants sanity check
# ────────────────────────────────────────────────────────────────────


class TestProtocolConstants(SimpleTestCase):
    """Verify protocol-level constants are stable (spec-42 wire contract)."""

    def test_algorithm_identifier_value(self):
        """The algorithm string is the wire contract — must not change without
        bumping protocol version on both backend + agent."""
        self.assertEqual(COMPRESSION_ALGORITHM_MSGPACK_ZLIB, "msgpack+zlib")

    def test_default_threshold_value(self):
        """1 KB is the documented sweet spot — verify it is the actual default."""
        self.assertEqual(DEFAULT_COMPRESS_THRESHOLD, 1024)

    def test_hello_frame_type_matches_message_type_constant(self):
        """build_hello_frame should produce type="hello" matching MessageType.HELLO."""

        frame = build_hello_frame(["msgpack+zlib"])
        self.assertEqual(frame["type"], MessageType.HELLO)

    def test_hello_ack_frame_type_matches_message_type_constant(self):

        frame = build_hello_ack_frame("msgpack+zlib")
        self.assertEqual(frame["type"], MessageType.HELLO_ACK)


# ────────────────────────────────────────────────────────────────────
# Cross-helper round-trip (build → parse → build_ack → parse_ack)
# ────────────────────────────────────────────────────────────────────


class TestNegotiationRoundTrip(SimpleTestCase):
    """End-to-end helper round-trip simulating a full negotiation exchange."""

    def test_full_negotiation_flow(self):
        """Simulate: agent builds hello → server parses + builds ack → agent parses ack."""
        # 1. Agent advertises capabilities.
        agent_hello = build_hello_frame(
            algorithms=[COMPRESSION_ALGORITHM_MSGPACK_ZLIB],
            threshold=2048,
        )
        # 2. Server parses hello.
        algorithms, threshold = parse_hello_capabilities(agent_hello)
        self.assertIn(COMPRESSION_ALGORITHM_MSGPACK_ZLIB, algorithms)
        self.assertEqual(threshold, 2048)
        # 3. Server picks the algorithm and responds.
        server_ack = build_hello_ack_frame(
            algorithm=COMPRESSION_ALGORITHM_MSGPACK_ZLIB,
            threshold=threshold,
            enabled=True,
        )
        # 4. Agent parses ack and switches to compressed mode.
        algorithm, negotiated_threshold, enabled = parse_hello_ack_capabilities(server_ack)
        self.assertEqual(algorithm, COMPRESSION_ALGORITHM_MSGPACK_ZLIB)
        self.assertEqual(negotiated_threshold, 2048)
        self.assertTrue(enabled)

    def test_server_declines_compression_flow(self):
        """Server can decline (enabled=False) — agent must fall back to JSON."""
        agent_hello = build_hello_frame(["msgpack+zlib"])
        _, _ = parse_hello_capabilities(agent_hello)
        server_ack = build_hello_ack_frame(
            algorithm="msgpack+zlib",
            enabled=False,  # decline
        )
        _, _, enabled = parse_hello_ack_capabilities(server_ack)
        self.assertFalse(enabled)
