"""装到别人机器上才暴露的默认值 —— 见 config/settings/runtime_defaults.py。

这些默认值的共同点是：开发机有 .env、项目目录可写，用户机器上可能一样都没有。
测试关注“什么都没有时仍能起来”，运行链路不再探测或依赖外部基础设施。
"""

import logging

import pytest

from config.settings import runtime_defaults as rd


class TestSecretKey:
    """占位密钥换成本机随机值并落盘, 否则装到别人机器上等于没有密钥。"""

    def test_placeholder_is_replaced_and_persisted(self, tmp_path):
        data_dir = tmp_path / "data"
        data_dir.mkdir()

        first = rd.resolve_secret_key(rd.PLACEHOLDER_SECRET_KEY, data_dir)
        second = rd.resolve_secret_key(rd.PLACEHOLDER_SECRET_KEY, data_dir)

        assert first != rd.PLACEHOLDER_SECRET_KEY
        assert len(first) >= 40
        # 第二次启动必须读回同一个值, 否则每次重启都会踢掉所有登录态。
        assert second == first
        assert (data_dir / ".secret_key").read_text(encoding="utf-8").strip() == first

    @pytest.mark.parametrize("raw", [None, "", "django-insecure-anything"])
    def test_empty_and_django_insecure_are_treated_as_placeholder(self, tmp_path, raw):
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        assert rd.resolve_secret_key(raw, data_dir) != (raw or "")

    def test_explicit_key_is_kept(self, tmp_path):
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        assert rd.resolve_secret_key("real-key-from-user", data_dir) == "real-key-from-user"
        assert not (data_dir / ".secret_key").exists()

    def test_unwritable_dir_falls_back_to_memory_key(self, tmp_path, caplog):
        # 父目录不存在 = 写不进去(装 Program Files / 只读介质的形态)。Windows 上
        # chmod 对目录无效, 所以用"写不进去"而不是"权限被拒"来构造这个场景。
        data_dir = tmp_path / "missing" / "data"
        with caplog.at_level(logging.WARNING):
            key = rd.resolve_secret_key(rd.PLACEHOLDER_SECRET_KEY, data_dir)
        assert len(key) >= 40
        assert any("进程内随机密钥" in r.message for r in caplog.records)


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
