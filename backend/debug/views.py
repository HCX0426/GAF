import logging

from gaf_core.audit_constants import AuditAction, AuditResourceType
from gaf_core.mixins import AuditMixin, audit_action, build_diff_details
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.permissions import RoleBasedPermission
from debug.models import CrashReport, DebugLogArchive, LLMAnalysisResult
from debug.serializers import (
    AnalyzeSerializer,
    CrashReportSerializer,
    DebugLogArchiveSerializer,
    LLMAnalysisResultSerializer,
)
from skills.models import SkillDefinition

logger = logging.getLogger(__name__)


class CrashReportViewSet(AuditMixin, viewsets.ModelViewSet):
    """崩溃报告视图集，支持查看、创建和标记已解决。"""

    queryset = CrashReport.objects.all().order_by('-created_at')
    serializer_class = CrashReportSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = 'view'
    filterset_fields = ['component', 'error_type', 'resolved']
    search_fields = ['component', 'error_type', 'stack_trace']
    audit_resource_type = AuditResourceType.CRASH_REPORT

    def get_permissions(self):
        if self.action in ('create', 'update', 'partial_update', 'destroy'):
            self.required_permission = 'manage'
        else:
            self.required_permission = 'view'
        return super().get_permissions()

    def _build_audit_details(self, action, instance, *, old_instance=None):
        """Build before/after diff for audit log.

        ``stack_trace`` may embed internal paths / env values; treat as
        sensitive. ``system_info`` JSON may include host/OS/version info
        that is not secret but not useful for audit diff — also redact.
        """
        snapshot_keys = ("component", "error_type", "resolved")
        sensitive = {"stack_trace", "system_info"}
        if action == AuditAction.CREATE:
            return build_diff_details(
                before=None,
                after={k: getattr(instance, k, None) for k in snapshot_keys},
                sensitive_extra=sensitive,
            )
        if action == AuditAction.UPDATE and old_instance is not None:
            return build_diff_details(
                before={k: getattr(old_instance, k, None) for k in snapshot_keys},
                after={k: getattr(instance, k, None) for k in snapshot_keys},
                sensitive_extra=sensitive,
            )
        if action == AuditAction.DELETE:
            return build_diff_details(
                before={k: getattr(instance, k, None) for k in snapshot_keys},
                after=None,
                sensitive_extra=sensitive,
            )
        return {}


class DebugLogArchiveViewSet(AuditMixin, viewsets.ModelViewSet):
    """调试日志归档视图集，create 使用 multipart 上传。"""

    queryset = DebugLogArchive.objects.all()
    serializer_class = DebugLogArchiveSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = 'debug'
    filterset_fields = ['analysis_status', 'skill']
    search_fields = ['zip_file_path']
    audit_resource_type = AuditResourceType.DEBUG_LOG_ARCHIVE

    def perform_create(self, serializer):
        """创建日志归档时自动设置上传者。"""
        serializer.save(uploaded_by=self.request.user)
        if self.audit_log_create:
            self._log_audit(AuditAction.CREATE, serializer.instance)

    def _build_audit_details(self, action, instance, *, old_instance=None):
        """Build before/after diff for audit log.

        ``zip_file_path`` may include absolute filesystem paths / host
        names; treat as sensitive. ``analysis_status`` and ``skill`` are
        safe metadata to record in the diff.
        """
        snapshot_keys = ("analysis_status",)
        sensitive = {"zip_file_path", "file_path"}
        if action == AuditAction.CREATE:
            return build_diff_details(
                before=None,
                after={
                    **{k: getattr(instance, k, None) for k in snapshot_keys},
                    "skill_id": getattr(instance, "skill_id", None),
                },
                sensitive_extra=sensitive,
            )
        if action == AuditAction.UPDATE and old_instance is not None:
            return build_diff_details(
                before={
                    **{k: getattr(old_instance, k, None) for k in snapshot_keys},
                    "skill_id": getattr(old_instance, "skill_id", None),
                },
                after={
                    **{k: getattr(instance, k, None) for k in snapshot_keys},
                    "skill_id": getattr(instance, "skill_id", None),
                },
                sensitive_extra=sensitive,
            )
        if action == AuditAction.DELETE:
            return build_diff_details(
                before={
                    **{k: getattr(instance, k, None) for k in snapshot_keys},
                    "skill_id": getattr(instance, "skill_id", None),
                },
                after=None,
                sensitive_extra=sensitive,
            )
        return {}

    @action(detail=True, methods=['post'], url_path='analyze')
    @audit_action(AuditAction.EXECUTE, AuditResourceType.DEBUG_LOG_ARCHIVE)
    def analyze(self, request, pk=None):
        """对指定日志归档发起 LLM 分析，异步触发 Celery 任务。"""
        log_archive = self.get_object()
        serializer = AnalyzeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        skill_id = serializer.validated_data['skill_id']
        try:
            skill = SkillDefinition.objects.get(pk=skill_id)
        except SkillDefinition.DoesNotExist:
            return Response(
                {'detail': f'Skill {skill_id} 不存在'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if log_archive.analysis_status == DebugLogArchive.AnalysisStatus.ANALYZING:
            return Response(
                {'detail': '该日志正在分析中，请勿重复提交'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        log_archive.analysis_status = DebugLogArchive.AnalysisStatus.ANALYZING
        log_archive.skill = skill
        log_archive.save(update_fields=['analysis_status', 'skill'])

        analysis_result = LLMAnalysisResult.objects.create(
            log_archive=log_archive,
            skill=skill,
            result_data={},
            suggestions=[],
            review_status=LLMAnalysisResult.ReviewStatus.PENDING,
            model_name='',
        )

        from debug.tasks import analyze_log_archive
        analyze_log_archive.delay(
            analysis_result_id=analysis_result.id,
            user_id=request.user.id,
        )

        return Response(
            LLMAnalysisResultSerializer(analysis_result).data,
            status=status.HTTP_201_CREATED,
        )


class LLMAnalysisResultViewSet(viewsets.ReadOnlyModelViewSet):
    """LLM 分析结果只读视图集，支持审核操作。"""

    queryset = LLMAnalysisResult.objects.all()
    serializer_class = LLMAnalysisResultSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = 'debug'
    filterset_fields = ['log_archive', 'skill', 'review_status']

    @action(detail=True, methods=['put'], url_path='review')
    def review(self, request, pk=None):
        """审核分析结果，更新审核状态。"""
        result = self.get_object()
        review_status = request.data.get('review_status')
        valid_statuses = [s.value for s in LLMAnalysisResult.ReviewStatus]
        if review_status not in valid_statuses:
            return Response(
                {'detail': f'无效的审核状态，可选值: {valid_statuses}'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        result.review_status = review_status
        result.save(update_fields=['review_status'])
        return Response(
            LLMAnalysisResultSerializer(result).data,
            status=status.HTTP_200_OK,
        )
