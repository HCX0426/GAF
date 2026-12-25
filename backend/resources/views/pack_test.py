"""ResourcePackViewSet 的 test 动作：用包内模板在目标图上试跑匹配。"""

from gaf_core.audit_constants import AuditAction, AuditResourceType
from gaf_core.mixins import audit_action
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response


class PackTestMixin:
    @action(detail=True, methods=['post'], url_path='test')
    @audit_action(AuditAction.EXECUTE, AuditResourceType.RESOURCE_PACK)
    def test(self, request, pk=None):
        """直接测试资源包: 在指定窗口上运行资源包关联的某个任务.

        ``POST /api/v2/resource-packs/{pk}/test/``

        Body:
            - ``task_id`` (int, required): 要运行的 Task ID
            - ``device_id`` (int, optional): 目标窗口 Device ID.
                省略时由 execute_task 从 task.device_mappings 取默认.
            - ``game_account_id`` (int, optional): 游戏账号 ID.
                省略时自动创建默认账号绑定此资源包.

        效果等价于 ``POST /api/v2/tasks/{task_id}/execute/`` 传入
        ``resource_pack_id``, 但更直观 — 用户从资源包出发, 更符合
        「已登录, 直接测试资源包」的心智模型.
        """
        from tasks.serializers import TaskExecuteSerializer
        from tasks.services import TaskBindingError, execute_task

        resource_pack = self.get_object()
        serializer = TaskExecuteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        task_id = serializer.validated_data.get('task_id')
        if not task_id:
            return Response(
                {'detail': 'task_id 是必填字段'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from tasks.models import Task
        try:
            task = Task.objects.get(pk=task_id)
        except Task.DoesNotExist:
            return Response(
                {'detail': f'Task {task_id} 不存在'},
                status=status.HTTP_404_NOT_FOUND,
            )

        device_id = serializer.validated_data.get('device_id')
        game_account_id = serializer.validated_data.get('game_account_id')

        try:
            execution = execute_task(
                task,
                agent_id=serializer.validated_data.get('agent_id'),
                user=request.user,
                device_id=device_id,
                game_account_id=game_account_id,
                resource_pack_id=resource_pack.id,
            )
        except TaskBindingError as exc:
            return Response(
                {'detail': exc.message},
                status=exc.status_code,
            )

        from tasks.serializers import TaskExecutionSerializer
        return Response(
            TaskExecutionSerializer(execution).data,
            status=status.HTTP_201_CREATED,
        )
