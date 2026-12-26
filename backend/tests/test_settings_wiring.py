"""base.py 是否真把 runtime_defaults 的结果接上了 —— 单测纯函数不够, 要防"写了没接"。

用户的踩坑史里最常见的一类就是「配置看着存在、实际空转」, 所以这里直接读
Django 已加载的 settings 断言接线结果。
"""

import shutil

import pytest
from django.conf import settings

from config.settings import runtime_defaults as rd


def test_secret_key_is_not_the_public_placeholder():
    # 占位密钥公开在仓库里, 装上别人机器就等于没有密钥。
    assert settings.SECRET_KEY != rd.PLACEHOLDER_SECRET_KEY
    assert len(settings.SECRET_KEY) >= 40


def test_config_lazily_exports_celery_app():
    import config
    from config.celery import app as celery_app

    assert config.celery_app is celery_app
    assert dir(config) == ["celery_app"]
    with pytest.raises(AttributeError, match="missing"):
        config.__getattr__("missing")


def test_channel_layer_is_fixed_in_memory():
    assert settings.CHANNEL_LAYERS == {
        "default": {"BACKEND": "config.channel_layer.ThreadSafeInMemoryChannelLayer"}
    }


def test_channel_layer_constructs_and_broadcasts():
    """Bypass the test mock and exercise the real configured layer."""
    from asgiref.sync import async_to_sync
    from channels.layers import channel_layers

    from config.channel_layer import ThreadSafeInMemoryChannelLayer

    layer = channel_layers.make_backend("default")
    assert isinstance(layer, ThreadSafeInMemoryChannelLayer)

    channel = async_to_sync(layer.new_channel)()
    async_to_sync(layer.group_add)("wiring-probe", channel)
    async_to_sync(layer.group_send)("wiring-probe", {"type": "probe", "value": 1})
    assert async_to_sync(layer.receive)(channel) == {"type": "probe", "value": 1}


def test_celery_is_fixed_to_in_memory_eager_mode():
    assert settings.CELERY_BROKER_URL == "memory://"
    assert settings.CELERY_RESULT_BACKEND == "cache+memory://"
    assert settings.GAF_CELERY_MODE == "eager"
    assert settings.CELERY_TASK_ALWAYS_EAGER is True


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


def test_packaged_layout_defaults_data_dir_outside_install_dir(tmp_path):
    """安装包里跑命令行（manage.py install_rag 等）时，数据根不能落安装目录。

    背景：Electron 启动后端时会注入 ``GAF_DATA_DIR``，但用户手工跑
    ``manage.py install_rag`` 时没有这个变量 —— 数据根会退化成 backend/，
    于是密钥与库被写进 Program Files，覆盖安装时一起被替换掉。
    这里用**安装包布局**（app/backend + 同级 resources/）验它自己落到用户目录。
    """
    # 判据是「祖先里有没有 .git」，所以这一条必须在**没有 .git** 的路径下跑。
    # ``tmp_path`` 靠不住：gate.py 把 TEMP 重定向到 ``<repo>/build/tmp/gate-<pid>``，
    # fixture 目录于是落在仓库内部、祖先里就有真 .git，安装包被误判成开发态
    # （2026-12-26 门禁实测必红）。改用不受 TEMP 影响、也不在仓库里的根，
    # 跑完删掉。
    import contextlib
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    install_root = Path.home() / ".gaf-test-packaged" / f"run-{os.getpid()}"
    assert not any((p / ".git").exists() for p in install_root.parents), install_root
    shutil.rmtree(install_root, ignore_errors=True)
    fake_install = install_root / "app"
    shutil.rmtree(install_root, ignore_errors=True)
    try:
        backend_dir = fake_install / "backend"
        backend_dir.mkdir(parents=True)
        (fake_install / "resources").mkdir()
        (fake_install / "pyproject.toml").write_text("# fixture\n", encoding="utf-8")
        # 真实的 config 包要能被 import（settings 导入链依赖它），所以整份复制过去；
        # 只复制 settings 子目录即可，backend/ 下其余内容与本用例无关。
        shutil.copytree(
            Path(__file__).resolve().parents[1] / "config",
            backend_dir / "config",
            ignore=shutil.ignore_patterns("__pycache__"),
        )

        probe = (
            "import json;"
            "from config.settings import base as b;"
            "print(json.dumps({'data_dir': str(b.DATA_DIR)}))"
        )
        env = {**os.environ}
        env.pop("GAF_DATA_DIR", None)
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
        data_dir = Path(got["data_dir"])
        assert data_dir != backend_dir
        assert backend_dir not in data_dir.parents
        assert data_dir.name == "GAF"
    finally:
        # 连同空的外壳目录一起清掉，别在用户主目录留痕。
        shutil.rmtree(install_root, ignore_errors=True)
        with contextlib.suppress(OSError):
            install_root.parent.rmdir()


def test_repo_layout_keeps_data_dir_in_repo(tmp_path):
    """开发态（有 .git 的仓库里）数据根仍用仓库根，不去动 %APPDATA%。

    这条与上一条成对：判据若只看「resources/ 与 pyproject.toml 在不在」，
    安装包（两者都在 app/ 下，与仓库根同形）会被误判成开发态 —— 实测就踩过。
    """
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    repo = tmp_path / "repo"
    backend_dir = repo / "backend"
    backend_dir.mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / "resources").mkdir()
    shutil.copytree(
        Path(__file__).resolve().parents[1] / "config",
        backend_dir / "config",
        ignore=shutil.ignore_patterns("__pycache__"),
    )

    probe = (
        "import json;"
        "from config.settings import base as b;"
        "print(json.dumps({'data_dir': str(b.DATA_DIR)}))"
    )
    env = {**os.environ}
    env.pop("GAF_DATA_DIR", None)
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

    assert Path(got["data_dir"]) == backend_dir
