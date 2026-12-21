"""Tests for debug.services.LogPackService.pack_execution_logs (spec §8.2).

Verifies the per-execution tar.gz archiving flow:
- Source directory ``<debug_dir>/logs/<execution_id>/`` is packaged to
  ``<debug_dir>/archives/<execution_id>.tar.gz``.
- Archive contains all files from the source directory under the
  ``<execution_id>/`` root.
- ``TaskExecution.execution_snapshot['archive_path']`` is updated with
  the absolute archive path, alongside an ``archived_at`` ISO timestamp.
- Existing snapshot fields (e.g. ``structured_log_path``) are preserved
  — the merge write does not stomp on prior keys.
- Missing source directory returns None (no archive produced) so the
  Celery task can be safely scheduled for executions that never
  emitted logs (e.g. dispatch failure).
"""
from __future__ import annotations

import os
import tarfile
import tempfile

from django.test import TestCase, override_settings

from debug.services import LogPackService
from tasks.models import Task, TaskExecution


def _make_task(name: str = "archive-test-task") -> Task:
    """Minimal Task row for TaskExecution FK — only ``name`` is required."""
    return Task.objects.create(name=name)


@override_settings(DEBUG_DIR=None)  # set per-test via the service tmpdir arg
class PackExecutionLogsTest(TestCase):
    """LogPackService.pack_execution_logs — tar.gz archiving flow."""

    def setUp(self):
        # Isolated tmpdir so generated archives do not pollute the real
        # <BASE_DIR>/debug/archives/ during tests.
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.tmpdir = self._tmpdir.name

        # A real TaskExecution row so the snapshot write path executes.
        self.task = _make_task(name="archive-test-task")
        self.execution = TaskExecution.objects.create(
            task=self.task,
            status=TaskExecution.Status.SUCCESS,
            execution_snapshot={"structured_log_path": "/preexisting/path.jsonl"},
        )

    def _make_source_dir(self, exec_id) -> str:
        """Create ``<tmpdir>/logs/<exec_id>/`` with sample files."""
        src = os.path.join(self.tmpdir, "logs", str(exec_id))
        os.makedirs(os.path.join(src, "screenshots", "raw"), exist_ok=True)
        os.makedirs(os.path.join(src, "screenshots", "annotated"), exist_ok=True)
        # run.log
        with open(os.path.join(src, "run.log"), "w", encoding="utf-8") as f:
            f.write("[2026-07-25 10:00:00] [WARNING] [test] hello\n")
        # structured.jsonl
        with open(os.path.join(src, "structured.jsonl"), "w", encoding="utf-8") as f:
            f.write('{"node_id":"step_1","success":true}\n')
        # nested screenshot file
        with open(
            os.path.join(src, "screenshots", "raw", "step_1.jpg"), "wb",
        ) as f:
            f.write(b"\xff\xd8\xff\xe0 fake jpg")
        return src

    def test_archive_produced_and_snapshot_updated(self):
        """Archive is created at the expected path and snapshot is updated."""
        self._make_source_dir(self.execution.id)

        with override_settings(
            DEBUG_DIR=self.tmpdir,
            DEBUG_ARCHIVE_DIR=os.path.join(self.tmpdir, "archives"),
        ):
            archive_path = LogPackService.pack_execution_logs(self.execution.id)

        self.assertIsNotNone(archive_path)
        self.assertTrue(os.path.isfile(archive_path))
        self.assertEqual(
            archive_path,
            os.path.join(self.tmpdir, "archives", f"{self.execution.id}.tar.gz"),
        )

        # Snapshot updated with archive_path + archived_at, and the
        # pre-existing structured_log_path key is preserved.
        self.execution.refresh_from_db()
        snapshot = self.execution.execution_snapshot
        self.assertEqual(snapshot["archive_path"], archive_path)
        self.assertIn("archived_at", snapshot)
        self.assertEqual(
            snapshot["structured_log_path"], "/preexisting/path.jsonl",
            "pre-existing snapshot keys must be preserved by the merge write",
        )

    def test_archive_contains_all_source_files(self):
        """The tarball contains run.log, structured.jsonl, screenshots/."""
        self._make_source_dir(self.execution.id)

        with override_settings(
            DEBUG_DIR=self.tmpdir,
            DEBUG_ARCHIVE_DIR=os.path.join(self.tmpdir, "archives"),
        ):
            archive_path = LogPackService.pack_execution_logs(self.execution.id)

        # Read the tarball and collect member names.
        with tarfile.open(archive_path, "r:gz") as tar:
            names = tar.getnames()

        # All entries live under <execution_id>/ — root is the exec id.
        top = f"{self.execution.id}"
        self.assertIn(top, names)
        self.assertIn(f"{top}/run.log", names)
        self.assertIn(f"{top}/structured.jsonl", names)
        self.assertIn(f"{top}/screenshots/raw/step_1.jpg", names)
        self.assertIn(f"{top}/screenshots/annotated", names)

    def test_missing_source_dir_returns_none(self):
        """If <debug_dir>/logs/<exec_id>/ does not exist, return None."""
        with override_settings(
            DEBUG_DIR=self.tmpdir,
            DEBUG_ARCHIVE_DIR=os.path.join(self.tmpdir, "archives"),
        ):
            # Source dir not created — task that never emitted logs.
            result = LogPackService.pack_execution_logs(self.execution.id)

        self.assertIsNone(result)

        # No archive file should have been produced.
        archives_dir = os.path.join(self.tmpdir, "archives")
        if os.path.isdir(archives_dir):
            self.assertEqual(os.listdir(archives_dir), [])

        # Snapshot must NOT have been mutated.
        self.execution.refresh_from_db()
        self.assertNotIn(
            "archive_path", self.execution.execution_snapshot,
            "snapshot must not be mutated when source dir is missing",
        )

    def test_missing_execution_row_does_not_raise(self):
        """Archive is still produced even if the TaskExecution row is gone.

        Race window: execution_id was valid when the Celery task was
        scheduled, but the row was deleted before the task ran. The
        archive file should still land on disk (logs are independent of
        the DB row); only the snapshot write is skipped.
        """
        ghost_id = 999_999_999
        self._make_source_dir(ghost_id)

        with override_settings(
            DEBUG_DIR=self.tmpdir,
            DEBUG_ARCHIVE_DIR=os.path.join(self.tmpdir, "archives"),
        ):
            archive_path = LogPackService.pack_execution_logs(ghost_id)

        self.assertIsNotNone(archive_path)
        self.assertTrue(os.path.isfile(archive_path))

    def test_empty_execution_id_returns_none(self):
        """Falsy execution_id (None / 0 / '') short-circuits to None."""
        self.assertIsNone(LogPackService.pack_execution_logs(None))
        self.assertIsNone(LogPackService.pack_execution_logs(0))
        self.assertIsNone(LogPackService.pack_execution_logs(""))

    def test_idempotent_overwrite(self):
        """Re-running pack on the same exec_id overwrites the prior tarball."""
        self._make_source_dir(self.execution.id)

        with override_settings(
            DEBUG_DIR=self.tmpdir,
            DEBUG_ARCHIVE_DIR=os.path.join(self.tmpdir, "archives"),
        ):
            first = LogPackService.pack_execution_logs(self.execution.id)
            # Modify source content to verify the second pack captures it.
            with open(
                os.path.join(self.tmpdir, "logs", str(self.execution.id), "run.log"),
                "a", encoding="utf-8",
            ) as f:
                f.write("[2026-07-25 11:00:00] [ERROR] [test] second line\n")
            second = LogPackService.pack_execution_logs(self.execution.id)

        self.assertEqual(first, second, "same exec_id must produce same path")
        # The second archive must include the appended line.
        with tarfile.open(second, "r:gz") as tar:
            run_log = tar.extractfile(f"{self.execution.id}/run.log")
            assert run_log is not None
            content = run_log.read().decode("utf-8")
        self.assertIn("second line", content)

    # ── N194 (2026-07-29): structured.jsonl 已在 src_dir 内, 不再单独归档 ──

    def test_structured_log_path_jsonl_included_in_archive(self):
        """Archive includes structured.jsonl from src_dir (N194 归一化).

        N194 (2026-07-29) 后, structured.jsonl 已在 src_dir 内,
        pack_execution_logs 不再单独读取 execution_snapshot['structured_log_path']
        加入归档. 此测试验证 src_dir 中的 structured.jsonl 被正确打包.
        """
        self._make_source_dir(self.execution.id)
        # structured.jsonl 已在 src_dir 内 (由 _make_source_dir 创建).

        with override_settings(
            DEBUG_DIR=self.tmpdir,
            DEBUG_ARCHIVE_DIR=os.path.join(self.tmpdir, "archives"),
        ):
            archive_path = LogPackService.pack_execution_logs(self.execution.id)

        # 验证 archive 包含 src_dir 的 structured.jsonl.
        with tarfile.open(archive_path, "r:gz") as tar:
            names = tar.getnames()
            # File exists at <exec_id>/structured.jsonl.
            self.assertIn(
                f"{self.execution.id}/structured.jsonl", names,
            )
            # 内容应来自 src_dir 中的 stub (N194 后不再覆盖).
            member = tar.extractfile(
                f"{self.execution.id}/structured.jsonl",
            )
            self.assertIsNotNone(member)
            content = member.read().decode("utf-8")
            self.assertIn("step_1", content)  # marker from src_dir stub

    def test_structured_log_path_missing_does_not_block_archive(self):
        """If structured_log_path file is gone, archive still succeeds.

        N190: pack_logs must not fail when the JSONL file referenced by
        execution_snapshot no longer exists (e.g. already swept by
        cleanup_old_archives). It logs a warning and produces the
        archive without structured.jsonl.
        """
        self._make_source_dir(self.execution.id)
        # Point structured_log_path at a nonexistent file.
        self.execution.execution_snapshot = {
            "structured_log_path": "/nonexistent/missing.jsonl",
        }
        self.execution.save()

        with override_settings(
            DEBUG_DIR=self.tmpdir,
            DEBUG_ARCHIVE_DIR=os.path.join(self.tmpdir, "archives"),
        ):
            archive_path = LogPackService.pack_execution_logs(self.execution.id)

        # Archive still produced.
        self.assertIsNotNone(archive_path)
        self.assertTrue(os.path.isfile(archive_path))
