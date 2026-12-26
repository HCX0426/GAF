"""`manage.py install_rag` 的行为判据。

为什么要有这组用例：RAG 栈默认不进安装包，「一键装回来」是这条能力唯一的
兑现方式。它有两段容易出错：
   1. 装错目标（装进仓库 .venv，而命令跑在便携解释器上）→ 重启后端还是没有，
      症状是「说装好了却没生效」，最让人抓狂的假成功；
   2. 安装版没有 pip（瘦身时 pip/ensurepip 被当开发工具裁掉）→ 直接报
      「No module named pip」。
这两条都要钉住。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from gaf_ai.management.commands.install_rag import RAG_PACKAGES, Command


class TestInstallRagCommand:
    def test_reports_ready_when_all_present(self, capsys):
        with mock.patch.object(Command, "_install") as install, mock.patch(
            "gaf_ai.management.commands.install_rag._missing_packages", return_value=[]
        ):
            call_command("install_rag")
        install.assert_not_called()
        assert "已就绪" in capsys.readouterr().out

    def test_check_mode_does_not_install(self, capsys):
        with mock.patch.object(Command, "_install") as install, mock.patch(
            "gaf_ai.management.commands.install_rag._missing_packages",
            return_value=["chromadb", "fastembed"],
        ):
            call_command("install_rag", check=True)
        install.assert_not_called()
        assert "只检查" in capsys.readouterr().out

    def test_uses_uv_locked_export_into_current_interpreter(self):
        """有 uv 时按锁文件导出，并装进**当前**解释器（不是仓库 .venv）。"""
        commands: list[list[str]] = []

        def fake_run(cmd):
            commands.append(cmd)
            if cmd[1:3] == ["export", "--project"]:
                Path(cmd[cmd.index("-o") + 1]).write_text("chromadb==1.5.9\n", encoding="utf-8")
            return 0

        with mock.patch.object(Command, "_run", side_effect=fake_run), mock.patch(
            "gaf_ai.management.commands.install_rag.shutil.which", return_value="C:/uv.exe"
        ), mock.patch(
            "gaf_ai.management.commands.install_rag._missing_packages",
            return_value=["chromadb", "fastembed"],
        ):
            Command().handle()

        export = next(c for c in commands if c[1] == "export")
        install = next(c for c in commands if c[1] == "pip")
        assert "--locked" in export
        assert "rag" in export
        # 装进当前解释器：uv pip install --python <sys.executable>
        assert install[install.index("--python") + 1] == sys.executable

    def test_falls_back_to_pip_when_uv_missing(self):
        """没有 uv（安装版用户机常见）时退回 pip，且仍装进当前解释器。"""
        commands: list[list[str]] = []

        def fake_run(cmd):
            commands.append(cmd)
            return 0

        with mock.patch.object(Command, "_run", side_effect=fake_run), mock.patch(
            "gaf_ai.management.commands.install_rag.shutil.which", return_value=None
        ), mock.patch(
            "gaf_ai.management.commands.install_rag._missing_packages",
            return_value=["chromadb", "fastembed"],
        ):
            Command().handle()

        pip_install = next(c for c in commands if c[1:3] == ["-m", "pip"] and c[3] == "install")
        assert pip_install[0] == sys.executable
        assert pip_install[4:] == RAG_PACKAGES

    def test_bootstraps_pip_when_missing(self):
        """当前解释器没有 pip 时先用 ensurepip 引导，再装。"""
        commands: list[list[str]] = []

        def fake_run(cmd):
            commands.append(cmd)
            # pip --version 报「没有 pip」，其余都成功
            if cmd[1:3] == ["-m", "pip"] and cmd[3] == "--version":
                return 1
            return 0

        with mock.patch.object(Command, "_run", side_effect=fake_run), mock.patch(
            "gaf_ai.management.commands.install_rag.shutil.which", return_value=None
        ), mock.patch(
            "gaf_ai.management.commands.install_rag._missing_packages",
            return_value=["chromadb", "fastembed"],
        ):
            Command().handle()

        assert any(c[1:3] == ["-m", "ensurepip"] for c in commands)
        assert any(c[1:3] == ["-m", "pip"] and c[3] == "install" for c in commands)

    def test_raises_when_install_fails(self):
        with mock.patch.object(Command, "_run", return_value=1), mock.patch(
            "gaf_ai.management.commands.install_rag.shutil.which", return_value=None
        ), mock.patch(
            "gaf_ai.management.commands.install_rag._missing_packages",
            return_value=["chromadb", "fastembed"],
        ), pytest.raises(CommandError):
            Command().handle()


def test_runtime_keeps_pip_for_optional_installs():
    """便携运行时必须带 pip —— 它是「按需装可选能力」的唯一实现方式。

    实测踩过：`uv pip sync` 会卸载不在清单里的包，pip 被顺手清掉，于是安装版
    跑 `manage.py install_rag` 直接失败（No module named pip）。
    """
    runtime_python = Path(__file__).resolve().parents[4] / "runtime" / "python" / "python.exe"
    if not runtime_python.exists():
        pytest.skip("便携运行时不存在（未构建过），跳过")
    done = subprocess.run(
        [str(runtime_python), "-m", "pip", "--version"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, f"便携运行时缺 pip：{done.stderr}"
