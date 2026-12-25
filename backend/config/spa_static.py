"""前端构建产物的 ASGI 静态服务 (单机形态的唯一 HTTP 入口).

单机安装只有 **一个端口**: daphne 起在 127.0.0.1:8000, 同源同时服务
`frontend/dist` 里的 SPA 与 `/api/v2/*`。所以不需要 vite dev server、
不需要 Node 运行时、不需要 nginx —— Electron 壳和浏览器都只连 8000。

由 `GAF_SERVE_MODE=static` 打开 (见 `config/asgi.py`)。**零新依赖**:
不引 whitenoise / starlette, 只用标准库。

路由规则 (顺序即优先级):

1. `/api/` `/admin/` `/static/` `/media/` `/ws/` —— 原样交给 Django。
   这些前缀一旦被 SPA fallback 吞掉, 前端拿到的会是 `index.html` 而不是
   404/JSON, 排查会非常难。
2. `dist` 里**真实存在**的文件 —— 直接回, 带缓存头。
3. 带资源后缀的路径 (`/foo.js`, `/assets/x.png`) 找不到 —— 回 404。
   不能 fallback 成 index.html: 浏览器会把 HTML 当 JS 执行, 报一个与
   真正原因无关的语法错误。
4. 其余无后缀路径 —— 回 `index.html` (SPA fallback), `BrowserRouter` 的
   `/devices`、`/tasks/123` 这类前端路由靠这条活。

`index.html` 用 `no-cache` (升级后必须立刻拿到新 hash 的 chunk 名),
`assets/*` 用 `immutable` (vite 产物名自带内容 hash, 永不变)。

响应直接写 ASGI 消息, 不构造 Django `HttpResponse` —— 静态层套在 Django
之外, `HttpResponse` 不是 ASGI app, 没人能替它渲染。
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import stat
from email.utils import formatdate
from pathlib import Path

logger = logging.getLogger(__name__)

#: 这些前缀属于后端, 任何情况下都不做 SPA fallback。
DJANGO_OWNED_PREFIXES: tuple[str, ...] = (
    "/api/",
    "/admin/",
    "/static/",
    "/media/",
    "/ws/",
)

#: 命中的后缀说明调用方要的是资源文件, 不是前端路由。
_ASSET_SUFFIXES = frozenset(
    ".js .mjs .css .map .json .png .jpg .jpeg .gif .svg .ico .webp .avif "
    ".woff .woff2 .ttf .otf .eot .mp3 .wav .ogg .txt .xml .wasm .pdf".split()
)

#: 可缓存一年的路径前缀 (vite 产物带内容 hash)。
_IMMUTABLE_PREFIXES: tuple[str, ...] = ("/assets/",)

_DEFAULT_CONTENT_TYPE = "application/octet-stream"

#: 流式读文件的块大小: 64 KB 一次, 既不整块进内存也不至于 syscall 过多。
_CHUNK = 64 * 1024


def resolve_asset(root: Path, url_path: str) -> Path | None:
    """把 URL 路径解析成 root 下的真实文件, 越界或不存在返回 None.

    防目录穿越: `resolve()` 后比较 `is_relative_to`, 而不是字符串
    startswith —— Windows 上还要挡住 `..\\` 与盘符注入。
    """
    relative = url_path.lstrip("/")
    if not relative or "\x00" in relative:
        return None
    try:
        candidate = (root / relative).resolve()
        if not candidate.is_relative_to(root.resolve()):
            return None
        if not stat.S_ISREG(candidate.stat().st_mode):
            return None
    except (OSError, ValueError):
        return None
    return candidate


def is_django_owned(path: str) -> bool:
    """路径是否归 Django 自己处理."""
    return path == "/api" or path.startswith(DJANGO_OWNED_PREFIXES)


def wants_asset(path: str) -> bool:
    """路径带资源后缀 —— 找不到就该 404, 不要回 index.html."""
    return os.path.splitext(path)[1].lower() in _ASSET_SUFFIXES


def cache_control_for(url_path: str) -> str:
    """vite 产物名带内容 hash → 可强缓存; 其余 (含 index.html) 每次回源校验."""
    if url_path.startswith(_IMMUTABLE_PREFIXES):
        return "public, max-age=31536000, immutable"
    return "no-cache"


async def _send_plain(send, status: int, body: str) -> None:
    """回一段纯文本 (静态层自己就能答, 不经过 Django)."""
    payload = body.encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(payload)).encode()),
                (b"cache-control", b"no-cache"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


def _request_header(scope, name: bytes) -> str:
    """取请求头 (入参名用大写 bytes, ASGI 里是小写), 没有返回空串."""
    for key, value in scope.get("headers") or ():
        if key.lower() == name.lower():
            return value.decode("latin-1")
    return ""


async def _send_file(scope, send, file_path: Path, url_path: str) -> None:
    """流式回一个真实文件, 带 ETag / Last-Modified / Cache-Control."""
    try:
        st = file_path.stat()
    except OSError:
        await _send_plain(send, 404, "Not Found\n")
        return

    cache_control = cache_control_for(url_path).encode()
    etag = f'"{int(st.st_mtime)}-{st.st_size}"'
    if _request_header(scope, b"if-none-match") == etag:
        await send(
            {
                "type": "http.response.start",
                "status": 304,
                "headers": [(b"etag", etag.encode()), (b"cache-control", cache_control)],
            }
        )
        await send({"type": "http.response.body", "body": b""})
        return

    content_type, _ = mimetypes.guess_type(file_path.name)
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"content-type", (content_type or _DEFAULT_CONTENT_TYPE).encode()),
                (b"content-length", str(st.st_size).encode()),
                (b"cache-control", cache_control),
                (b"etag", etag.encode()),
                (b"last-modified", formatdate(st.st_mtime, usegmt=True).encode()),
            ],
        }
    )

    if (scope.get("method") or "GET").upper() == "HEAD":
        await send({"type": "http.response.body", "body": b""})
        return

    try:
        with file_path.open("rb") as handle:
            while True:
                chunk = await asyncio.to_thread(handle.read, _CHUNK)
                if not chunk:
                    break
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
    except OSError:
        # 已经发出 response.start, 只能截断; 前端会看到内容长度不符而重试。
        logger.warning("读取静态文件失败, 响应已截断: %s", file_path, exc_info=True)
        return
    await send({"type": "http.response.body", "body": b"", "more_body": False})


class SpaStaticApp:
    """包住 Django ASGI app, 把非 API 请求交给 `frontend/dist`."""

    def __init__(self, django_app, dist_dir: str | os.PathLike[str]):
        self.django_app = django_app
        self.dist_dir = Path(dist_dir)
        self.index_file = self.dist_dir / "index.html"
        if not self.ready:
            logger.warning(
                "GAF_SERVE_MODE=static 但找不到前端构建产物: %s\n"
                "  → 现在只会服务 API, 打开 http://127.0.0.1:8000/ 会 503。\n"
                "  → 修复: 在 frontend/ 跑 `npm run build` 后重启服务。",
                self.index_file,
            )

    @property
    def ready(self) -> bool:
        """前端产物是否可用."""
        return self.index_file.is_file()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.django_app(scope, receive, send)
            return

        path = scope.get("path") or "/"
        if is_django_owned(path):
            await self.django_app(scope, receive, send)
            return

        if not self.ready:
            await _send_plain(
                send,
                503,
                "前端构建产物缺失。在 frontend/ 目录跑 `npm run build` 后重启服务。\n",
            )
            return

        hit = resolve_asset(self.dist_dir, path)
        if hit is not None:
            await _send_file(scope, send, hit, path)
            return

        if wants_asset(path):
            await _send_plain(send, 404, "Not Found\n")
            return

        # SPA fallback: 前端路由 (/devices, /tasks/123 ...) 一律回 index.html。
        await _send_file(scope, send, self.index_file, "/index.html")


def wrap_with_static(application, dist_dir: str | os.PathLike[str]):
    """按 `GAF_SERVE_MODE` 决定是否套静态层; 返回 (app, 是否已启用)."""
    mode = (os.getenv("GAF_SERVE_MODE") or "dev").strip().lower()
    if mode != "static":
        return application, False
    return SpaStaticApp(application, dist_dir), True
