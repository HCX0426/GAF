from django.conf import settings
from django.db import models


class DebugLogArchive(models.Model):
    """调试日志归档模型，存储上传的调试日志压缩包及其分析状态。"""

    class AnalysisStatus(models.TextChoices):
        PENDING = 'pending', 'Pending'
        ANALYZING = 'analyzing', 'Analyzing'
        COMPLETED = 'completed', 'Completed'

    zip_file_path = models.CharField(
        max_length=512,
        verbose_name='压缩包路径',
    )
    uploaded_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='上传时间',
    )
    analysis_status = models.CharField(
        max_length=20,
        choices=AnalysisStatus.choices,
        default=AnalysisStatus.PENDING,
        verbose_name='分析状态',
    )
    skill = models.ForeignKey(
        'skills.SkillDefinition',
        on_delete=models.SET_NULL,
        null=True,
        related_name='log_archives',
        verbose_name='关联 Skill',
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='debug_log_archives',
        verbose_name='上传者',
    )

    class Meta:
        db_table = 'debug_debuglogarchive'
        ordering = ['-uploaded_at']
        verbose_name = '调试日志归档'
        verbose_name_plural = '调试日志归档'

    def __str__(self):
        return f'日志归档 {self.pk} ({self.get_analysis_status_display()})'


class LLMAnalysisResult(models.Model):
    """LLM 分析结果模型，存储对调试日志的 LLM 分析输出与审核状态。"""

    class ReviewStatus(models.TextChoices):
        PENDING = 'pending', 'Pending'
        ADOPTED = 'adopted', 'Adopted'
        IGNORED = 'ignored', 'Ignored'
        INVESTIGATING = 'investigating', 'Needs Investigation'

    log_archive = models.ForeignKey(
        DebugLogArchive,
        on_delete=models.CASCADE,
        related_name='analysis_results',
        verbose_name='关联日志归档',
    )
    skill = models.ForeignKey(
        'skills.SkillDefinition',
        on_delete=models.SET_NULL,
        null=True,
        related_name='analysis_results',
        verbose_name='关联 Skill',
    )
    result_data = models.JSONField(
        default=dict,
        verbose_name='分析结果数据',
    )
    suggestions = models.JSONField(
        default=list,
        verbose_name='建议列表',
    )
    review_status = models.CharField(
        max_length=20,
        choices=ReviewStatus.choices,
        default=ReviewStatus.PENDING,
        verbose_name='审核状态',
    )
    confidence = models.FloatField(
        null=True,
        blank=True,
        verbose_name='置信度',
    )
    model_name = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='模型名称',
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='创建时间',
    )

    class Meta:
        db_table = 'debug_llmanalysisresult'
        ordering = ['-created_at']
        verbose_name = 'LLM 分析结果'
        verbose_name_plural = 'LLM 分析结果'

    def __str__(self):
        return f'分析结果 {self.pk} ({self.get_review_status_display()})'


class BackupRecord(models.Model):
    """备份记录模型，记录系统生成的数据备份文件信息。"""

    file_path = models.CharField(
        max_length=512,
        verbose_name='文件路径',
    )
    size_bytes = models.IntegerField(
        verbose_name='文件大小(字节)',
    )
    includes = models.JSONField(
        default=dict,
        verbose_name='包含内容',
    )
    is_auto = models.BooleanField(
        default=False,
        verbose_name='是否自动备份',
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='创建时间',
    )

    class Meta:
        db_table = 'debug_backuprecord'
        ordering = ['-created_at']
        verbose_name = '备份记录'
        verbose_name_plural = '备份记录'

    def __str__(self):
        return f'备份 {self.pk} ({self.created_at.strftime("%Y-%m-%d %H:%M")})'


class CrashReport(models.Model):
    """崩溃报告模型，记录系统各组件的崩溃信息和堆栈跟踪。"""

    component = models.CharField(
        max_length=100,
        verbose_name='组件名称',
    )
    error_type = models.CharField(
        max_length=100,
        verbose_name='错误类型',
    )
    stack_trace = models.TextField(
        verbose_name='堆栈跟踪',
    )
    system_info = models.JSONField(
        default=dict,
        verbose_name='系统信息',
    )
    resolved = models.BooleanField(
        default=False,
        verbose_name='是否已解决',
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='创建时间',
    )

    class Meta:
        db_table = 'debug_crashreport'
        ordering = ['-created_at']
        verbose_name = '崩溃报告'
        verbose_name_plural = '崩溃报告'

    def __str__(self):
        return f'{self.component} - {self.error_type}'
