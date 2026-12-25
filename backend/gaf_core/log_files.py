"""统一文件日志检索 — 服务终端日志 + 各服务原生日志 (spec 2026-08-29-logging-system-consolidation P2-1).

AI 可调试性: 前端日志中心/服务管理/AI 通过一个检索层访问**文件层**日志
(服务终端捕获 + 原生日志), 与 DB 层业务事件 (AuditLog 等) 互补.

布局:
- 服务终端捕获: ``debug/system/services/<name>.log`` (+ .log.1 轮转备份, daemon 写)
- 原生日志:      ``debug/<YYYYMMDD>/<app>/system/...`` (django.log / agent.log / daemon.log)
  Worker 原生日志目录历史沿用了 ``agent``，对外服务名统一为 ``worker``（``agent`` 仅作兼容别名）。

本模块被两处消费:
- ``gaf_core.views.FileLogQueryView`` (GET /api/v2/logs/files/)
- ``monitors.views`` 服务管理日志 (保证同一套定位/报错过滤逻辑, 无双份漂移)
"""

from __future__ import annotations

import logging
import sys as _sys
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

# backend/gaf_core/log_files.py → parents[2] = 仓库根
_DEBUG_ROOT = Path(__file__).resolve().parents[2] / "debug"
_SERVICE_LOG_DIR = _DEBUG_ROOT / "system" / "services"

# 报错行分类单一权威源: scripts/services/log_scan.py (与 health.py 共用, 禁本地复制).
# 背景: 此前本文件独立维护 ERROR_PATTERNS, 靠注释"与 health.py 保持语义一致"防漂移,
# 2026-08-29 曾因此把前端 error_boundary 上报行误计为服务报错 — 已归一化到 log_scan.
_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS_DIR) not in _sys.path:
    _sys.path.insert(0, str(_SCRIPTS_DIR))
from services.log_scan import ERROR_PATTERNS, is_error_line  # noqa: E402,F401

SERVICE_ORDER = ["backend", "worker", "frontend", "daemon"]
SERVICE_ALIASES = {"agent": "worker"}


def normalize_service_name(name: str) -> str:
    """Map legacy service names to their current canonical names."""
    return SERVICE_ALIASES.get(name, name)


def is_supported_service(name: str) -> bool:
    """Return whether a service name is canonical or a supported alias."""
    return name in SERVICE_ORDER or name in SERVICE_ALIASES


def latest_day_dir(debug_root: Path | None = None) -> Path | None:
    """返回 debug/ 下日期最大的目录 (YYYYMMDD)."""
    debug_root = debug_root or _DEBUG_ROOT
    if not debug_root.is_dir():
        return None
    for entry in sorted(debug_root.iterdir(), reverse=True):
        if not entry.is_dir():
            continue
        try:
            datetime.strptime(entry.name, "%Y%m%d")
        except ValueError:
            logger.debug("跳过非日期目录: %s", entry.name)
            continue
        return entry
    return None


def _day_dir_for(date: str | None) -> Path | None:
    """把 'YYYY-MM-DD' 解析为 debug/<YYYYMMDD>; None 时取最新一天."""
    if date:
        try:
            compact = date.replace("-", "")
            datetime.strptime(compact, "%Y%m%d")
        except ValueError:
            return None
        cand = _DEBUG_ROOT / compact
        return cand if cand.is_dir() else None
    return latest_day_dir()


def resolve_service_log_files(name: str, date: str | None = None) -> list[Path]:
    """定位服务日志文件列表 (终端捕获优先, 原生日志 fallback).

    Args:
        name: 服务名 (backend/worker/frontend/daemon；agent 是 worker 的兼容别名)
        date: 'YYYY-MM-DD' 指定日期 (None = 最新一天, 仅原生日志生效)
    """
    service = normalize_service_name(name)
    candidates = [
        _SERVICE_LOG_DIR / f"{service}.log",
        _SERVICE_LOG_DIR / f"{service}.log.1",
    ]
    day = _day_dir_for(date)
    if day is not None:
        if service == "backend":
            system_dir = day / "backend" / "system"
            if system_dir.is_dir():
                logs = sorted(
                    system_dir.rglob("*.log"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )[:4]
                candidates.extend(logs)
        elif service == "worker":
            candidates.append(day / "agent" / "system" / "agent.log")
        elif service == "daemon":
            candidates.append(day / "backend" / "system" / "daemon.log")
    return [p for p in candidates if p.exists()]


def read_log_tail(files: list[Path], max_lines: int) -> list[str]:
    """读取列表首个存在文件的尾部 max_lines 行 (主捕获文件即为最新输出)."""
    if not files:
        return []
    path = files[0]
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError as exc:
        logger.debug("读取日志文件失败 %s: %s", path, exc)
        return []
    return [ln.rstrip("\r\n") for ln in lines[-max_lines:]]


def collect_error_lines(files: list[Path], max_lines: int) -> list[str]:
    """跨所有候选文件收集报错行 (含原生日志历史错误, 便于统一排查)."""
    error_lines: list[str] = []
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for ln in fh.readlines()[-(max_lines * 2):]:
                    if is_error_line(ln):
                        error_lines.append(ln.rstrip("\r\n"))
        except OSError as exc:
            logger.debug("读取日志文件失败 %s: %s", path, exc)
            continue
        if len(error_lines) >= max_lines:
            break
    return error_lines[:max_lines]
