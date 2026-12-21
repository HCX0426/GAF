from drf_spectacular.utils import OpenApiTypes, extend_schema_field
from rest_framework import serializers

from debug.models import CrashReport, DebugLogArchive, LLMAnalysisResult


class CrashReportSerializer(serializers.ModelSerializer):
    """崩溃报告序列化器，映射前端字段名到后端模型字段。"""

    service_name = serializers.CharField(source='component', required=False, allow_blank=True)
    error_message = serializers.SerializerMethodField()
    platform = serializers.SerializerMethodField()
    version = serializers.SerializerMethodField()

    class Meta:
        model = CrashReport
        fields = [
            'id', 'service_name', 'component', 'error_type', 'error_message',
            'stack_trace', 'system_info', 'platform', 'version',
            'resolved', 'created_at',
        ]
        read_only_fields = ['id', 'created_at']
        # TD-084: the model's `component` CharField has no blank=True, so
        # ModelSerializer auto-generates it as required. When a client POSTs
        # only `service_name` (the alias with source='component'), `component`
        # validation fails before create() can map the alias. Marking
        # component not-required here lets create() apply the alias mapping.
        extra_kwargs = {'component': {'required': False}}

    @extend_schema_field(OpenApiTypes.STR)
    def get_error_message(self, obj: CrashReport):
        return obj.system_info.get('error_message', '') if obj.system_info else ''

    @extend_schema_field(OpenApiTypes.STR)
    def get_platform(self, obj: CrashReport):
        return obj.system_info.get('platform', '') if obj.system_info else ''

    @extend_schema_field(OpenApiTypes.STR)
    def get_version(self, obj: CrashReport):
        return obj.system_info.get('version', '') if obj.system_info else ''

    def create(self, validated_data):
        service_name = validated_data.pop('service_name', None)
        if service_name is not None:
            validated_data.setdefault('component', service_name)
        return super().create(validated_data)


class DebugLogArchiveSerializer(serializers.ModelSerializer):
    """调试日志归档序列化器，包含全部字段。"""

    class Meta:
        model = DebugLogArchive
        fields = [
            'id', 'zip_file_path', 'uploaded_at', 'analysis_status',
            'skill', 'uploaded_by',
        ]
        read_only_fields = ['id', 'uploaded_at', 'uploaded_by']


class LLMAnalysisResultSerializer(serializers.ModelSerializer):
    """LLM 分析结果序列化器，包含全部字段。"""

    class Meta:
        model = LLMAnalysisResult
        fields = [
            'id', 'log_archive', 'skill', 'result_data', 'suggestions',
            'review_status', 'confidence', 'model_name', 'created_at',
        ]
        read_only_fields = ['id', 'created_at']


class AnalyzeSerializer(serializers.Serializer):
    """分析请求序列化器，指定使用的 Skill。"""

    skill_id = serializers.IntegerField()
