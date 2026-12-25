"""日志打包服务：按时间范围收集日志、截图、识别结果，生成 zip 归档.

提供两种打包模式：
1. ``pack_logs`` — 按时间范围扫描 logs/、screenshots/、recognition/、
   structured/ 等目录，生成 zip 归档。供 debug API 主动调用（手工
   拉取最近 N 小时的调试材料）。
2. ``pack_execution_logs`` — 按 ``execution_id`` 打包整个
   ``<debug_dir>/logs/<execution_id>/`` 目录为 tar.gz（spec §8.2）。
   任务执行完成时由 ``protocol/services.py`` 通过 Celery 异步触发,
   归档路径写入 ``TaskExecution.execution_snapshot['archive_path']``。
"""

import json
import logging
import os
import tarfile
import zipfile
from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)


def _write_matching_file(
    zf: zipfile.ZipFile,
    fpath: str,
    base_dir: str,
    prefix: str,
    start_time: datetime,
    end_time: datetime,
    metadata: dict,
) -> None:
    """按 mtime 落在 [start_time, end_time] 内则写入 zip 并记录到 metadata.

    扫描期间文件可能被清理（mtime 读取失败或写入时已消失）——这类 OSError
    不中断整包，但要留日志，否则打包结果缺文件无从排查。
    """
    try:
        mtime = datetime.fromtimestamp(
            os.path.getmtime(fpath),
            tz=timezone.get_current_timezone(),
        )
        if start_time <= mtime <= end_time:
            arcname = os.path.relpath(fpath, base_dir)
            zf.write(fpath, f"{prefix}/{arcname}")
            metadata["files"].append(f"{prefix}/{arcname}")
    except OSError:
        logger.warning("日志打包跳过不可读文件: %s", fpath, exc_info=True)


