"""
GAF 环境验证脚本
检查所有依赖是否就绪：Python / Node.js / npm / Git
Redis 是可选件（缺省 GAF_CHANNEL_LAYER=auto，探不到就降级为进程内 channel
layer），只报 WARN，不计入失败。
"""
# Bootstrap: make scripts/ importable when this file lives in a subdir.
import sys as _sys
from pathlib import Path as _Path
_SCRIPTS_DIR = _Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in _sys.path:
    _sys.path.insert(0, str(_SCRIPTS_DIR))

import io
import shutil
import subprocess
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

PASS = "[OK]"
FAIL = "[FAIL]"
WARN = "[WARN]"


def check_command(name: str, cmd: str, min_version: str = None, version_flag: str = "--version") -> dict:
    """检查命令是否可用及版本是否符合要求"""
    result = {
        "name": name,
        "available": False,
        "version": None,
        "status": f"{FAIL} 未找到 {cmd}",
        "optional": False,
    }
    exe = shutil.which(cmd)
    if not exe:
        result["status"] = f"{FAIL} 未找到 {cmd}, 请安装后重试"
        return result
    result["available"] = True
    try:
        output = subprocess.run(
            [cmd, version_flag], capture_output=True, text=True, encoding="utf-8", timeout=10
        )
        version_str = (output.stdout or output.stderr).strip()
        result["version"] = version_str.split("\n")[0]
        result["status"] = f"{PASS} {result['version']}"
    except Exception as e:
        result["status"] = f"{WARN} 已安装但无法获取版本: {e}"
    return result


REPO_ROOT = _Path(__file__).resolve().parents[2]


def check_venv() -> dict:
    """检查仓库内 .venv 是否已建好 (N188 唯一解释器口径; 工具链是 uv, 不是 conda)"""
    result = {"name": "repo .venv", "available": False, "status": f"{FAIL} 未创建", "optional": False}
    venv_python = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
    if not venv_python.exists():
        venv_python = REPO_ROOT / ".venv" / "bin" / "python"
    if venv_python.exists():
        result["available"] = True
        result["status"] = f"{PASS} {venv_python}"
    else:
        result["status"] = (
            f"{FAIL} {venv_python} not found, run: uv sync --locked --extra dev --extra worker"
        )
    return result


def check_redis_connection(url: str = "localhost", port: int = 6379) -> dict:
    """检查 Redis 是否可连接.

    Redis 是非必需项: backend 默认 ``GAF_CHANNEL_LAYER=auto``, 探不到就降级为
    进程内 channel layer (memory broker 同理), 单机单进程够用。所以连不上只报
    WARN, ``optional=True`` 让它不进 failed 清单 —— 换台没装 Redis 的机器
    不该把环境检查判红。
    """
    result = {"name": "Redis", "available": False, "status": f"{WARN} not connected", "optional": True}
    try:
        import socket
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(3)
        sock.connect((url, port))
        sock.close()
        result["available"] = True
        result["status"] = f"{PASS} connected ({url}:{port})"
    except Exception:
        result["status"] = (
            f"{WARN} not reachable ({url}:{port}) — 可选件, 跳过即可: backend 会"
            "降级为进程内 channel layer (GAF_CHANNEL_LAYER=auto)"
        )
    return result


def main():
    """运行所有环境检查"""
    print("=" * 50)
    print("  GAF Environment Check")
    print("=" * 50)
    print()

    checks = [
        check_venv(),
        check_command("Python", sys.executable, version_flag="--version"),
        check_command("Node.js", "node"),
        check_command("npm", "npm"),
        check_command("Git", "git"),
        check_redis_connection(),
    ]

    print(f"{'Check':<25} {'Status'}")
    print("-" * 60)
    for check in checks:
        print(f"{check['name']:<25} {check['status']}")

    print()
    # optional=True 的项 (Redis) 连不上只算 WARN, 不算失败。
    failed = [c for c in checks if not c["available"] and not c.get("optional")]
    if failed:
        names = ", ".join(c["name"] for c in failed)
        print(f"{FAIL} {len(failed)} check(s) failed ({names}), please install missing dependencies")
        return 1
    warned = [c for c in checks if not c["available"] and c.get("optional")]
    if warned:
        names = ", ".join(c["name"] for c in warned)
        print(f"{WARN} 可选件未就绪 ({names}) — 不影响单机运行")
    print(f"{PASS} All required environment checks passed!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
