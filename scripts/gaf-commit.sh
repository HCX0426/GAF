#!/bin/bash
# gaf-commit.sh — v8.3.1 commit wrapper for the GAF knowledge system.
#
# Wraps `git commit` to:
#   1. Verify that a session is active (24h TTL, cross-platform binding).
#   2. Refuse `--no-verify` outright — no bypass path exists.
#      Authoritative: dev-skills/docs/code-standards.md「Git 提交操作纪律」.
#
# Exit codes:
#   0 — git commit succeeded (or nothing to commit, propagated).
#   1 — session missing / `--no-verify` refused / git commit failed.
#   2 — misuse (no args, etc.).

set -e

# Resolve repo root regardless of where the user invokes us from.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Resolve a usable Python interpreter (N188 conda gaf hard rule).
# Priority: $GAF_PYTHON env var > conda gaf env > PATH python.
# Avoids the Windows Store python stub (exit 9009) silently failing checks.
GAF_PYTHON_BIN="${GAF_PYTHON:-}"
if [[ -z "$GAF_PYTHON_BIN" ]]; then
    for candidate in \
        "$HOME/miniconda3/envs/gaf/bin/python" \
        "$HOME/miniconda3/envs/gaf/python.exe" \
        "/d/code/environment/conda/envs/gaf/python.exe" \
        "/c/Users/$USERNAME/miniconda3/envs/gaf/python.exe"; do
        if [[ -x "$candidate" ]]; then
            GAF_PYTHON_BIN="$candidate"
            break
        fi
    done
fi
if [[ -z "$GAF_PYTHON_BIN" ]]; then
    GAF_PYTHON_BIN="python"
fi

SESSION_FILE="$REPO_ROOT/.trash/.gaf_session_active"

# ---------------------------------------------------------------------------
# 0. Argument sanity
# ---------------------------------------------------------------------------
if [[ $# -eq 0 ]]; then
    echo "❌ gaf-commit.sh requires git commit args (use -- for separator)."
    echo "   example: gaf scripts/gaf-commit.sh -m 'fix: ...'"
    exit 2
fi

# ---------------------------------------------------------------------------
# 1. Session active check (N58 cross-platform binding)
# ---------------------------------------------------------------------------
if [[ ! -f "$SESSION_FILE" ]]; then
    echo "❌ .trash/.gaf_session_active missing: $SESSION_FILE"
    echo "   请先: bash scripts/gaf_init.sh"
    exit 1
fi

if ! "$GAF_PYTHON_BIN" scripts/bootstrap/check_session_active.py --check >/dev/null 2>&1; then
    echo "❌ session 验证失败"
    echo "   请重新: bash scripts/gaf_init.sh"
    exit 1
fi

# ---------------------------------------------------------------------------
# 2. --no-verify 拦截（禁止绕过门禁）
# ---------------------------------------------------------------------------
# 提交失败必须根因修复后重试；没有「说明原因即可绕过」的通道。
for arg in "$@"; do
    if [[ "$arg" == "--no-verify" ]]; then
        echo "❌ 禁止 --no-verify：门禁失败必须根因修复后重试。"
        echo "   权威: dev-skills/docs/code-standards.md「Git 提交操作纪律」"
        echo "   先看完整报错定位原因；不要为了通过而改判据或跳过检查。"
        exit 1
    fi
done



# ---------------------------------------------------------------------------
# 3. Hand off to git commit
# ---------------------------------------------------------------------------
exec git commit "$@"
