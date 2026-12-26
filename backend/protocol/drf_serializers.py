"""消息帧的 DRF 校验器与 REST 序列化器（``protocol.serializers`` 的 DRF 半边）。

为什么单独一个模块：``protocol.serializers`` 在 ASGI 启动路径上
（``config.asgi`` → ``protocol.routing`` → ``protocol.consumers``），而
``rest_framework.serializers`` 一导入就要 250ms 上下（fields / validators /
tenacity / pygments …）。拆分后 ``protocol.serializers`` 的导入不再碰 DRF，
只有**真的在校验一帧**（``deserialize_frame`` / ``validate_payload``）或
**REST 视图要序列化器**时才走到这里。对外 API 不变：仍从
``protocol.serializers`` 拿 ``WorkerRegisterPayloadSerializer`` 等名字。
"""

from rest_framework import serializers

from protocol.constants import MessageType
from protocol.models import MessageFrameLog, WorkerSession


class MessageFrameSerializer(serializers.Serializer):
    """消息帧 DRF 序列化器，用于对消息帧结构进行 Schema 校验。"""

    trace_id = serializers.UUIDField(format="hex_verbose")
    type = serializers.ChoiceField(choices=MessageType.all_types())
    seq = serializers.IntegerField(min_value=1)
    timestamp = serializers.DateTimeField()
    payload = serializers.DictField(default=dict)
    sent_at = serializers.FloatField(required=False, allow_null=True)

    def validate(self, attrs):
        """额外 Schema 校验：禁止附加字段，字段类型必须匹配。"""
        allowed_fields = set(self.fields.keys())
        received_fields = set(self.initial_data.keys())
        extra_fields = received_fields - allowed_fields
        if extra_fields:
            raise serializers.ValidationError(
                {"_schema": f"不允许的附加字段: {', '.join(sorted(extra_fields))}"}
            )
        if not isinstance(attrs.get("payload"), dict):
            raise serializers.ValidationError({"payload": "payload 必须为 object 类型"})
        return attrs


class WorkerRegisterPayloadSerializer(serializers.Serializer):
    """Worker 注册消息负载校验器，校验 agent_id、能力声明、资源配额等字段。"""

    agent_id = serializers.CharField(max_length=64)
    hostname = serializers.CharField(max_length=255, required=False, default="")
    ip_address = serializers.IPAddressField(required=False, allow_null=True)
    os_info = serializers.CharField(max_length=255, required=False, default="")
    version = serializers.CharField(max_length=32, required=False, default="")
    capabilities = serializers.DictField(required=False, default=dict)
    resource_quota = serializers.DictField(required=False, default=dict)


class WorkerHeartbeatPayloadSerializer(serializers.Serializer):
    """Worker 心跳消息负载校验器，校验资源统计字段。"""

    agent_id = serializers.CharField(max_length=64, required=False)
    resource_stats = serializers.DictField(required=False, default=dict)
    status = serializers.ChoiceField(
        choices=["idle", "busy", "online"],
        required=False,
        default="idle",
    )


class TaskDispatchPayloadSerializer(serializers.Serializer):
    """任务分发消息负载校验器，校验执行ID、管道定义、选项等字段。"""

    execution_id = serializers.CharField(max_length=64)
    task_id = serializers.CharField(max_length=64)
    pipeline = serializers.ListField(child=serializers.DictField())
    options = serializers.DictField(required=False, default=dict)
    game_account = serializers.DictField(required=False, default=dict)
    device_constraints = serializers.DictField(required=False, default=dict)
    game_account_id = serializers.IntegerField(allow_null=True, required=False)
    game_account_name = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    resource_pack = serializers.JSONField(allow_null=True, required=False)


class TaskProgressPayloadSerializer(serializers.Serializer):
    """任务进度消息负载校验器，校验步骤序号、状态、耗时等字段。"""

    execution_id = serializers.CharField(max_length=64)
    step_index = serializers.IntegerField(min_value=0)
    status = serializers.ChoiceField(
        choices=["pending", "running", "success", "failed", "skipped"],
    )
    screenshot = serializers.CharField(required=False, allow_null=True)
    duration_ms = serializers.IntegerField(min_value=0, required=False)
    message = serializers.CharField(required=False, default="")


class TaskResultPayloadSerializer(serializers.Serializer):
    """任务结果消息负载校验器，校验最终状态、完成步骤数、错误详情等字段。"""

    execution_id = serializers.CharField(max_length=64)
    status = serializers.ChoiceField(choices=["completed", "failed", "cancelled"])
    steps_completed = serializers.IntegerField(min_value=0)
    total_steps = serializers.IntegerField(min_value=1)
    error = serializers.DictField(required=False)
    result_data = serializers.DictField(required=False, default=dict)
    duration_ms = serializers.IntegerField(min_value=0, required=False)


class TaskCancelPayloadSerializer(serializers.Serializer):
    """任务取消消息负载校验器，校验执行ID、取消原因等字段。"""

    execution_id = serializers.CharField(max_length=64)
    reason = serializers.CharField(required=False, default="")
    force = serializers.BooleanField(required=False, default=False)


PAYLOAD_SERIALIZERS = {
    MessageType.WORKER_REGISTER: WorkerRegisterPayloadSerializer,
    MessageType.WORKER_HEARTBEAT: WorkerHeartbeatPayloadSerializer,
    MessageType.TASK_DISPATCH: TaskDispatchPayloadSerializer,
    MessageType.TASK_PROGRESS: TaskProgressPayloadSerializer,
    MessageType.TASK_RESULT: TaskResultPayloadSerializer,
    MessageType.TASK_CANCEL: TaskCancelPayloadSerializer,
}


class WorkerSessionSerializer(serializers.ModelSerializer):
    """Agent 会话详情序列化器。"""

    class Meta:
        model = WorkerSession
        fields = [
            'id', 'agent_id', 'name', 'hostname', 'ip_address',
            'capabilities', 'resource_quota', 'status',
            'last_heartbeat', 'cpu_usage', 'memory_usage', 'screenshot_fps',
            'connected_at', 'disconnected_at', 'created_at', 'updated_at',
        ]
        read_only_fields = ['agent_id', 'connected_at']


class WorkerSessionListSerializer(serializers.ModelSerializer):
    """Agent 会话列表序列化器（轻量版）。"""

    class Meta:
        model = WorkerSession
        fields = [
            'id', 'agent_id', 'name', 'hostname', 'status',
            'last_heartbeat', 'cpu_usage', 'memory_usage', 'connected_at',
        ]


class MessageFrameLogSerializer(serializers.ModelSerializer):
    """消息帧日志序列化器。"""

    agent_name = serializers.CharField(source='agent_session.name', read_only=True, default='')

    class Meta:
        model = MessageFrameLog
        fields = [
            'id', 'trace_id', 'message_type', 'direction',
            'payload', 'agent_session', 'agent_name', 'created_at',
        ]
