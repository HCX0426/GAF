"""静态同源托管 (`config/spa_static.py`) 的路由规则。

单机形态只有一个端口, SPA fallback 与 API 透传的分界一旦搞错, 表现是
"前端能开但接口返回 HTML" 或者 "刷新 /devices 就白屏" —— 都是很难从
现象倒推的故障。这里逐条钉住规则本身。
"""

from __future__ import annotations

import pytest

from config.spa_static import (
    SpaStaticApp,
    is_django_owned,
    resolve_asset,
    wants_asset,
    wrap_with_static,
)

INDEX_HTML = "<!doctype html><div id=root></div>"


@pytest.fixture
def dist(tmp_path):
    """最小前端产物: index.html + 一个 assets chunk + 一个图标。"""
    (tmp_path / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    return tmp_path


class _Recorder:
    """收集 Django 是否被调用, 不真跑 Django。"""

    def __init__(self):
        self.calls = 0

    async def __call__(self, scope, receive, send):
        self.calls += 1
        if scope.get("type") != "http":
            return
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"django"})


async def _get(app, path, method="GET", headers=None):
    """跑一次 ASGI 请求, 返回 (status, headers, body)."""
    scope = {"type": "http", "path": path, "method": method, "headers": headers or []}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    messages = []

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    headers = dict(
        next(m["headers"] for m in messages if m["type"] == "http.response.start")
    )
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, headers, body


@pytest.mark.asyncio
async def test_spa_fallback_serves_index_for_client_routes(dist):
    """前端路由 (/devices, /tasks/123) 回 index.html, 不是 404。"""
    app = SpaStaticApp(_Recorder(), dist)
    for route in ("/devices", "/tasks/123", "/"):
        status, headers, body = await _get(app, route)
        assert status == 200, route
        assert body.decode() == INDEX_HTML, route
        assert headers[b"cache-control"] == b"no-cache", route


@pytest.mark.asyncio
async def test_existing_file_served_with_immutable_cache(dist):
    """assets 下的真实文件直接命中, 带一年强缓存。"""
    app = SpaStaticApp(_Recorder(), dist)
    status, headers, body = await _get(app, "/assets/index-abc123.js")
    assert status == 200
    assert body == b"console.log(1)"
    assert b"immutable" in headers[b"cache-control"]


@pytest.mark.asyncio
async def test_missing_asset_is_404_not_index(dist):
    """带后缀但不存在 → 404。回 index.html 会让浏览器把 HTML 当 JS 执行。"""
    app = SpaStaticApp(_Recorder(), dist)
    status, _, _ = await _get(app, "/assets/gone-000000.js")
    assert status == 404


@pytest.mark.asyncio
async def test_head_and_conditional_get_skip_body(dist):
    """HEAD 只要头; 带匹配 ETag 的 GET 回 304 且不读盘。"""
    app = SpaStaticApp(_Recorder(), dist)
    status, headers, body = await _get(app, "/assets/index-abc123.js", method="HEAD")
    assert (status, body) == (200, b"")
    assert headers[b"content-length"] == b"14"

    etag = headers[b"etag"]
    status, headers, body = await _get(
        app, "/assets/index-abc123.js", headers=[(b"if-none-match", etag)]
    )
    assert (status, body) == (304, b"")
    assert headers[b"etag"] == etag


@pytest.mark.asyncio
async def test_api_paths_pass_through_to_django(dist):
    """API/后台/静态前缀必须原样交给 Django, 不能被 SPA fallback 吞掉。"""
    backend = _Recorder()
    app = SpaStaticApp(backend, dist)
    paths = ("/api/v2/accounts/init/health/", "/api", "/admin/login/", "/static/x.css")
    for path in paths:
        status, _, body = await _get(app, path)
        assert (status, body) == (200, b"django"), path
    assert backend.calls == len(paths)


@pytest.mark.asyncio
async def test_websocket_scope_passes_through(dist):
    """WS scope 不归静态层管。"""
    backend = _Recorder()
    app = SpaStaticApp(backend, dist)
    await app({"type": "websocket", "path": "/ws/dashboard"}, None, None)
    assert backend.calls == 1


