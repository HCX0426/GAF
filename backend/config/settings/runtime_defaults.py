"""装到别人机器上才暴露的默认值 —— 全部集中在这里, 由 base.py 调用。

GAF 是单机安装形态: 用户拿到安装包, 双击装上就要能用, 不可能先读文档去
装 Redis、改 SECRET_KEY、调 CORS。本模块负责把「开发机上有、别人机器上
没有」的东西补成可运行状态, 并且**每一次降级都留痕**(日志 / 健康检查),
不静默。

四组默认值:

1. ``resolve_secret_key`` —— 占位密钥首启自动生成并落盘, 用户不用改 .env。
2. ``resolve_channel_layer`` —— 探不到 Redis 就退回进程内 channel layer。
3. ``resolve_celery_urls`` —— broker/result 跟着 channel layer 一起回落。
4. ``resolve_debug_dir`` —— 冻结态写 ``%LOCALAPPDATA%``, 装 Program Files
   也能写日志。

纯函数, 不 import Django, 方便单独测。
"""

from __future__ import annotations

import logging
import os
import secrets
import socket
import sys
from pathlib import Path
from typing import Literal, NamedTuple

logger = logging.getLogger(__name__)

PLACEHOLDER_SECRET_KEY = "django-insecure-gaf-dev-change-me"
SECRET_KEY_FILE_NAME = ".secret_key"
SECRET_KEY_LENGTH = 50
REDIS_DEFAULT_HOST = "localhost"
REDIS_DEFAULT_PORT = 6379

ChannelLayerMode = Literal["redis", "memory"]


class ChannelLayerDecision(NamedTuple):
    """channel layer 的实际落地结果。

    ``backend`` 是 Django CHANNEL_LAYERS 要用的类路径, ``reason`` 给人看,
    ``degraded`` 给启动日志与健康检查判断要不要报降级。
    """

    backend: str
    reason: str
    degraded: bool

    @property
    def mode(self) -> ChannelLayerMode:
        return "memory" if self.degraded else "redis"


REDIS_CHANNEL_BACKEND = "channels_redis.core.RedisChannelLayer"
MEMORY_CHANNEL_BACKEND = "channels.layers.InMemoryChannelLayer"


def channel_layer_config(
    decision: ChannelLayerDecision, host: str, port: int
) -> dict | None:
    """``CHANNEL_LAYERS['default']['CONFIG']`` —— 内存档返回 ``None``。

    只有 Redis 后端认 ``hosts``。``InMemoryChannelLayer`` 会把多余的关键字
    透传给 ``BaseChannelLayer.__init__`` (只认 expiry/capacity/channel_capacity),
    带上就是每次广播抛 "unexpected keyword argument 'hosts'" —— 没装 Redis 的
    机器 (安装包的全部目标机器) WebSocket 推送全挂, 只剩 HTTP 能用。
    """
    if decision.degraded:
        return None
    return {"hosts": [(host, port)]}


# ---------------------------------------------------------------- SECRET_KEY


def secret_key_path(base_dir: Path) -> Path:
    """密钥文件放项目根, 与 ``.env`` 同级 —— 不新造数据目录。"""
    return base_dir.parent / SECRET_KEY_FILE_NAME


def is_placeholder_secret_key(value: str | None) -> bool:
    """空值或 Django 脚手架占位值都算「没配」。

    占位值公开在仓库里, 任何人拿到安装包都能拿它反签 JWT/session, 装到别人
    机器上等于没有密钥。``django-insecure-`` 前缀是 Django 自己给未加固密钥
    打的标记, 一并视为占位。
    """
    if not value:
        return True
    return value == PLACEHOLDER_SECRET_KEY or value.startswith("django-insecure-")


def resolve_secret_key(raw: str | None, base_dir: Path) -> str:
    """返回可用的 SECRET_KEY, 占位值则生成并持久化。

    持久化到项目根 ``.secret_key``: 重启后已签发的 JWT/session 不会集体失效。
    写不进去(装 Program Files、只读介质)时退回进程内随机值并打 WARN —— 能
    起来比起来后崩强, 但用户得知道这次重启会掉登录态。
    """
    if not is_placeholder_secret_key(raw):
        return str(raw)

    key_path = secret_key_path(base_dir)
    try:
        existing = key_path.read_text(encoding="utf-8").strip()
    except OSError:
        existing = ""
    if existing and not is_placeholder_secret_key(existing):
        return existing

    generated = secrets.token_urlsafe(SECRET_KEY_LENGTH)
    try:
        key_path.write_text(generated, encoding="utf-8")
    except OSError as exc:
        logger.warning(
            "SECRET_KEY 为占位值且写不进 %s (%s); 本次使用进程内随机密钥, 重启后登录态会失效",
            key_path,
            exc,
        )
        return generated

    logger.warning("SECRET_KEY 为占位值, 已自动生成并写入 %s", key_path)
    return generated


