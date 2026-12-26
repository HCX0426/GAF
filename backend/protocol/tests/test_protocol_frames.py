"""消息帧序列化 / 反序列化 / schema 校验与 Consumer 行为。

从 ``test_protocol.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json
import uuid
from unittest.mock import MagicMock

import pytest
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.test import TestCase, override_settings
from gaf_core.tracing.context import current_trace_id
from rest_framework import serializers

from protocol.constants import MESSAGE_FRAME_SCHEMA, MessageType
from protocol.consumers import FrontendConsumer, WorkerConsumer
from protocol.serializers import (
    MessageFrameSerializer,
    build_error_frame,
    deserialize_frame,
    serialize_frame,
)
from protocol.tests import TEST_WS_PATH

pytestmark = pytest.mark.unit


class TestSerializeFrame(TestCase):
    """测试 serialize_frame 序列化消息帧。"""

    def test_serialize_all_14_types(self):
        """验证 14 种消息类型均可正常序列化出有效 JSON 帧。"""
        for msg_type in MessageType.all_types():
            result = serialize_frame(msg_type=msg_type)
            self.assertIsInstance(result, str)
            data = json.loads(result)
            self.assertIn("trace_id", data)
            self.assertIn("type", data)
            self.assertIn("seq", data)
            self.assertIn("timestamp", data)
            self.assertIn("payload", data)
            self.assertEqual(data["type"], msg_type)
            self.assertEqual(data["seq"], 1)
            self.assertEqual(data["payload"], {})
            uuid.UUID(data["trace_id"])

    def test_serialize_with_payload(self):
        """验证带 payload 的序列化。"""
        payload = {"agent_id": "agent-001", "version": "1.0"}
        result = serialize_frame(
            msg_type=MessageType.WORKER_REGISTER,
            payload=payload,
        )
        data = json.loads(result)
        self.assertEqual(data["payload"], payload)

    def test_serialize_with_custom_trace_id(self):
        """验证自定义 trace_id 的序列化。"""
        custom_id = uuid.uuid4()
        result = serialize_frame(
            msg_type=MessageType.WORKER_HEARTBEAT,
            trace_id=custom_id,
        )
        data = json.loads(result)
        self.assertEqual(data["trace_id"], str(custom_id))

    def test_serialize_invalid_type_raises(self):
        """验证无效消息类型抛出 ValueError。"""
        with self.assertRaises(ValueError):
            serialize_frame(msg_type="invalid.type")

    def test_serialize_with_custom_seq(self):
        """验证自定义 seq 序号。"""
        result = serialize_frame(
            msg_type=MessageType.TASK_RESULT,
            seq=42,
        )
        data = json.loads(result)
        self.assertEqual(data["seq"], 42)


class TestSerializeFrameContextVar(TestCase):
    """B3-1 (spec 2026-07-30-debug-directory-restructure): 断点②修复.

    ``serialize_frame`` 当 ``trace_id=None`` 时优先从 ``current_trace_id``
    ContextVar 取 (HTTP 请求经由 TracingMiddleware 注入), ContextVar 也
    未设置时才回退到 ``uuid.uuid4()``. 这样 15 个调用点零改动即可让所有
    WS 帧自动携带当前请求的 trace_id, 实现 HTTP → WS trace 全链路贯穿.
    """

    def test_uses_contextvar_trace_id_when_not_passed(self):
        """不传 trace_id 参数时, 应使用 ContextVar 中的 trace_id."""
        ctx_trace_id = "550e8400-e29b-41d4-a716-446655440000"
        token = current_trace_id.set(ctx_trace_id)
        try:
            result = serialize_frame(msg_type=MessageType.WORKER_HEARTBEAT)
        finally:
            current_trace_id.reset(token)
        data = json.loads(result)
        self.assertEqual(data["trace_id"], ctx_trace_id)

    def test_explicit_trace_id_overrides_contextvar(self):
        """显式传 trace_id 应覆盖 ContextVar 中的值."""
        ctx_trace_id = "11111111-2222-3333-4444-555555555555"
        explicit_id = uuid.UUID("99999999-8888-7777-6666-555555555555")
        token = current_trace_id.set(ctx_trace_id)
        try:
            result = serialize_frame(
                msg_type=MessageType.WORKER_HEARTBEAT,
                trace_id=explicit_id,
            )
        finally:
            current_trace_id.reset(token)
        data = json.loads(result)
        self.assertEqual(data["trace_id"], str(explicit_id))

    def test_falls_back_to_uuid_when_contextvar_unset(self):
        """ContextVar 未设置时, 应回退到新生成的 UUID."""
        # 确保 ContextVar 默认为 None
        self.assertIsNone(current_trace_id.get())
        result = serialize_frame(msg_type=MessageType.WORKER_HEARTBEAT)
        data = json.loads(result)
        # 应该是合法 UUID (回退生成)
        uuid.UUID(data["trace_id"])

    def test_falls_back_to_uuid_when_contextvar_none(self):
        """ContextVar 显式为 None 时, 也应回退到新生成的 UUID."""
        token = current_trace_id.set(None)
        try:
            result = serialize_frame(msg_type=MessageType.WORKER_HEARTBEAT)
        finally:
            current_trace_id.reset(token)
        data = json.loads(result)
        uuid.UUID(data["trace_id"])

    def test_contextvar_trace_id_propagates_across_multiple_calls(self):
        """同一 ContextVar scope 内的多次 serialize_frame 调用使用同一 trace_id."""
        ctx_trace_id = "abcdef12-3456-7890-abcd-ef1234567890"
        token = current_trace_id.set(ctx_trace_id)
        try:
            r1 = serialize_frame(msg_type=MessageType.WORKER_HEARTBEAT)
            r2 = serialize_frame(msg_type=MessageType.TASK_PROGRESS)
            r3 = serialize_frame(msg_type=MessageType.TASK_RESULT)
        finally:
            current_trace_id.reset(token)
        ids = {json.loads(r)["trace_id"] for r in (r1, r2, r3)}
        self.assertEqual(ids, {ctx_trace_id})


class TestDeserializeFrame(TestCase):
    """测试 deserialize_frame 反序列化与校验。"""

    def test_deserialize_valid_frame(self):
        """验证合法帧反序列化成功。"""
        raw = serialize_frame(msg_type=MessageType.TASK_PROGRESS)
        data = deserialize_frame(raw)
        self.assertEqual(data["type"], MessageType.TASK_PROGRESS)
        self.assertEqual(data["seq"], 1)

    def test_deserialize_from_dict(self):
        """验证 dict 输入也能反序列化。"""
        frame_dict = {
            "trace_id": str(uuid.uuid4()),
            "type": MessageType.WORKER_HEARTBEAT,
            "seq": 5,
            "timestamp": "2026-05-18T12:00:00Z",
            "payload": {"cpu": 0.5},
        }
        data = deserialize_frame(frame_dict)
        self.assertEqual(data["type"], MessageType.WORKER_HEARTBEAT)
        self.assertEqual(data["seq"], 5)

    def test_deserialize_invalid_json(self):
        """验证非法 JSON 抛出 JSONDecodeError。"""
        with self.assertRaises(json.JSONDecodeError):
            deserialize_frame("not a json string {{{")

    def test_deserialize_unsupported_type(self):
        """验证不支持的类型抛出 ValueError。"""
        with self.assertRaises(ValueError):
            deserialize_frame(12345)

    def test_deserialize_missing_required_fields(self):
        """验证缺失必填字段抛出 ValidationError。"""
        with self.assertRaises(serializers.ValidationError):
            deserialize_frame({"type": MessageType.WORKER_HEARTBEAT})

    def test_deserialize_extra_fields_rejected(self):
        """验证额外字段被禁止。"""
        frame_dict = {
            "trace_id": str(uuid.uuid4()),
            "type": MessageType.WORKER_HEARTBEAT,
            "seq": 1,
            "timestamp": "2026-05-18T12:00:00Z",
            "payload": {},
            "unauthorized_field": "should_be_rejected",
        }
        with self.assertRaises(serializers.ValidationError):
            deserialize_frame(frame_dict)

    def test_deserialize_invalid_type_enum(self):
        """验证不在枚举内的 type 被拒绝。"""
        frame_dict = {
            "trace_id": str(uuid.uuid4()),
            "type": "not.a.valid.type",
            "seq": 1,
            "timestamp": "2026-05-18T12:00:00Z",
            "payload": {},
        }
        with self.assertRaises(serializers.ValidationError):
            deserialize_frame(frame_dict)

    def test_deserialize_seq_zero_rejected(self):
        """验证 seq 为 0 被拒绝（min_value=1）。"""
        frame_dict = {
            "trace_id": str(uuid.uuid4()),
            "type": MessageType.WORKER_HEARTBEAT,
            "seq": 0,
            "timestamp": "2026-05-18T12:00:00Z",
            "payload": {},
        }
        with self.assertRaises(serializers.ValidationError):
            deserialize_frame(frame_dict)

    def test_deserialize_invalid_uuid_rejected(self):
        """验证非法 UUID 格式被拒绝。"""
        frame_dict = {
            "trace_id": "not-a-uuid",
            "type": MessageType.WORKER_HEARTBEAT,
            "seq": 1,
            "timestamp": "2026-05-18T12:00:00Z",
            "payload": {},
        }
        with self.assertRaises(serializers.ValidationError):
            deserialize_frame(frame_dict)

    def test_deserialize_payload_not_dict_rejected(self):
        """验证 payload 非 object 类型被拒绝。"""
        frame_dict = {
            "trace_id": str(uuid.uuid4()),
            "type": MessageType.WORKER_HEARTBEAT,
            "seq": 1,
            "timestamp": "2026-05-18T12:00:00Z",
            "payload": "should_be_dict",
        }
        with self.assertRaises(serializers.ValidationError):
            deserialize_frame(frame_dict)


class TestMessageFrameSerializer(TestCase):
    """测试 MessageFrameSerializer 校验逻辑。"""

    def test_valid_data(self):
        """验证合法数据通过校验。"""
        serializer = MessageFrameSerializer(data={
            "trace_id": str(uuid.uuid4()),
            "type": MessageType.WORKER_HEARTBEAT,
            "seq": 1,
            "timestamp": "2026-05-18T12:00:00Z",
            "payload": {},
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_invalid_type_choice(self):
        """验证不在 ChoiceField 枚举内的 type 校验失败。"""
        serializer = MessageFrameSerializer(data={
            "trace_id": str(uuid.uuid4()),
            "type": "unknown.type",
            "seq": 1,
            "timestamp": "2026-05-18T12:00:00Z",
            "payload": {},
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn("type", serializer.errors)

    def test_negative_seq_rejected(self):
        """验证负数 seq 被拒绝。"""
        serializer = MessageFrameSerializer(data={
            "trace_id": str(uuid.uuid4()),
            "type": MessageType.WORKER_HEARTBEAT,
            "seq": -1,
            "timestamp": "2026-05-18T12:00:00Z",
            "payload": {},
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn("seq", serializer.errors)

    def test_extra_fields_in_validate(self):
        """验证 validate() 方法拒绝附加字段。"""
        serializer = MessageFrameSerializer(data={
            "trace_id": str(uuid.uuid4()),
            "type": MessageType.WORKER_HEARTBEAT,
            "seq": 1,
            "timestamp": "2026-05-18T12:00:00Z",
            "payload": {},
            "bogus": True,
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn("_schema", serializer.errors)


class TestBuildErrorFrame(TestCase):
    """测试 build_error_frame 错误帧构建。"""

    def test_build_error_frame(self):
        """验证错误帧结构正确。"""
        result = build_error_frame("测试错误消息")
        data = json.loads(result)
        self.assertEqual(data["type"], MessageType.WORKER_STATUS)
        self.assertEqual(data["payload"]["status"], "error")
        self.assertEqual(data["payload"]["message"], "测试错误消息")

    def test_build_error_frame_with_trace_id(self):
        """验证错误帧携带 trace_id。"""
        custom_id = uuid.uuid4()
        result = build_error_frame("测试", trace_id=custom_id)
        data = json.loads(result)
        self.assertEqual(data["trace_id"], str(custom_id))


class TestConstants(TestCase):
    """测试 protocol.constants 常量定义。"""

    def test_all_types_contains_expected_count(self):
        """验证 all_types() 返回当前定义的全部消息类型数量。"""
        # spec-29c (2026-07-19): 20 → 17 (removed AGENT_CONNECTED/AGENT_REGISTERED/ERROR after legacy /ws/agents/ deletion)
        # spec-42 (2026-07-20): 17 → 19 (added HELLO + HELLO_ACK for compression negotiation)
        # Phase 6.4 (2026-07-29): 19 → 20 (added TASK_FORCE_TERMINATE — not yet in MessageType)
        # P-048 (2026-07-29): 20 → 21 (added DEVICE_COMMAND for device-level recovery — not yet in MessageType)
        # 2026-07-31: 21 → 19 (TASK_FORCE_TERMINATE + DEVICE_COMMAND 尚未在 MessageType 中定义)
        # Task 2.1 (2026-08-08): 19 → 21 (added LLM_CALL + LLM_RESULT for WebSocket RPC)
        # S2 (2026-08-16): 21 → 22 (added DEVICE_COMMAND — device-level recovery command)
        self.assertEqual(len(MessageType.all_types()), 22)

    def test_agent_to_server_contains_expected_count(self):
        """验证上行消息类型数量与 constants 定义一致。"""
        # spec-42 (2026-07-20): 8 → 9 (added HELLO)
        # Task 2.1 (2026-08-08): 9 → 10 (added LLM_CALL)
        self.assertEqual(len(MessageType.agent_to_server_types()), 10)

    def test_server_to_agent_contains_expected_count(self):
        """验证下行消息类型数量与 constants 定义一致。"""
        # spec-29c (2026-07-19): 12 → 9 (removed AGENT_CONNECTED/AGENT_REGISTERED/ERROR; kept TASK_ASSIGN which is still sent by tasks/tasks.py + pipeline/tasks.py)
        # spec-42 (2026-07-20): 9 → 10 (added HELLO_ACK)
        # Phase 6.4 (2026-07-29): 10 → 11 (added TASK_FORCE_TERMINATE — not yet in MessageType)
        # P-048 (2026-07-29): 11 → 12 (added DEVICE_COMMAND — not yet in MessageType)
        # 2026-07-31: 12 → 10 (TASK_FORCE_TERMINATE + DEVICE_COMMAND 尚未在 MessageType 中定义)
        # Task 2.1 (2026-08-08): 10 → 11 (added LLM_RESULT)
        # S2 (2026-08-16): 11 → 12 (added DEVICE_COMMAND — server→agent direction)
        self.assertEqual(len(MessageType.server_to_agent_types()), 12)

    def test_no_direction_overlap(self):
        """验证上下行类型互斥。"""
        upstream = set(MessageType.agent_to_server_types())
        downstream = set(MessageType.server_to_agent_types())
        self.assertEqual(upstream & downstream, set())

    def test_directions_cover_all(self):
        """验证上下行合集等于全部类型。"""
        upstream = set(MessageType.agent_to_server_types())
        downstream = set(MessageType.server_to_agent_types())
        all_types = set(MessageType.all_types())
        self.assertEqual(upstream | downstream, all_types)

    def test_worker_frames_use_worker_prefix(self):
        """TD-426: 规范帧名是 worker.*，进程/模型叫 Worker 之后线协议跟上。"""
        self.assertEqual(MessageType.WORKER_REGISTER, "worker.register")
        self.assertEqual(MessageType.WORKER_HEARTBEAT, "worker.heartbeat")
        self.assertEqual(MessageType.WORKER_STATUS, "worker.status")
        # 规范名在全集里，旧名不在（旧名只走兼容别名，混进来会让计数失真）。
        self.assertIn(MessageType.WORKER_REGISTER, MessageType.all_types())
        self.assertNotIn("agent.register", MessageType.all_types())

    def test_legacy_agent_frames_map_to_worker(self):
        """TD-426: 旧客户端发的 agent.* 仍要能收 —— 别名表是唯一依据。"""
        self.assertEqual(
            MessageType.legacy_aliases(),
            {
                "agent.register": MessageType.WORKER_REGISTER,
                "agent.heartbeat": MessageType.WORKER_HEARTBEAT,
                "agent.status": MessageType.WORKER_STATUS,
            },
        )

    def test_serialize_frame_accepts_legacy_alias(self):
        """TD-426: 旧名送进 serialize_frame 要归一成规范名，而不是报「无效类型」。"""
        import json

        frame = json.loads(serialize_frame(msg_type="agent.heartbeat", payload={}))
        self.assertEqual(frame["type"], MessageType.WORKER_HEARTBEAT)

    def test_frame_schema_has_expected_structure(self):
        """验证帧 Schema 定义包含必填字段。"""
        self.assertIn("required", MESSAGE_FRAME_SCHEMA)
        required = set(MESSAGE_FRAME_SCHEMA["required"])
        self.assertEqual(
            required,
            {"trace_id", "type", "seq", "timestamp", "payload"},
        )
        self.assertFalse(MESSAGE_FRAME_SCHEMA["additionalProperties"])


@override_settings(CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}})
class TestWorkerConsumer(TestCase):
    """测试 WorkerConsumer WebSocket 连接行为。"""

    async def test_connect_receives_status_frame(self):
        """验证连接成功后收到 AGENT_STATUS 确认帧。"""
        communicator = WebsocketCommunicator(WorkerConsumer.as_asgi(), TEST_WS_PATH)
        communicator.scope['agent'] = MagicMock(agent_id='test-agent-mock')
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        response = await communicator.receive_from()
        data = json.loads(response)
        self.assertEqual(data["type"], MessageType.WORKER_STATUS)
        self.assertEqual(data["payload"]["status"], "connected")

        await communicator.disconnect()

    async def test_agent_register(self):
        """验证 agent.register 消息被正确处理并返回注册确认。"""
        communicator = WebsocketCommunicator(WorkerConsumer.as_asgi(), TEST_WS_PATH)
        communicator.scope['agent'] = MagicMock(agent_id='test-agent-mock')
        await communicator.connect()
        await communicator.receive_from()

        register_frame = serialize_frame(
            msg_type=MessageType.WORKER_REGISTER,
            payload={"agent_id": "test-agent-001"},
        )
        await communicator.send_to(text_data=register_frame)

        response = await communicator.receive_from()
        data = json.loads(response)
        self.assertEqual(data["type"], MessageType.WORKER_STATUS)
        self.assertEqual(data["payload"]["status"], "registered")
        self.assertEqual(data["payload"]["agent_id"], "test-agent-001")

        await communicator.disconnect()

    async def test_agent_heartbeat(self):
        """验证 agent.heartbeat 消息被正确处理并返回 ACK。"""
        communicator = WebsocketCommunicator(WorkerConsumer.as_asgi(), TEST_WS_PATH)
        communicator.scope['agent'] = MagicMock(agent_id='test-agent-mock')
        await communicator.connect()
        await communicator.receive_from()

        heartbeat_frame = serialize_frame(msg_type=MessageType.WORKER_HEARTBEAT)
        await communicator.send_to(text_data=heartbeat_frame)

        response = await communicator.receive_from()
        data = json.loads(response)
        self.assertEqual(data["type"], MessageType.EVENT_ACK)
        self.assertEqual(data["payload"]["ack_type"], MessageType.WORKER_HEARTBEAT)

        await communicator.disconnect()

    async def test_unknown_message_type(self):
        """验证未知消息类型返回错误帧（_handle_unknown 走不到因为 Schema 会先拒绝）。
        改为测试非法 JSON 返回错误帧。"""
        communicator = WebsocketCommunicator(WorkerConsumer.as_asgi(), TEST_WS_PATH)
        communicator.scope['agent'] = MagicMock(agent_id='test-agent-mock')
        await communicator.connect()
        await communicator.receive_from()

        await communicator.send_to(text_data="not valid json {{{")

        response = await communicator.receive_from()
        data = json.loads(response)
        self.assertEqual(data["type"], MessageType.WORKER_STATUS)
        self.assertEqual(data["payload"]["status"], "error")

        await communicator.disconnect()

    async def test_task_progress_stub(self):
        """验证 task.progress stub handler 不回送帧（只打 log）。"""
        communicator = WebsocketCommunicator(WorkerConsumer.as_asgi(), TEST_WS_PATH)
        communicator.scope['agent'] = MagicMock(agent_id='test-agent-mock')
        await communicator.connect()
        await communicator.receive_from()

        progress_frame = serialize_frame(
            msg_type=MessageType.TASK_PROGRESS,
            payload={"task_id": "task-001", "percent": 50},
        )
        await communicator.send_to(text_data=progress_frame)

        await communicator.disconnect()

    async def test_screenshot_frame_stub(self):
        """验证 screenshot.frame stub handler 处理正常。"""
        communicator = WebsocketCommunicator(WorkerConsumer.as_asgi(), TEST_WS_PATH)
        communicator.scope['agent'] = MagicMock(agent_id='test-agent-mock')
        await communicator.connect()
        await communicator.receive_from()

        screenshot_frame = serialize_frame(
            msg_type=MessageType.SCREENSHOT_FRAME,
            payload={"image": "base64...", "width": 1920, "height": 1080},
        )
        await communicator.send_to(text_data=screenshot_frame)

        await communicator.disconnect()

    async def test_device_action_result_stub(self):
        """验证 device.action_result stub handler 处理正常。"""
        communicator = WebsocketCommunicator(WorkerConsumer.as_asgi(), TEST_WS_PATH)
        communicator.scope['agent'] = MagicMock(agent_id='test-agent-mock')
        await communicator.connect()
        await communicator.receive_from()

        action_frame = serialize_frame(
            msg_type=MessageType.DEVICE_ACTION_RESULT,
            payload={"action": "click", "success": True, "x": 100, "y": 200},
        )
        await communicator.send_to(text_data=action_frame)

        await communicator.disconnect()

    async def test_event_alert_stub(self):
        """验证 event.alert stub handler 处理正常。"""
        communicator = WebsocketCommunicator(WorkerConsumer.as_asgi(), TEST_WS_PATH)
        communicator.scope['agent'] = MagicMock(agent_id='test-agent-mock')
        await communicator.connect()
        await communicator.receive_from()

        alert_frame = serialize_frame(
            msg_type=MessageType.EVENT_ALERT,
            payload={"alert_type": "cpu_high", "value": 95},
        )
        await communicator.send_to(text_data=alert_frame)

        await communicator.disconnect()

    async def test_task_result_stub(self):
        """验证 task.result stub handler 处理正常。"""
        communicator = WebsocketCommunicator(WorkerConsumer.as_asgi(), TEST_WS_PATH)
        communicator.scope['agent'] = MagicMock(agent_id='test-agent-mock')
        await communicator.connect()
        await communicator.receive_from()

        result_frame = serialize_frame(
            msg_type=MessageType.TASK_RESULT,
            payload={"task_id": "task-001", "status": "completed", "output": "done"},
        )
        await communicator.send_to(text_data=result_frame)

        await communicator.disconnect()


@override_settings(CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}})
class TestFrontendConsumer(TestCase):
    """H25 fix: 验证 FrontendConsumer 向前端广播使用 `payload` 字段。"""

    def _patch_auth(self):
        """Bypass JWT verification for unit tests."""
        async def _mock_verify(self, token):
            return MagicMock(is_authenticated=True)

        FrontendConsumer._verify_access_token = _mock_verify

    async def test_connect_welcome_uses_payload(self):
        """验证连接成功后返回的消息使用 `payload` 而非 `data`。"""
        communicator = WebsocketCommunicator(FrontendConsumer.as_asgi(), "/ws/dashboard/")
        communicator.scope['subprotocols'] = []
        communicator.scope['query_string'] = b'token=dummy'
        self._patch_auth()
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        response = await communicator.receive_from()
        data = json.loads(response)
        self.assertEqual(data["type"], "connected")
        self.assertIn("payload", data)
        self.assertNotIn("data", data)
        self.assertEqual(data["payload"]["status"], "ok")

        await communicator.disconnect()

    async def test_ping_replies_pong(self):
        """验证 /ws/dashboard 对前端心跳 ping 返回 pong (L10)。

        前端 WsClient 每 30s 发 `{type:'ping'}`，连续 2 次未收到 pong 会
        主动断开重连（半开检测）。后端必须应答 pong，否则产生重连循环。
        """
        communicator = WebsocketCommunicator(FrontendConsumer.as_asgi(), "/ws/dashboard/")
        communicator.scope['subprotocols'] = []
        communicator.scope['query_string'] = b'token=dummy'
        self._patch_auth()
        await communicator.connect()
        await communicator.receive_from()  # consume the "connected" welcome

        await communicator.send_json_to({"type": "ping", "payload": {}})
        response = await communicator.receive_from(timeout=3)
        data = json.loads(response)
        self.assertEqual(data["type"], "pong")

        await communicator.disconnect()

    async def test_broadcast_agent_heartbeat_uses_payload(self):
        """验证 agent_heartbeat 广播使用 `payload` 字段。"""
        communicator = WebsocketCommunicator(FrontendConsumer.as_asgi(), "/ws/dashboard/")
        communicator.scope['subprotocols'] = []
        communicator.scope['query_string'] = b'token=dummy'
        self._patch_auth()
        await communicator.connect()
        await communicator.receive_from()

        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            "dashboard",
            {
                "type": "agent_heartbeat",
                "payload": {"agent_id": "agent-001", "stats": {"cpu": 10}},
            },
        )

        response = await communicator.receive_from()
        data = json.loads(response)
        self.assertEqual(data["type"], "agent_heartbeat")
        self.assertIn("payload", data)
        self.assertNotIn("data", data)
        self.assertEqual(data["payload"]["agent_id"], "agent-001")

        await communicator.disconnect()

    async def test_broadcast_canonical_payload(self):
        """Verify FrontendConsumer forwards canonical `payload` events as-is.

        spec-29a #31: legacy `data` fallback removed. Backend senders must
        wrap event data under the `payload` key (per protocol.constants
        DASHBOARD_GROUP contract). This test replaces the old legacy-data
        fallback test.
        """
        communicator = WebsocketCommunicator(FrontendConsumer.as_asgi(), "/ws/dashboard/")
        communicator.scope['subprotocols'] = []
        communicator.scope['query_string'] = b'token=dummy'
        self._patch_auth()
        await communicator.connect()
        await communicator.receive_from()

        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            "dashboard",
            {
                "type": "agent_status",
                "payload": {"agent_id": "agent-002", "status": "online"},
            },
        )

        response = await communicator.receive_from()
        data = json.loads(response)
        self.assertEqual(data["type"], "agent_status")
        self.assertIn("payload", data)
        self.assertEqual(data["payload"]["agent_id"], "agent-002")

        await communicator.disconnect()