@pytest.mark.asyncio
async def test_missing_dist_degrades_to_503_with_hint(tmp_path):
    """产物缺失不能崩, 也不能回空白: 503 + 说清怎么 build。"""
    app = SpaStaticApp(_Recorder(), tmp_path / "nope")
    assert app.ready is False
    status, _, body = await _get(app, "/devices")
    assert status == 503
    assert "npm run build" in body.decode()
    # API 仍然要能通, 否则连排查接口都没了。
    backend = _Recorder()
    await _get(SpaStaticApp(backend, tmp_path / "nope"), "/api/v2/system/healthz/")
    assert backend.calls == 1


class TestPathRules:
    """纯函数规则, 不需要跑 ASGI。"""

    def test_django_owned_prefixes(self):
        assert is_django_owned("/api/v2/x")
        assert is_django_owned("/api")
        assert is_django_owned("/ws/dashboard")
        assert is_django_owned("/static/app.css")
        assert not is_django_owned("/apix")
        assert not is_django_owned("/devices")

    def test_wants_asset(self):
        assert wants_asset("/assets/index-abc.js")
        assert wants_asset("/favicon.ico")
        assert not wants_asset("/devices")
        assert not wants_asset("/tasks/123")

    def test_resolve_asset_rejects_traversal(self, dist):
        assert resolve_asset(dist, "/index.html") is not None
        assert resolve_asset(dist, "/../backend/config/asgi.py") is None
        assert resolve_asset(dist, "/assets/../../etc/passwd") is None
        assert resolve_asset(dist, "/") is None
        assert resolve_asset(dist, "/assets") is None


class TestWrapSwitch:
    """`GAF_SERVE_MODE` 决定是否套静态层。"""

    def test_dev_mode_leaves_app_untouched(self, dist, monkeypatch):
        monkeypatch.delenv("GAF_SERVE_MODE", raising=False)
        backend = _Recorder()
        app, enabled = wrap_with_static(backend, dist)
        assert app is backend
        assert enabled is False

    def test_static_mode_wraps(self, dist, monkeypatch):
        monkeypatch.setenv("GAF_SERVE_MODE", "static")
        app, enabled = wrap_with_static(_Recorder(), dist)
        assert isinstance(app, SpaStaticApp)
        assert enabled is True

    def test_asgi_module_wires_static_app_when_requested(self, monkeypatch):
        """asgi.py 里的接线本身: 开了 static 就必须把 http 分支换成静态层。

        import 时读环境变量, 所以要重新加载模块才看得到效果。
        """
        import importlib

        import config.asgi as asgi

        monkeypatch.setenv("GAF_SERVE_MODE", "static")
        try:
            reloaded = importlib.reload(asgi)
            assert reloaded.STATIC_SERVE_ENABLED is True
            # ProtocolTypeRouter 会再包一层, 所以按"静态层在 http 链里"判定,
            # 而不是比较最外层的类型。
            assert _find_spa(reloaded.application) is not None
        finally:
            monkeypatch.delenv("GAF_SERVE_MODE", raising=False)
            importlib.reload(asgi)

    def test_asgi_module_skips_static_layer_in_dev(self, monkeypatch):
        import importlib

        import config.asgi as asgi

        monkeypatch.delenv("GAF_SERVE_MODE", raising=False)
        reloaded = importlib.reload(asgi)
        assert reloaded.STATIC_SERVE_ENABLED is False
        assert _find_spa(reloaded.application) is None


def _find_spa(app, depth: int = 0):
    """在 ASGI app 的包装链里找 SpaStaticApp (ProtocolTypeRouter 会套好几层)."""
    if depth > 8 or app is None:
        return None
    if isinstance(app, SpaStaticApp):
        return app
    for attr in ("channels", "application", "application_mapping", "app", "handler"):
        child = getattr(app, attr, None)
        if child is None:
            continue
        if isinstance(child, dict):
            for value in child.values():
                found = _find_spa(value, depth + 1)
                if found is not None:
                    return found
            continue
        found = _find_spa(child, depth + 1)
        if found is not None:
            return found
    return None
