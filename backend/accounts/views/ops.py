"""运维与系统自检视图:健康检查、设备扫描、环境检查、示例资源包。"""

import logging
import shutil
import subprocess
import sys

from django.conf import settings
from django.core.cache import cache
from django.db import connections
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import InitOrAuthenticatedPermission
from config.app_info import ADB_COMMAND_TIMEOUT, NODE_COMMAND_TIMEOUT

logger = logging.getLogger(__name__)


class SystemHealthView(APIView):
    """基础设施健康检查：数据库/通道层/Celery/WebSocket/磁盘/内存。

    返回体的 ``redis`` 键沿用旧名(前端与契约已依赖), 但它报的是 **channel
    layer 的实际后端**: Redis 在用给 pass, 降级成进程内给 warning。
    """

    # C11 fix: AllowAny during first-run setup; post-setup requires auth.
    permission_classes = [InitOrAuthenticatedPermission]
    required_permission = "view"

    @extend_schema(
        request=None,
        responses={200: OpenApiTypes.OBJECT},
        description="Return health status of DB / channel layer / Celery / WebSocket / disk / memory.",
    )
    def get(self, request):
        health = {}

        # 数据库检查
        try:
            db_conn = connections["default"]
            db_conn.cursor()
            health["db"] = "pass"
            health["db_message"] = "连接正常"
        except Exception:
            logger.warning("health check: DB connection failed", exc_info=True)
            health["db"] = "fail"
            health["db_message"] = "数据库连接失败"

        # Channel layer 检查 —— 报告的是真实在用的后端, 不是"Redis 能不能连"。
        # 降级成进程内 channel layer 时这里给 warning: 服务可用, 但没有跨进程
        # 推送, 用户从设置页就能看见, 不用翻日志。
        decision = getattr(settings, "CHANNEL_LAYER_DECISION", None)
        if decision is not None and decision.degraded:
            health["redis"] = "warning"
            health["redis_message"] = f"进程内 channel layer（{decision.reason}）；单机可用，无跨进程推送"
        else:
            try:
                cache.set("health_check", "ok", 10)
                if cache.get("health_check") == "ok":
                    health["redis"] = "pass"
                    health["redis_message"] = "连接正常"
                else:
                    health["redis"] = "fail"
                    health["redis_message"] = "缓存读写异常"
            except Exception:
                logger.warning("health check: cache probe failed", exc_info=True)
                health["redis"] = "fail"
                health["redis_message"] = "缓存读写失败"

        # Celery 检查
        try:
            from celery import current_app

            stats = current_app.control.inspect().stats()
            if stats:
                health["celery"] = "pass"
                health["celery_message"] = f"{len(stats)} 个 Worker 在线"
            else:
                health["celery"] = "warning"
                health["celery_message"] = "无活跃 Worker（开发模式正常）"
        except Exception:
            logger.warning("health check: Celery status unknown", exc_info=True)
            health["celery"] = "warning"
            health["celery_message"] = "Celery 状态未知"

        # WebSocket 检查
        health["ws"] = "pass"
        health["ws_message"] = "Channels 已配置"

        # 磁盘检查
        try:
            usage = shutil.disk_usage("/")
            pct = usage.used / usage.total * 100
            health["disk"] = "warning" if pct > 80 else "pass"
            health["disk_message"] = f"已用 {usage.used // (1024**3)}GB / {usage.total // (1024**3)}GB ({pct:.1f}%)"
        except Exception:
            logger.warning("health check: disk usage query failed", exc_info=True)
            health["disk"] = "warning"
            health["disk_message"] = "无法获取磁盘信息"

        # 内存检查
        try:
            import psutil

            mem = psutil.virtual_memory()
            mem_pct = mem.percent
            health["memory"] = "warning" if mem_pct > 90 else "pass"
            health["memory_message"] = f"使用率 {mem_pct:.1f}%"
        except Exception:
            logger.warning("health check: memory usage query failed", exc_info=True)
            health["memory"] = "warning"
            health["memory_message"] = "无法获取内存信息"

        return Response(health)


