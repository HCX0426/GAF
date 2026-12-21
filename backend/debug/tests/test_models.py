"""Tests for debug.models (model layer, DB-backed).

Models under test: DebugLogArchive, LLMAnalysisResult, BackupRecord,
CrashReport.
"""

from django.test import TestCase

from accounts.models import User
from debug.models import (
    BackupRecord,
    CrashReport,
    DebugLogArchive,
    LLMAnalysisResult,
)
from skills.models import SkillDefinition


def _make_skill(name='Test Skill', version='1.0'):
    return SkillDefinition.objects.create(
        name=name, yaml_content='key: value', version=version,
    )


class DebugLogArchiveModelTests(TestCase):
    """DebugLogArchive model: creation, defaults, choices, __str__, FK."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='debug_user', password='Pass123!',
        )

    def test_create_with_defaults(self):
        archive = DebugLogArchive.objects.create(zip_file_path='/tmp/log.zip')
        self.assertEqual(
            archive.analysis_status, DebugLogArchive.AnalysisStatus.PENDING,
        )
        self.assertIsNone(archive.skill)
        self.assertIsNone(archive.uploaded_by)
        self.assertIsNotNone(archive.uploaded_at)

    def test_str_representation(self):
        archive = DebugLogArchive.objects.create(
            zip_file_path='/tmp/log.zip',
            analysis_status=DebugLogArchive.AnalysisStatus.ANALYZING,
        )
        s = str(archive)
        self.assertIn(str(archive.pk), s)
        self.assertIn('Analyzing', s)

    def test_skill_fk_set_null_on_delete(self):
        skill = _make_skill()
        archive = DebugLogArchive.objects.create(
            zip_file_path='/tmp/log.zip', skill=skill,
        )
        skill.delete()
        archive.refresh_from_db()
        self.assertIsNone(archive.skill)

    def test_uploaded_by_fk_set_null_on_delete(self):
        archive = DebugLogArchive.objects.create(
            zip_file_path='/tmp/log.zip', uploaded_by=self.user,
        )
        self.user.delete()
        archive.refresh_from_db()
        self.assertIsNone(archive.uploaded_by)


class LLMAnalysisResultModelTests(TestCase):
    """LLMAnalysisResult model: creation, defaults, choices, __str__, FK cascade."""

    def setUp(self):
        self.archive = DebugLogArchive.objects.create(zip_file_path='/tmp/log.zip')

    def test_create_with_defaults(self):
        result = LLMAnalysisResult.objects.create(log_archive=self.archive)
        self.assertEqual(result.review_status, LLMAnalysisResult.ReviewStatus.PENDING)
        self.assertEqual(result.result_data, {})
        self.assertEqual(result.suggestions, [])
        self.assertIsNone(result.confidence)
        self.assertEqual(result.model_name, '')

    def test_str_representation(self):
        result = LLMAnalysisResult.objects.create(
            log_archive=self.archive,
            review_status=LLMAnalysisResult.ReviewStatus.ADOPTED,
        )
        s = str(result)
        self.assertIn(str(result.pk), s)
        self.assertIn('Adopted', s)

    def test_cascade_delete_archive_deletes_results(self):
        result = LLMAnalysisResult.objects.create(log_archive=self.archive)
        result_id = result.id
        self.archive.delete()
        self.assertFalse(LLMAnalysisResult.objects.filter(id=result_id).exists())


class BackupRecordModelTests(TestCase):
    """BackupRecord model: creation, defaults, __str__."""

    def test_create_with_defaults(self):
        rec = BackupRecord.objects.create(
            file_path='/tmp/backup.zip', size_bytes=1024,
        )
        self.assertFalse(rec.is_auto)
        self.assertEqual(rec.includes, {})
        self.assertIsNotNone(rec.created_at)

    def test_str_representation(self):
        rec = BackupRecord.objects.create(
            file_path='/tmp/backup.zip', size_bytes=2048,
        )
        s = str(rec)
        self.assertIn(str(rec.pk), s)


class CrashReportModelTests(TestCase):
    """CrashReport model: creation, defaults, __str__."""

    def test_create_with_defaults(self):
        crash = CrashReport.objects.create(
            component='agent', error_type='RuntimeError', stack_trace='trace...',
        )
        self.assertFalse(crash.resolved)
        self.assertEqual(crash.system_info, {})
        self.assertIsNotNone(crash.created_at)

    def test_str_representation(self):
        crash = CrashReport.objects.create(
            component='backend', error_type='ValueError', stack_trace='trace',
        )
        self.assertEqual(str(crash), 'backend - ValueError')
