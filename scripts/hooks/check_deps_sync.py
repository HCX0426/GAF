"""check_deps_sync.py - 依赖清单同步检查 (D1, 2026-08-21; uv 单源改造 2026-12-24).

背景: 配置漂移 (TD) — pyproject.toml + uv.lock 是依赖单源,
backend/requirements/{base,dev}.txt 与 worker/requirements.txt 由 uv export 生成.
早期要求直接依赖名双向一致, uv export 收敛传递依赖后该判据已过时;
现在校验生成文件与 uv export 输出一致, 从源头阻断手工改 drift.

检查规则
--------
1. pyproject.toml + uv.lock → uv export 输出 ⟷ 三个导出 requirements 文件:
   - backend/requirements/base.txt (base)
   - backend/requirements/dev.txt (base + dev)
   - worker/requirements.txt (base + worker)
2. pyproject.toml version  ⟷  backend/config/app_info.py APP_VERSION
   (H22 手动同步点, 此处自动校验)
3. env 变量文档化: 代码 os.getenv 读取的变量必须在 .env.example 声明
   (排除系统/内部白名单); deploy/env.prod.example 变量必须在 .env.example 声明
   (N197/TD-334 补充 — 新增 env 变量必须文档化, 否则生产配置无从配置)

Usage
-----
    # 注册在 gaf_governance_batch.py CHECKS 列表 (hooks.check_deps_sync):
    ("hooks.check_deps_sync", "main", [], "deps-sync"),

    # 手动运行:
    python scripts/hooks/check_deps_sync.py
    python scripts/hooks/check_deps_sync.py --no-fail   # warn only
    python scripts/hooks/check_deps_sync.py --root <p>  # different repo

Exit codes
----------
    0 - 无漂移 (或 --no-fail 模式)
    1 - 至少 1 处漂移
    2 - 配置错误 (未找到 pyproject.toml 等)
"""
# ruff: noqa: I001  # _encoding_safe must stay first; do not reorder imports
from __future__ import annotations

# Bootstrap: make scripts/ importable when this file lives in a subdir.
import sys as _sys
from pathlib import Path as _Path

_SCRIPTS_DIR = _Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in _sys.path:
    _sys.path.insert(0, str(_SCRIPTS_DIR))

import _encoding_safe  # noqa: E402,F401  (must be first; reconfigures stdout to UTF-8)

import argparse  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import re  # noqa: E402
from pathlib import Path  # noqa: E402


def _norm(name: str) -> str:
    """归一化包名: 小写 + 下划线转连字符 (Pillow→pillow, torch_xla→torch-xla)."""
    return name.lower().replace("_", "-")


def parse_pyproject_version(path: Path) -> str:
    """解析 pyproject.toml [project].version."""
    in_project = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if s == "[project]":
            in_project = True
            continue
        if in_project and s.startswith("[") and s.endswith("]"):
            break
        if in_project:
            m = re.match(r'^version\s*=\s*[\'"]([^\'"]+)[\'"]', s)
            if m:
                return m.group(1)
    return ""


def parse_app_info_version(path: Path) -> str:
    """解析 backend/config/app_info.py 的 APP_VERSION."""
    if not path.exists():
        return ""
    m = re.search(r"APP_VERSION\s*=\s*['\"]([^'\"]+)['\"]",
                  path.read_text(encoding="utf-8"))
    return m.group(1) if m else ""


# 系统/框架内部变量 — 代码读取但无需在 .env.example 文档化
SYS_ENV_WHITELIST = {
    # 系统环境变量 (OS 提供, 非 GAF 配置)
    "APPDATA", "DISPLAY", "LOCALAPPDATA", "PATH", "PROGRAMFILES", "USER",
    "USERNAME", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE", "PYTHONIOENCODING",
    "PYTHONUTF8",
    # 框架/管理内部变量 (由 manage.py / pytest / pre-commit / hooks 设置)
    "DJANGO_SETTINGS_MODULE", "GAF_SKIP_DOC_SYNC", "GAF_SKIP_AUTO_AGENT",
    "GAF_ALLOW_HOOK_WRITES", "RUN_MAIN", "PRE_COMMIT",
}

_ENV_READ_PAT = re.compile(r'os\.(?:environ\.get|getenv)\(\s*["\']([A-Z][A-Z0-9_]*)["\']')


def parse_env_template(path: Path) -> set[str]:
    """提取 .env 模板声明的变量名 (含注释 `# VAR=` 行, 即可选项声明)."""
    out: set[str] = set()
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^#?\s*([A-Z][A-Z0-9_]+)=", line)
        if m:
            out.add(m.group(1))
    return out


def collect_env_reads(root: Path) -> set[str]:
    """扫描 backend/agent/scripts 的 os.getenv / os.environ.get 变量名."""
    out: set[str] = set()
    for sub in ("backend", "agent", "scripts"):
        for p in (root / sub).rglob("*.py"):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in _ENV_READ_PAT.finditer(text):
                out.add(m.group(1))
    return out