class DeviceScanView(APIView):
    """扫描本地设备（通过 ADB 和模拟器发现模块）。"""

    # C11 fix: AllowAny during first-run setup; post-setup requires auth.
    permission_classes = [InitOrAuthenticatedPermission]
    required_permission = "view"

    @extend_schema(
        request=None,
        responses={200: OpenApiTypes.OBJECT},
        description="Scan local devices (ADB + emulator discovery).",
    )
    def get(self, request):
        devices = []

        try:
            from device_bridge.discovery.emulator import scan_all_emulators

            emulators = scan_all_emulators()
            for emu in emulators:
                devices.append(
                    {
                        "id": f"emulator_{emu.emulator}",
                        "name": emu.name,
                        "type": "emulator",
                        "emulator_type": emu.emulator,
                        "status": emu.status,
                        "adb_port": emu.adb_port,
                        "resolution": emu.resolution,
                    }
                )
        except ImportError:
            logger.warning("设备扫描: 模拟器模块未安装 (ImportError)")
        except Exception as e:
            logger.warning("设备扫描: 模拟器扫描异常: %s", e, exc_info=True)

        try:
            result = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=ADB_COMMAND_TIMEOUT)
            lines = result.stdout.strip().split("\n")[1:]
            for line in lines:
                if "\tdevice" in line:
                    device_id = line.split("\t")[0]
                    devices.append(
                        {
                            "id": f"adb_{device_id}",
                            "name": f"ADB 设备 {device_id}",
                            "type": "emulator",
                            "emulator_type": "adb",
                            "status": "online",
                            "adb_port": device_id,
                            "resolution": None,
                        }
                    )
        except Exception as e:
            logger.warning("设备扫描: ADB 扫描异常: %s", e, exc_info=True)

        return Response(devices)


