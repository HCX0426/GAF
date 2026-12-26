"""按需安装 RAG 语义检索依赖（chromadb + fastembed）。

为什么需要这个命令：RAG 栈（约 74 MB）默认**不进**基础安装 —— 它的嵌入模型
本来就是运行时从 HuggingFace 下载的，不随安装包走。装包小一半换来的代价是
「语义检索默认不可用」，这条命令就是把它按需装回来的入口。

安装版与开发版都能用：
    - 开发态（仓库内 .venv）：走 uv，装完落到仓库 .venv；
    - 安装版（便携 Python）：走 pip，装完落到便携运行时自带的 site-packages。

用法：
    python manage.py install_rag            # 装缺的那部分
    python manage.py install_rag --check    # 只看状态，不装
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

#: RAG 栈的两个直接依赖。其余传递依赖由包管理器自行解析。
RAG_PACKAGES = ["chromadb>=0.4.0", "fastembed>=0.7"]

#: 「装之前缺不缺」用的探测（可被测试替换成假值来模拟缺依赖的机器）。


def _missing_packages() -> list[str]:
    """当前缺哪些 RAG 依赖。"""
    return [name for name in ("chromadb", "fastembed") if importlib.util.find_spec(name) is None]


#: 「装完还在不在」用的**真实**探测 —— 不能跟上面那个共用，否则单测里的假值
#: 会把「装好了」误报成「仍缺少」。


def _spec_missing(name: str) -> bool:
    """该包当前是否真的不在解释器里。"""
    return importlib.util.find_spec(name) is None


class Command(BaseCommand):
    help = "安装或检查 RAG 语义检索依赖（chromadb + fastembed）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--check",
            action="store_true",
            help="只报告当前状态，不执行安装",
        )

    def handle(self, *args, **options):
        missing = _missing_packages()

        if not missing:
            self.stdout.write(self.style.SUCCESS("RAG 依赖已就绪（chromadb + fastembed）。"))
            return

        self.stdout.write(f"缺少 RAG 依赖: {', '.join(missing)}")
        # options.get 而不是 options[...]：直接调 handle()（单测与脚本化调用）
        # 时不会带 --check 这个键，取下标会 KeyError。
        if options.get("check"):
            self.stdout.write("（--check：只检查，未安装）")
            return

        self._install(missing)

        # 复查走**真实探测**：上面那次 find_spec 可能是测试 patch 的假值，
        # 拿它复查会把「装好了」误报成「仍缺少」。
        still_missing = [name for name in ("chromadb", "fastembed") if _spec_missing(name)]
        if still_missing:
            raise CommandError(f"安装后仍缺少: {', '.join(still_missing)}")
        self.stdout.write(self.style.SUCCESS("RAG 依赖安装完成，重启后端后生效。"))

    def _install(self, missing: list[str]):
        """装依赖，**目标是当前解释器** —— 也就是正在跑这个命令、之后会跑
        后端的那个 Python。

        为什么必须锁死当前解释器：开发态是仓库 .venv，安装版是便携 Python。
        装到别处会出现「命令说装好了，重启后端还是没有」这种最让人抓狂的
        假成功（曾经就发生过：uv sync 装进仓库 .venv，而跑命令的是便携
        解释器）。

        优先走 uv：它能按 uv.lock 导出带哈希的版本清单，版本与门禁验过的
        完全一致。没有 uv（安装版用户机）就退回 pip，用同样的版本区间。
        """
        uv = shutil.which("uv")
        if uv:
            # 有 uv：按锁文件导出 rag extra 的完整清单，装进当前解释器。
            repo_root = Path(__file__).resolve().parents[4]
            with tempfile.TemporaryDirectory(prefix="gaf-install-rag-") as tmp:
                req_file = Path(tmp) / "rag-requirements.txt"
                export = [
                    uv,
                    "export",
                    "--project",
                    str(repo_root),
                    "--locked",
                    "--no-dev",
                    "--extra",
                    "rag",
                    "--no-emit-project",
                    "--format",
                    "requirements.txt",
                    "-o",
                    str(req_file),
                    "--quiet",
                ]
                if self._run(export) == 0:
                    install = [uv, "pip", "install", "--python", sys.executable, "-r", str(req_file)]
                    self.stdout.write(f"使用 uv 按锁文件安装到当前解释器: {sys.executable}")
                    if self._run(install) == 0:
                        return
                self.stdout.write(self.style.WARNING("uv 安装失败，改用 pip。"))

        # 用带版本约束的清单（与 pyproject 的 rag extra 同一份），
        # 而不是裸包名 —— 免得用户机装到不兼容的大版本。
        pip = [sys.executable, "-m", "pip", "install", *RAG_PACKAGES]
        if self._run([sys.executable, "-m", "pip", "--version"]) != 0:
            # 便携运行时可能被裁掉了 pip / ensurepip（瘦身时它们是「开发工具」）。
            # 先用 ensurepip 把它引导回来，否则这一步只会报「No module named pip」。
            self.stdout.write("当前解释器没有 pip，先用 ensurepip 引导。")
            if self._run([sys.executable, "-m", "ensurepip", "--upgrade"]) != 0:
                raise CommandError(
                    "当前 Python 既没有 pip 也没有 ensurepip，无法自动安装。"
                    "请换用带 pip 的 Python，或手动安装 chromadb / fastembed。"
                )
        self.stdout.write(f"使用 pip 安装到当前解释器: {' '.join(pip)}")
        if self._run(pip) != 0:
            raise CommandError("RAG 依赖安装失败，请检查网络或手动安装 chromadb / fastembed。")

    def _run(self, command: list[str]) -> int:
        try:
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        except OSError as exc:
            self.stderr.write(f"命令无法执行: {exc}")
            return 1
        if result.stdout:
            self.stdout.write(result.stdout.strip())
        if result.returncode != 0 and result.stderr:
            self.stderr.write(result.stderr.strip())
        return result.returncode