def parse_req(path: Path) -> dict[str, str]:
    """解析 requirements.txt 风格: 包名 -> 约束串 (跳过 -r 引用 / 注释 / URL)."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line or line.startswith(("-r ", "-e ", "git+")):
            continue
        m = re.match(r"([A-Za-z0-9_.\-]+)", line)
        if m:
            out[_norm(m.group(1))] = line
    return out


def _diff(left_name: str, left: dict[str, str], right_name: str, right: dict[str, str]) -> list[str]:
    """双向缺失对比, 返回人类可读的错误行."""
    issues: list[str] = []
    for n in sorted(set(left) - set(right)):
        issues.append(f"{left_name} 有但 {right_name} 缺: {n} ({left[n]})")
    for n in sorted(set(right) - set(left)):
        issues.append(f"{right_name} 有但 {left_name} 缺: {n} ({right[n]})")
    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GAF 依赖清单同步检查 (D1)")
    parser.add_argument("--root", default=".", help="repo root (default: cwd)")
    parser.add_argument("--no-fail", action="store_true", help="warn only, always exit 0")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    pyproject = root / "pyproject.toml"
    lock = root / "uv.lock"
    base_txt = root / "backend" / "requirements" / "base.txt"
    dev_txt = root / "backend" / "requirements" / "dev.txt"
    worker_txt = root / "worker" / "requirements.txt"

    if not pyproject.is_file():
        print(f"[deps-sync] ERROR: 未找到 pyproject.toml ({root})", file=_sys.stderr)
        return 2
    if not lock.is_file():
        print(f"[deps-sync] ERROR: 未找到 uv.lock ({root})", file=_sys.stderr)
        return 2
    uv = shutil.which("uv")
    if uv is None:
        print("[deps-sync] ERROR: 未找到 uv, 无法按 pyproject.toml + uv.lock 校验导出清单", file=_sys.stderr)
        return 2

    issues: list[str] = []

    # 1. 三份导出清单必须与 uv export 一致 (pyproject.toml + uv.lock 单源)
    exports = (
        ("backend/requirements/base.txt", base_txt, ["--no-extra", "worker"]),
        ("backend/requirements/dev.txt", dev_txt, ["--extra", "dev"]),
        ("worker/requirements.txt", worker_txt, ["--extra", "worker"]),
    )
    with tempfile.TemporaryDirectory(prefix="gaf-deps-sync-") as tmp_dir:
        for rel, actual, extra_args in exports:
            expected_file = Path(tmp_dir) / Path(rel).name
            cmd = [
                uv, "export", "--no-hashes", "--no-annotate",
                "--no-emit-project", "--no-dev", *extra_args,
                "-o", str(expected_file),
            ]
            proc = subprocess.run(
                cmd, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace"
            )
            if proc.returncode != 0:
                issues.append(f"uv export 失败 ({rel}): {(proc.stderr or proc.stdout).strip()}")
                continue
            expected = parse_req(expected_file)
            actual_deps = parse_req(actual)
            issues += _diff(f"uv export ({rel})", expected, rel, actual_deps)

    # 3. pyproject version ⟷ app_info.py APP_VERSION (H22 手动同步点)
    app_info = root / "backend" / "config" / "app_info.py"
    py_ver = parse_pyproject_version(pyproject)
    app_ver = parse_app_info_version(app_info)
    if py_ver and app_ver and py_ver != app_ver:
        issues.append(
            f"pyproject version={py_ver} 与 app_info.py APP_VERSION={app_ver} 不一致 "
            "(需同时更新 — H22 single source of truth)"
        )

    # 4. env 变量文档化 (N197/TD-334 补充)
    env_tpl = parse_env_template(root / ".env.example")
    prod_tpl = parse_env_template(root / "deploy" / "env.prod.example")
    env_reads = collect_env_reads(root)
    # 4a. 代码读取但 .env.example 未声明 (排除系统/内部白名单)
    for v in sorted(env_reads - env_tpl - SYS_ENV_WHITELIST):
        issues.append(f"代码读取 env 变量 {v} 但 .env.example 未声明 (新增变量须文档化)")
    # 4b. prod 模板变量但 .env.example 未声明 (排除内部白名单)
    for v in sorted(prod_tpl - env_tpl - SYS_ENV_WHITELIST):
        issues.append(f"deploy/env.prod.example 变量 {v} 但 .env.example 未声明")

    if issues:
        print("[deps-sync] 依赖清单漂移 (单源 pyproject.toml + uv.lock — 修复: 运行 uv export 重新生成导出清单):")
        for it in issues:
            print(f"  ❌ {it}")
        if args.no_fail:
            print("[deps-sync] --no-fail: 仅警告, exit 0")
            return 0
        return 1

    print("[deps-sync] OK: 导出清单与 pyproject.toml + uv.lock 一致")
    return 0


if __name__ == "__main__":
    _sys.exit(main())