class EnvCheckView(APIView):
    """环境诊断：检测 Python/Node.js/ADB/SQLite/Redis/磁盘。"""

    # C11 fix: AllowAny during first-run setup; post-setup requires auth.
    permission_classes = [InitOrAuthenticatedPermission]
    required_permission = "view"

    @extend_schema(
        request=None,
        responses={200: OpenApiTypes.OBJECT},
        description="Return environment diagnostics (Python / Node / ADB / SQLite / Redis / disk).",
    )
    def get(self, request):
        env = {}

        # Python 版本
        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}"
        env["python"] = {
            "current_version": py_ver,
            "required_version": "3.11+",
            "status": "pass" if sys.version_info >= (3, 11) else "fail",
            "suggestion": None if sys.version_info >= (3, 11) else "请安装 Python 3.11 或更高版本",
        }

        # Node.js
        try:
            node_result = subprocess.run(
                ["node", "--version"], capture_output=True, text=True, timeout=NODE_COMMAND_TIMEOUT
            )
            node_ver = node_result.stdout.strip().lstrip("v")
            env["node"] = {
                "current_version": node_ver,
                "required_version": "18+",
                "status": "pass",
                "suggestion": None,
            }
        except Exception:
            logger.warning("env check: Node.js detection failed", exc_info=True)
            env["node"] = {
                "current_version": "未检测到",
                "required_version": "18+",
                "status": "fail",
                "suggestion": "请安装 Node.js 18 或更高版本",
            }

        # ADB
        try:
            subprocess.run(["adb", "version"], capture_output=True, timeout=ADB_COMMAND_TIMEOUT)
            env["adb"] = {
                "current_version": "已安装",
                "required_version": "任意版本",
                "status": "pass",
                "suggestion": None,
            }
        except Exception:
            logger.warning("env check: ADB detection failed", exc_info=True)
            env["adb"] = {
                "current_version": "未安装",
                "required_version": "任意版本",
                "status": "warning",
                "suggestion": "安装 ADB 后可自动发现模拟器和 Android 设备",
            }

        # Database — 2026-08-03 spec: dev/prod 统一 SQLite + WAL
        # 检查连接 + 验证 journal_mode = WAL
        try:
            cursor = connections["default"].cursor()
            cursor.execute("PRAGMA journal_mode")
            journal_mode = cursor.fetchone()[0]
            cursor.execute("PRAGMA busy_timeout")
            busy_timeout = cursor.fetchone()[0]
            cursor.close()
            db_name = "SQLite"
            wal_ok = journal_mode.lower() == "wal"
            env["database"] = {
                "current_version": f"{db_name} (journal={journal_mode}, busy_timeout={busy_timeout}ms)",
                "required_version": "3.8+ (WAL)",
                "status": "pass" if wal_ok else "warning",
                "suggestion": None
                if wal_ok
                else f"SQLite 当前 journal_mode={journal_mode}, 推荐 WAL 模式 (PRAGMA journal_mode=WAL)",
            }
        except Exception:
            logger.warning("env check: database connection failed", exc_info=True)
            env["database"] = {
                "current_version": "无法连接",
                "required_version": "3.8+ (WAL)",
                "status": "fail",
                "suggestion": "请检查数据库配置和文件路径",
            }

        # Redis
        try:
            cache.set("env_check", "ok", 5)
            env["redis"] = {
                "current_version": "已连接",
                "required_version": "6+",
                "status": "pass" if cache.get("env_check") == "ok" else "fail",
                "suggestion": None,
            }
        except Exception:
            logger.warning("env check: Redis connection failed", exc_info=True)
            env["redis"] = {
                "current_version": "无法连接",
                "required_version": "6+",
                "status": "fail",
                "suggestion": "请检查 Redis 配置和连接信息",
            }

        # 磁盘
        try:
            usage = shutil.disk_usage("/")
            free_gb = usage.free // (1024**3)
            total_gb = usage.total // (1024**3)
            pct = usage.used / usage.total * 100
            disk_status = "pass" if pct < 80 else "warning"
            env["disk"] = {
                "current_version": f"剩余 {free_gb}GB / {total_gb}GB",
                "required_version": "≥ 5GB 剩余空间",
                "status": disk_status,
                "suggestion": "磁盘空间不足，请清理" if disk_status == "warning" else None,
            }
        except Exception:
            logger.warning("env check: disk usage query failed", exc_info=True)
            env["disk"] = {
                "current_version": "未知",
                "required_version": "≥ 5GB 剩余空间",
                "status": "warning",
                "suggestion": "无法获取磁盘信息",
            }

        return Response(env)


class ImportExamplePacksView(APIView):
    """导入示例任务包，将选中的资源包标记为激活状态。"""

    # C12 fix: AllowAny during first-run setup; post-setup requires auth.
    permission_classes = [InitOrAuthenticatedPermission]
    required_permission = "manage"

    @extend_schema(
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT},
        description="Activate the given example resource pack IDs.",
    )
    def post(self, request):
        pack_ids = request.data.get("pack_ids", [])
        if not pack_ids:
            return Response({"error": "请选择要导入的示例包"}, status=400)

        from resources.models import ResourcePack

        updated = ResourcePack.objects.filter(pk__in=pack_ids).update(is_active=True)

        return Response(
            {
                "success": True,
                "imported_count": updated,
            }
        )


class ExamplePacksView(APIView):
    """获取可用的资源包列表，用于初始化导入。"""

    # C11 fix: AllowAny during first-run setup; post-setup requires auth.
    permission_classes = [InitOrAuthenticatedPermission]
    required_permission = "view"

    @extend_schema(
        request=None,
        responses={200: OpenApiTypes.OBJECT},
        description="List available example resource packs for first-run import.",
    )
    def get(self, request):
        from resources.models import ResourcePack

        packs = []
        for rp in ResourcePack.objects.all():
            packs.append(
                {
                    "id": rp.pk,
                    "name": rp.name,
                    "description": rp.description or f"版本 {rp.version}",
                    "pipeline_count": rp.tasks.count(),
                    "tags": [rp.target_app] if rp.target_app else [],
                }
            )
        return Response(packs)
