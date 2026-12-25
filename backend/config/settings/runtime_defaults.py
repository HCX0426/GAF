"""装到别人机器上才暴露的默认值 —— 全部集中在这里, 由 base.py 调用。

GAF 是单机安装形态: 用户拿到安装包, 双击装上就要能用, 不可能先读文档去
改 SECRET_KEY、调 CORS。本模块负责把「开发机上有、别人机器上没有」的东西
补成可运行状态。

三组默认值:

1. ``resolve_secret_key`` —— 占位密钥首启自动生成并落盘, 用户不用改 .env。
2. ``resolve_debug_dir`` —— 冻结态写 ``%LOCALAPPDATA%``, 装 Program Files
   也能写日志。
3. ``default_cors_origins`` —— 覆盖浏览器、Electron 与局域网本机入口。

纯函数, 不 import Django, 方便单独测。
"""

from __future__ import annotations

import logging
import os
import secrets
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

PLACEHOLDER_SECRET_KEY = "django-insecure-gaf-dev-change-me"
SECRET_KEY_FILE_NAME = ".secret_key"
SECRET_KEY_LENGTH = 50


# ---------------------------------------------------------------- SECRET_KEY


def secret_key_path(data_dir: Path) -> Path:
    """密钥文件跟数据库同落数据根，覆盖升级不丢失登录态。"""
    return data_dir / SECRET_KEY_FILE_NAME


def is_placeholder_secret_key(value: str | None) -> bool:
    """空值或 Django 脚手架占位值都算「没配」。

    占位值公开在仓库里, 任何人拿到安装包都能拿它反签 JWT/session, 装到别人
    机器上等于没有密钥。``django-insecure-`` 前缀是 Django 自己给未加固密钥
    打的标记, 一并视为占位。
    """
    if not value:
        return True
    return value == PLACEHOLDER_SECRET_KEY or value.startswith("django-insecure-")


def resolve_secret_key(raw: str | None, data_dir: Path) -> str:
    """返回可用的 SECRET_KEY, 占位值则生成并持久化。

    持久化到数据根 ``.secret_key``（安装版为 ``%APPDATA%/GAF``）：重启与覆盖升级后
    已签发的 JWT/session 不会集体失效。
    写不进去(装 Program Files、只读介质)时退回进程内随机值并打 WARN —— 能
    起来比起来后崩强, 但用户得知道这次重启会掉登录态。
    """
    if not is_placeholder_secret_key(raw):
        return str(raw)

    key_path = secret_key_path(data_dir)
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
