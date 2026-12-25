"""base.py 是否真把 runtime_defaults 的结果接上了 —— 单测纯函数不够, 要防"写了没接"。

用户的踩坑史里最常见的一类就是「配置看着存在、实际空转」, 所以这里直接读
Django 已加载的 settings 断言接线结果。
"""

from django.conf import settings

from config.settings import runtime_defaults as rd


def test_secret_key_is_not_the_public_placeholder():
    # 占位密钥公开在仓库里, 装上别人机器就等于没有密钥。
    assert settings.SECRET_KEY != rd.PLACEHOLDER_SECRET_KEY
    assert len(settings.SECRET_KEY) >= 40


def test_channel_layer_backend_matches_decision():
    decision = settings.CHANNEL_LAYER_DECISION
    assert settings.CHANNEL_LAYERS["default"]["BACKEND"] == decision.backend


def test_celery_urls_are_valid_when_degraded():
    # eager 模式下 broker 不发消息, 但 URL 必须是合法值, 否则启动就抛错。
    if settings.CHANNEL_LAYER_DECISION.degraded:
        assert settings.CELERY_BROKER_URL == "memory://"
        assert settings.CELERY_RESULT_BACKEND == "cache+memory://"
    else:
        assert settings.CELERY_BROKER_URL.startswith("redis://")


def test_cors_defaults_cover_backend_port_and_electron():
    assert f"http://localhost:{settings.BACKEND_PORT}" in settings.CORS_ALLOWED_ORIGINS
    assert "null" in settings.CORS_ALLOWED_ORIGINS
    assert isinstance(settings.CORS_ALLOWED_ORIGIN_REGEXES, list)


def test_debug_dir_is_absolute():
    # FileLogHandler 拿它建目录; 相对路径会跟着 CWD 飘。
    from pathlib import Path

    assert Path(settings.DEBUG_DIR).is_absolute()
    assert settings.DEBUG_ARCHIVE_DIR.startswith(settings.DEBUG_DIR)