# ------------------------------------------------------------- channel layer


def probe_tcp(host: str, port: int, timeout: float = 0.2) -> bool:
    """端口能不能连上。只握手不读写, 不依赖 redis-py。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def resolve_channel_layer(
    requested: str | None,
    host: str,
    port: int,
    *,
    probe=None,
) -> ChannelLayerDecision:
    """``GAF_CHANNEL_LAYER`` 的三档解析。

    * ``memory`` —— 强制进程内, 不探测。
    * ``redis``  —— 强制 Redis, 连不上直接抛错(显式选择要显式失败)。
    * ``auto``   —— 探测一次; 通则 Redis, 不通则内存 + WARN。

    默认 ``auto``: 用户机器上不一定有 Redis, 默认 ``redis`` 会让新装的机器
    起不来; 默认 ``memory`` 又会在装了 Redis 的机器上悄悄丢掉跨进程推送。
    """
    choice = (requested or "auto").strip().lower()
    if choice not in ("auto", "redis", "memory"):
        logger.warning(
            "GAF_CHANNEL_LAYER=%r 无法识别, 按 auto 处理(可选 auto/redis/memory)",
            requested,
        )
        choice = "auto"

    if choice == "memory":
        return ChannelLayerDecision(
            MEMORY_CHANNEL_BACKEND, "GAF_CHANNEL_LAYER=memory", True
        )

    checker = probe or probe_tcp
    if checker(host, port):
        return ChannelLayerDecision(
            REDIS_CHANNEL_BACKEND, f"Redis 可用 ({host}:{port})", False
        )

    if choice == "redis":
        raise RuntimeError(
            f"GAF_CHANNEL_LAYER=redis 但连不上 {host}:{port}。"
            "要么启动 Redis, 要么设 GAF_CHANNEL_LAYER=auto 用进程内 channel layer。"
        )

    logger.warning(
        "连不上 Redis (%s:%s), 降级为进程内 channel layer: 单机单进程可用, "
        "但没有跨进程推送。要 Redis 就设 GAF_CHANNEL_LAYER=redis。",
        host,
        port,
    )
    return ChannelLayerDecision(
        MEMORY_CHANNEL_BACKEND, f"Redis 不可达 ({host}:{port})", True
    )


def resolve_celery_urls(
    decision: ChannelLayerDecision, host: str = REDIS_DEFAULT_HOST
) -> tuple[str, str]:
    """broker / result backend 跟 channel layer 同进同退。

    eager 模式下 Celery 不发任务, 但 Django 启动与 ``celery.current_app``
    仍会读这两个 URL —— 配一个连不上的 ``redis://`` 会在启动时抛错。
    """
    if decision.degraded:
        return "memory://", "cache+memory://"
    return f"redis://{host}:6379/1", f"redis://{host}:6379/2"


# ------------------------------------------------------------------ DEBUG_DIR


def is_frozen() -> bool:
    """打包后运行(PyInstaller 之类的冻结态)。"""
    return bool(getattr(sys, "frozen", False))


def resolve_debug_dir(base_dir: Path, *, frozen: bool | None = None) -> Path:
    """日志落盘位置。

    冻结态装到 ``Program Files`` 时项目根是只读的, 日志必须落到用户可写的
    ``%LOCALAPPDATA%\\GAF``; 开发态仍落项目根, 与 ``WorkerConfig.debug_dir``
    默认值对齐, 方便直接翻。
    """
    if frozen is None:
        frozen = is_frozen()
    if frozen:
        local_appdata = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if local_appdata:
            return Path(local_appdata) / "GAF" / "debug"
        logger.warning(
            "冻结态但拿不到 LOCALAPPDATA, 日志仍落项目根 %s", base_dir.parent / "debug"
        )
    return base_dir.parent / "debug"


# ---------------------------------------------------------------------- CORS

# Electron 打包后页面是 file://, 浏览器发出的 Origin 头是字符串 "null" ——
# 这是 django-cors-headers 文档里明写的写法, 放 "file://" 匹配不上。
ELECTRON_NULL_ORIGIN = "null"


def default_cors_origins(
    frontend_port: int, backend_port: int, frontend_url: str
) -> list[str]:
    """开发态(Vite) + 打包态(Electron) + 后端自带页面的 origin。"""
    origins = [
        f"http://localhost:{frontend_port}",
        f"http://127.0.0.1:{frontend_port}",
        f"http://localhost:{backend_port}",
        f"http://127.0.0.1:{backend_port}",
    ]
    if frontend_url and frontend_url not in origins:
        origins.append(frontend_url)
    origins.append(ELECTRON_NULL_ORIGIN)
    return origins