class LogPackService:
    """日志打包服务：将指定时间范围的调试日志打包为 zip 文件"""

    @staticmethod
    def pack_logs(
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        include_screenshots: bool = True,
        include_recognition: bool = True,
        include_structured: bool = True,
        agent_id: str | None = None,
        structured_log_path: str | None = None,
    ) -> str:
        """收集并打包日志文件

        Args:
            start_time: 起始时间，默认为最近1小时
            end_time: 结束时间，默认为当前时间
            include_screenshots: 是否包含截图
            include_recognition: 是否包含识别结果
            include_structured: 是否包含结构化 JSONL 日志 (spec 阶段 3.4)
            agent_id: 可选的 Agent ID 过滤
            structured_log_path: 可选的指定 JSONL 文件绝对路径。当提供时
                直接打包该文件到 structured/ 目录（用于从特定 TaskExecution
                的 execution_snapshot.structured_log_path 打包）。当为 None
                时扫描 media/structured/ 目录。

        Returns:
            生成的 zip 文件路径
        """
        if start_time is None:
            start_time = timezone.now() - timedelta(hours=1)
        if end_time is None:
            end_time = timezone.now()

        # 日志根跟数据根走: 安装目录在只读位置 (Program Files) 时既写不进去,
        # 覆盖安装也会被整个换掉 (开发态数据根就是 backend/, 与旧路径等价)。
        log_dir = os.path.join(settings.DATA_DIR, 'logs')
        media_dir = settings.MEDIA_ROOT

        zip_filename = (
            f"debug_logs_{start_time.strftime('%Y%m%d_%H%M%S')}"
            f"_{end_time.strftime('%Y%m%d_%H%M%S')}.zip"
        )
        zip_path = os.path.join(media_dir, 'debug_archives', zip_filename)
        os.makedirs(os.path.dirname(zip_path), exist_ok=True)

        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            metadata = {
                "start_time": start_time.isoformat(),
                "end_time": end_time.isoformat(),
                "agent_id": agent_id,
                "include_screenshots": include_screenshots,
                "include_recognition": include_recognition,
                "include_structured": include_structured,
                "created_at": timezone.now().isoformat(),
                "files": [],
            }

            if os.path.isdir(log_dir):
                for root, _dirs, files in os.walk(log_dir):
                    for fname in files:
                        _write_matching_file(
                            zf, os.path.join(root, fname), log_dir, "logs",
                            start_time, end_time, metadata,
                        )

            if include_screenshots:
                screenshot_dir = os.path.join(media_dir, 'screenshots')
                if os.path.isdir(screenshot_dir):
                    for root, _dirs, files in os.walk(screenshot_dir):
                        for fname in files:
                            _write_matching_file(
                                zf, os.path.join(root, fname), screenshot_dir, "screenshots",
                                start_time, end_time, metadata,
                            )

            if include_recognition:
                recognition_dir = os.path.join(media_dir, 'recognition')
                if os.path.isdir(recognition_dir):
                    for root, _dirs, files in os.walk(recognition_dir):
                        for fname in files:
                            if fname.endswith('.json'):
                                _write_matching_file(
                                    zf, os.path.join(root, fname), recognition_dir, "recognition",
                                    start_time, end_time, metadata,
                                )

            # Structured JSONL logs (spec 阶段 3.4) — contains per-node
            # confidence/threshold/roi/screenshot_path for LLM diagnosis.
            if include_structured:
                if structured_log_path and os.path.isfile(structured_log_path):
                    # Explicit path from TaskExecution.execution_snapshot
                    arcname = os.path.basename(structured_log_path)
                    zf.write(structured_log_path, f"structured/{arcname}")
                    metadata["files"].append(f"structured/{arcname}")
                else:
                    # Scan media/structured/ directory for JSONL files
                    structured_dir = os.path.join(media_dir, 'structured')
                    if os.path.isdir(structured_dir):
                        for root, _dirs, files in os.walk(structured_dir):
                            for fname in files:
                                if fname.endswith('.jsonl'):
                                    _write_matching_file(
                                        zf, os.path.join(root, fname), structured_dir, "structured",
                                        start_time, end_time, metadata,
                                    )

            zf.writestr(
                "metadata.json",
                json.dumps(metadata, indent=2, ensure_ascii=False),
            )

        logger.info(
            "日志打包完成: %s (%d 个文件)", zip_path, len(metadata["files"])
        )
        return zip_path

    # ------------------------------------------------------------------
    # spec §8.2 — per-execution tar.gz archiving
    # ------------------------------------------------------------------
    @staticmethod
    def pack_execution_logs(execution_id: str | int) -> str | None:
        """打包单个 TaskExecution 的日志目录为 ``<execution_id>.tar.gz``.

        N194 归一化 (2026-07-28): 整个 ``<debug_dir>/<exec_dir>/`` 目录
        (含 run.log + structured.jsonl + screenshots/) 打包为 tar.gz 归档
        到 ``<debug_dir>/archives/``. 归档路径写入
        ``TaskExecution.execution_snapshot['archive_path']``.

        包含的文件 (N194 归一化目录结构):
        - ``meta.json`` — 执行元信息 (用户可读, 视角 B)
        - ``run.log`` — FileLogHandler 输出的文本日志
        - ``structured.jsonl`` — 结构化 JSONL (per-node confidence/roi/...)
        - ``screenshots/raw/`` — 原图 (AI 看)
        - ``screenshots/annotated/`` — 标注图 (用户看)

        幂等: 如果归档文件已存在, 直接覆盖并刷新 execution_snapshot.

        Args:
            execution_id: ``TaskExecution.id`` (字符串或整数).

        Returns:
            归档文件绝对路径; 当源目录不存在时返回 None (任务可能从未
            产生日志, 例如 dispatch_task 在选择 Agent 阶段就失败).
        """
        if not execution_id:
            return None

        debug_dir = getattr(settings, "DEBUG_DIR", "./debug")
        archive_dir = getattr(settings, "DEBUG_ARCHIVE_DIR", os.path.join(debug_dir, "archives"))

        # N194 归一化: 反查 <debug_dir>/<exec_dir>/ 目录
        # (dispatch_task 在派发任务前已通过 build_execution_debug_dir 创建).
        # 找不到时降级到旧路径 <debug_dir>/logs/<exec_id>/ (向后兼容 N194 前的数据).
        from gaf_core.debug_path import find_exec_dir_by_id
        src_dir = find_exec_dir_by_id(debug_dir, str(execution_id))
        if src_dir is None:
            # Legacy fallback: 旧 schema 路径 <debug_dir>/logs/<exec_id>/
            legacy_dir = os.path.join(debug_dir, "logs", str(execution_id))
            if os.path.isdir(legacy_dir):
                src_dir = legacy_dir
            else:
                logger.warning(
                    "pack_execution_logs: 源目录不存在, 跳过归档 (exec_id=%s, "
                    "tried unified + legacy paths under %s)",
                    execution_id, debug_dir,
                )
                return None

        os.makedirs(archive_dir, exist_ok=True)
        # 嵌套结构 (2026-07-29): archive 路径跟着活动目录嵌套
        # <archive_dir>/<YYYYMMDD>/<pipeline>/<exec_id>.tar.gz
        # 从 src_dir 反推 date/pipeline 两层. 旧扁平格式则直接放 archive_dir 下.
        import re as _re
        from pathlib import Path as _Path
        src_path = _Path(src_dir)
        if _re.match(r"^\d{6}_", src_path.name):
            # 嵌套: parent = pipeline, parent.parent = date
            pipeline_name = src_path.parent.name
            date_part = src_path.parent.parent.name
            archive_subdir = os.path.join(archive_dir, date_part, pipeline_name)
        else:
            # 旧扁平兼容
            archive_subdir = archive_dir
        os.makedirs(archive_subdir, exist_ok=True)
        archive_path = os.path.join(archive_subdir, f"{execution_id}.tar.gz")

        # 用 execution_id 作为 tar 内根目录名, 解压后得到同名目录.
        # N194 归一化后, structured.jsonl 已在 src_dir 内, 不再单独读取
        # execution_snapshot['structured_log_path'] 加入归档.
        with tarfile.open(archive_path, "w:gz") as tar:
            tar.add(src_dir, arcname=str(execution_id))

        # 写入 TaskExecution.execution_snapshot['archive_path'].
        # 使用 JSONField 的合并写法 — 保留已有的 structured_log_path 等字段.
        try:
            from tasks.models import TaskExecution

            execution = TaskExecution.objects.filter(pk=execution_id).first()
            if execution is not None:
                snapshot = execution.execution_snapshot if isinstance(
                    execution.execution_snapshot, dict,
                ) else {}
                snapshot["archive_path"] = archive_path
                snapshot["archived_at"] = timezone.now().isoformat()
                execution.execution_snapshot = snapshot
                execution.save(update_fields=["execution_snapshot"])
            else:
                logger.warning(
                    "pack_execution_logs: TaskExecution 不存在, 归档已生成但未写入 snapshot: %s",
                    execution_id,
                )
        except Exception:
            # 数据库写入失败不应让整个归档动作失败 — 文件已成功落盘,
            # 后续仍可通过路径模式 <DEBUG_ARCHIVE_DIR>/<exec_id>.tar.gz 找到.
            logger.exception(
                "pack_execution_logs: 写入 execution_snapshot 失败 (exec_id=%s)",
                execution_id,
            )

        logger.info(
            "执行日志归档完成: exec_id=%s, archive=%s", execution_id, archive_path,
        )
        return archive_path
