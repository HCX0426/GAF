"""装到别人机器上才暴露的默认值 —— 见 config/settings/runtime_defaults.py。

这些默认值的共同点是: 开发机上有 Redis / 有 .env / 项目目录可写, 用户机器上
可能一样都没有。测的是"什么都没有时还能起来, 并且降级看得见"。
"""

import logging

import pytest

from config.settings import runtime_defaults as rd


class TestSecretKey:
    """占位密钥换成本机随机值并落盘, 否则装到别人机器上等于没有密钥。"""

    def test_placeholder_is_replaced_and_persisted(self, tmp_path):
        backend_dir = tmp_path / "backend"
        backend_dir.mkdir()

        first = rd.resolve_secret_key(rd.PLACEHOLDER_SECRET_KEY, backend_dir)
        second = rd.resolve_secret_key(rd.PLACEHOLDER_SECRET_KEY, backend_dir)

        assert first != rd.PLACEHOLDER_SECRET_KEY
        assert len(first) >= 40
        # 第二次启动必须读回同一个值, 否则每次重启都会踢掉所有登录态。
        assert second == first
        assert (tmp_path / ".secret_key").read_text(encoding="utf-8").strip() == first

    @pytest.mark.parametrize("raw", [None, "", "django-insecure-anything"])
    def test_empty_and_django_insecure_are_treated_as_placeholder(self, tmp_path, raw):
        backend_dir = tmp_path / "backend"
        backend_dir.mkdir()
        assert rd.resolve_secret_key(raw, backend_dir) != (raw or "")

    def test_explicit_key_is_kept(self, tmp_path):
        backend_dir = tmp_path / "backend"
        backend_dir.mkdir()
        assert rd.resolve_secret_key("real-key-from-user", backend_dir) == "real-key-from-user"
        assert not (tmp_path / ".secret_key").exists()

    def test_unwritable_dir_falls_back_to_memory_key(self, tmp_path, caplog):
        # 父目录不存在 = 写不进去(装 Program Files / 只读介质的形态)。Windows 上
        # chmod 对目录无效, 所以用"写不进去"而不是"权限被拒"来构造这个场景。
        backend_dir = tmp_path / "missing" / "backend"
        with caplog.at_level(logging.WARNING):
            key = rd.resolve_secret_key(rd.PLACEHOLDER_SECRET_KEY, backend_dir)
        assert len(key) >= 40
        assert any("进程内随机密钥" in r.message for r in caplog.records)


class TestChannelLayer:
    """默认 auto: 探不到 Redis 就降级, 而且降级要看得见。"""

    def test_auto_falls_back_when_redis_unreachable(self, caplog):
        with caplog.at_level(logging.WARNING):
            decision = rd.resolve_channel_layer("auto", "127.0.0.1", 6399, probe=lambda h, p: False)

        assert decision.backend == rd.MEMORY_CHANNEL_BACKEND
        assert decision.degraded is True
        assert decision.mode == "memory"
        assert any("降级" in r.message for r in caplog.records), "降级不能静默"

    def test_auto_uses_redis_when_reachable(self):
        decision = rd.resolve_channel_layer("auto", "127.0.0.1", 6379, probe=lambda h, p: True)
        assert decision.backend == rd.REDIS_CHANNEL_BACKEND
        assert decision.degraded is False

    def test_memory_skips_probe(self):
        def boom(host, port):  # pragma: no cover - 被调用即失败
            raise AssertionError("memory 档不该探测 Redis")

        decision = rd.resolve_channel_layer("memory", "127.0.0.1", 6379, probe=boom)
        assert decision.backend == rd.MEMORY_CHANNEL_BACKEND

    def test_explicit_redis_fails_loudly(self):
        # 用户明说要 Redis 时不许悄悄降级 —— 否则排查半天。
        with pytest.raises(RuntimeError, match="连不上"):
            rd.resolve_channel_layer("redis", "127.0.0.1", 6399, probe=lambda h, p: False)

    def test_unknown_value_warns_and_behaves_as_auto(self, caplog):
        with caplog.at_level(logging.WARNING):
            decision = rd.resolve_channel_layer("nonsense", "127.0.0.1", 6399, probe=lambda h, p: False)
        assert decision.degraded is True
        assert any("无法识别" in r.message for r in caplog.records)

    def test_memory_config_carries_no_hosts(self):
        """内存档不能带 CONFIG: 带了每次广播都抛 TypeError。

        没装 Redis 的机器 (安装包的全部目标机器) 走的就是这一档, 起一次 layer
        就能复现, 所以这里真起一次而不是只比字典。
        """
        decision = rd.resolve_channel_layer("memory", "127.0.0.1", 6379)
        config = rd.channel_layer_config(decision, "127.0.0.1", 6379)
        assert config is None

        from channels.layers import InMemoryChannelLayer
        from asgiref.sync import async_to_sync

        layer = InMemoryChannelLayer(**({"CONFIG": config} if config else {}))
        async_to_sync(layer.send)("probe-channel", {"type": "probe"})

    def test_redis_config_points_at_configured_host(self):
        decision = rd.resolve_channel_layer("redis", "10.0.0.5", 6380, probe=lambda h, p: True)
        assert rd.channel_layer_config(decision, "10.0.0.5", 6380) == {
            "hosts": [("10.0.0.5", 6380)]
        }

    def test_probe_tcp_returns_false_for_closed_port(self):
        assert rd.probe_tcp("127.0.0.1", 6399, timeout=0.05) is False

    def test_celery_urls_follow_channel_layer(self):
        memory = rd.ChannelLayerDecision(rd.MEMORY_CHANNEL_BACKEND, "test", True)
        redis = rd.ChannelLayerDecision(rd.REDIS_CHANNEL_BACKEND, "test", False)
        assert rd.resolve_celery_urls(memory) == ("memory://", "cache+memory://")
        broker, backend = rd.resolve_celery_urls(redis)
        assert broker.startswith("redis://")
        assert backend.startswith("redis://")


class TestDebugDir:
    """冻结态装到 Program Files 时项目根只读, 日志必须挪到用户目录。"""

    def test_frozen_uses_local_appdata(self, tmp_path, monkeypatch):
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData"))
        resolved = rd.resolve_debug_dir(tmp_path / "backend", frozen=True)
        assert resolved == tmp_path / "AppData" / "GAF" / "debug"

    def test_dev_uses_project_root(self, tmp_path):
        assert rd.resolve_debug_dir(tmp_path / "backend", frozen=False) == tmp_path / "debug"

    def test_frozen_without_local_appdata_falls_back_to_project_root(self, tmp_path, monkeypatch, caplog):
        monkeypatch.delenv("LOCALAPPDATA", raising=False)
        monkeypatch.delenv("APPDATA", raising=False)
        with caplog.at_level(logging.WARNING):
            resolved = rd.resolve_debug_dir(tmp_path / "backend", frozen=True)
        assert resolved == tmp_path / "debug"
        assert caplog.records, "拿不到用户目录要留 WARN"


class TestCorsDefaults:
    """新装机器只开 5173 会让 Electron 打包态与后端自带页面全被拦。"""

    def test_covers_dev_server_backend_page_and_electron(self):
        origins = rd.default_cors_origins(5173, 8000, "http://localhost:5173")
        assert "http://localhost:5173" in origins
        assert "http://localhost:8000" in origins
        assert "http://127.0.0.1:8000" in origins
        # Electron 打包后 Origin 是字符串 "null", 不是 "file://"
        assert "null" in origins
        assert not any(o.startswith("file://") for o in origins)
        assert len(origins) == len(set(origins)), "不要重复项"
