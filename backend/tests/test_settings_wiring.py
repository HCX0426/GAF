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


def test_channel_layer_config_matches_backend():
    """内存档不能带 hosts —— 带了每次广播都抛 TypeError, WebSocket 全挂。

    没装 Redis 的机器 (安装包的全部目标机器) 走的正是内存档, 所以这条不是
    理论检查: 起一次 channel layer 就能复现 "unexpected keyword argument"。
    """
    config = settings.CHANNEL_LAYERS["default"].get("CONFIG")
    if settings.CHANNEL_LAYER_DECISION.degraded:
        assert config is None
    else:
        assert config == {
            "hosts": [
                (settings.CHANNEL_LAYERS_HOST, settings.CHANNEL_LAYERS_PORT)
            ]
        }


def test_channel_layer_constructs_and_broadcasts():
    """真起一次 layer 并广播, 防 "配置看着对、实际抛错"。"""
    from channels.layers import get_channel_layer

    layer = get_channel_layer("default")
    assert layer is not None
    # send 到没人订阅的 group 也必须成功: 广播链路是设备状态推送的唯一通道。
    from asgiref.sync import async_to_sync

    async_to_sync(layer.group_send)("wiring-probe", {"type": "probe"})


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


def test_data_dir_drives_db_and_media(tmp_path):
    """库与媒体必须跟着 GAF_DATA_DIR 走, 不能各算各的。

    安装包形态下它 = %APPDATA%\\GAF; 落安装目录的话, 覆盖安装整目录替换
    resources/, 用户的历史记录直接丢。

    必须在子进程里验: pytest-django 会把已加载 settings 的 DATABASES["NAME"]
    原地改成 file:memorydb_default?mode=memory, 在进程内断言路径关系永远是红的
    (那不是接线问题, 是测试库本来就该换)。子进程给一个临时 GAF_DATA_DIR,
    正好就是安装包首启的形态。
    """
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    assert Path(settings.DATA_DIR).is_absolute()

    backend_dir = Path(__file__).resolve().parents[1]
    probe = (
        "import json;"
        "from config.settings import base as b;"
        "print(json.dumps({"
        "'data_dir': str(b.DATA_DIR),"
        "'db': b.DATABASES['default']['NAME'],"
        "'media': str(b.MEDIA_ROOT)}))"
    )
    env = {**os.environ, "GAF_DATA_DIR": str(tmp_path), "DB_NAME": ""}
    env.pop("DB_NAME")  # 空串也会被 getenv 当成已设置, 必须整个去掉
    done = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(backend_dir),
        env={**env, "PYTHONPATH": str(backend_dir)},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    got = json.loads(done.stdout.strip().splitlines()[-1])

    assert Path(got["data_dir"]) == tmp_path
    assert Path(got["db"]).parent == tmp_path
    assert Path(got["media"]) == tmp_path / "media"
