from django.contrib import admin

from .models import BackupRecord, CrashReport, DebugLogArchive, LLMAnalysisResult


@admin.register(DebugLogArchive)
class DebugLogArchiveAdmin(admin.ModelAdmin):
    """调试日志归档管理后台配置。"""

    list_display = ('id', 'zip_file_path', 'analysis_status', 'skill', 'uploaded_by', 'uploaded_at')
    list_filter = ('analysis_status',)
    search_fields = ('zip_file_path',)
    readonly_fields = ('uploaded_at',)


@admin.register(LLMAnalysisResult)
class LLMAnalysisResultAdmin(admin.ModelAdmin):
    """LLM 分析结果管理后台配置。"""

    list_display = ('id', 'log_archive', 'review_status', 'confidence', 'model_name', 'created_at')
    list_filter = ('review_status',)
    search_fields = ('model_name',)
    readonly_fields = ('created_at',)


@admin.register(BackupRecord)
class BackupRecordAdmin(admin.ModelAdmin):
    """备份记录管理后台配置。"""

    list_display = ('id', 'file_path', 'size_bytes', 'is_auto', 'created_at')
    list_filter = ('is_auto',)
    search_fields = ('file_path',)
    readonly_fields = ('created_at',)


@admin.register(CrashReport)
class CrashReportAdmin(admin.ModelAdmin):
    """崩溃报告管理后台配置。"""

    list_display = ('id', 'component', 'error_type', 'resolved', 'created_at')
    list_filter = ('component', 'error_type', 'resolved')
    search_fields = ('component', 'error_type', 'stack_trace')
    readonly_fields = ('created_at',)
