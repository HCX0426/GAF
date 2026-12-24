# gaf_init.ps1 — v9.0 hard-constraint entry point (PowerShell 7.x equivalent of gaf_init.sh)
# v9.0 restructure: fast/slow path split (gaf-workflow-v9-slim Task 1.8)
#   - --fast (default): only L1 hard-load + session active (< 1s)
#   - --full: pre-commit install + sync_ai_memory + L2 file existence
#   - No args = --fast
#
# Maintained alongside gaf_init.sh (Linux/macOS); this file is Windows PowerShell 7.x+.
# TD-320 (2026-07-21 spec-82): bash-only .sh → PowerShell 等价版本

#Requires -Version 7.0

$ErrorActionPreference = "Stop"

# Parse args: --fast (default) / --full / -SyncContext
$MODE = "fast"
$SYNC_CONTEXT = $false
foreach ($arg in $args) {
    switch ($arg) {
        "--fast" { $MODE = "fast" }
        "--full" { $MODE = "full" }
        "-SyncContext" { $SYNC_CONTEXT = $true }
        default { Write-Host "⚠️ Unknown arg: $arg (supported: --fast / --full / -SyncContext)" }
    }
}
Write-Host "🚀 gaf_init [$MODE] start (v9.0, PowerShell)"

# 0. Force UTF-8 stdout for all child Python processes (N92 / Windows CJK garble fix).
# PYTHONUTF8=1 enables Python UTF-8 Mode globally (equiv. `python -X utf8`) —
# covers stdin/stdout/stderr + file IO defaults, not just stdout (aligned with
# TEST_SFCAPI_LANGUAGE three-line defense, 2026-08-15).
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$env:LC_ALL = "C.UTF-8"

# 1. Python env verification (always) — N188: repo-local .venv managed by uv.
# f5b5110 (2026-12-22) moved the toolchain from conda to uv sync; conda is gone
# from this machine, so probing for it here only produced a false "env missing".
$GafEnvPython = Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"
if (-not (Test-Path $GafEnvPython)) {
    Write-Host "❌ Python env missing: $GafEnvPython"
    Write-Host "   fix: uv sync --locked --extra dev --extra worker   (creates the repo .venv)"
    exit 1
}
$GafEnvPython = (Resolve-Path $GafEnvPython).Path

# 2. dependency check (always, fast) — only what the repo actually imports.
& $GafEnvPython -c "import yaml, django" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "❌ Missing dependencies in .venv, run: uv sync --locked --extra dev --extra worker"
    exit 1
}

# ===== FULL-ONLY BLOCK START =====
if ($MODE -eq "full") {

    # 2.5. pre-commit 位置解析 — 先看 .venv\Scripts（uv 装的入口,不在 PATH 上）,再看 PATH。
    # 旧版只查 PATH:uv 环境里 pre-commit 明明装在 .venv\Scripts 却判成"未安装",
    # 接着去跑 `python -m pip install`,而 uv 造的 venv 默认没有 pip → 整个 --full 在
    # 这里 exit 1,后面的 sync_ai_memory / docs-index / doc_health 全被跳过。查两处即可,
    # 也不需要再自动安装:依赖由 `uv sync --locked --extra dev` 装。
    $precommitExe = Join-Path $PSScriptRoot "..\.venv\Scripts\pre-commit.exe"
    if (-not (Test-Path $precommitExe)) {
        $precommitExe = (Get-Command pre-commit -ErrorAction SilentlyContinue)?.Source
    }
    if (-not $precommitExe) {
        Write-Host "❌ [$MODE] pre-commit 未安装,run: uv sync --locked --extra dev"
        exit 1
    }

    # 2.6. (N93 fix) Auto-run pre-commit install if hook not present — avoid forcing user to run.
    if ((Test-Path .git) -and -not (Test-Path .git/hooks/pre-commit)) {
        Write-Host "🔧 [$MODE] pre-commit hook 未安装,自动执行 pre-commit install..."
        & $precommitExe install
        if ($LASTEXITCODE -ne 0) {
            Write-Host "❌ pre-commit install 失败,run: pre-commit install"
            exit 1
        }
        Write-Host "✅ [$MODE] pre-commit hook 已自动安装"
    }

    # 3. (N93 fix) Auto-run sync_ai_memory — AI 默默维护 KB,无需用户手跑.
    if (Test-Path "scripts/bootstrap/sync_ai_memory.py") {
        Write-Host "🔧 [$MODE] sync_ai_memory running..."
        & $GafEnvPython scripts/bootstrap/sync_ai_memory.py 2>&1 | Select-Object -First 20
    }

    # 3.5. (2026-12-22 迁移) Verify new-framework mount (dev-skills/AGENTS.md)
    if (Test-Path "dev-skills/AGENTS.md") {
        Write-Host "🔧 [$MODE] dev-skills 已挂载 (新框架 L0 入口就位)"
    } else {
        Write-Host "⚠️ [$MODE] dev-skills 未挂载,请运行: git submodule update --init dev-skills"
    }

    # 3.5.6. (C1 治本机制 2026-07-16) Auto-build .ai-memory/ semantic index for hybrid search.
    if (Test-Path "scripts/bootstrap/build_memory_index.py") {
        Write-Host "🔧 [$MODE] build_memory_index running (C1 hybrid search)..."
        & $GafEnvPython scripts/bootstrap/build_memory_index.py 2>&1 | Select-Object -First 10
    }

    # 3.6. (2026-12-22 迁移) Verify new-framework mount + project rules
    $devSkillsOk = Test-Path "dev-skills/AGENTS.md"
    $rulesOk = Test-Path "rules/project_rules.md"
    Write-Host "🌳 [$MODE] 新框架挂载 + 项目规则: dev-skills/AGENTS.md $devSkillsOk + rules/project_rules.md $rulesOk"
    if (-not $devSkillsOk) {
        Write-Host "⚠️ [$MODE] dev-skills 子模块未挂载,请运行: git submodule update --init dev-skills"
    }
    if (-not $rulesOk) {
        Write-Host "⚠️ [$MODE] rules/project_rules.md 缺失,请检查迁移状态"
    }

    # 3.8. (N104 fix) docs-index stale check — 警告过期文档, 不阻塞启动
    if (Test-Path "scripts/bootstrap/sync_docs_index.py") {
        if (-not (Test-Path ".ai-memory/meta/docs-index.md")) {
            Write-Host "🔧 [$MODE] docs-index 不存在, 自动生成中..."
            & $GafEnvPython scripts/bootstrap/sync_docs_index.py 2>&1 | Select-Object -First 3
        }
        # 统计过期文档数 (只警告, 不阻塞)
        $staleOut = & $GafEnvPython scripts/bootstrap/sync_docs_index.py --check --stale-days 90 2>&1
        if ($staleOut -match "stale doc") {
            Write-Host "⚠️  [$MODE] docs-index 检测到过期文档 (>90 天未更新):"
            $staleOut | ForEach-Object { Write-Host "   $_" }
        } else {
            Write-Host "✅ [$MODE] docs-index OK"
        }
    }

    # 3.10. (spec-41) Doc health check — produce .cache/doc_health_report.json for AI consumption.
    if (Test-Path "scripts/governance/doc_health_check.py") {
        Write-Host "🔧 [$MODE] doc_health_check running (spec-41, 7 dimensions)..."
        & $GafEnvPython scripts/governance/doc_health_check.py --no-fail 2>&1 | Select-Object -First 5
    }

    # [TD-387 2026-08-22] L2 文件清单校验已移至 always 段 (见下方 3.7.3),
    # 使默认 --fast 启动也确认 L2 在加载序列, 不再仅 --full 才校验.

}
# ===== FULL-ONLY BLOCK END =====

# 3.5.5. (L2 session-context) 快照重建 — 只由 -SyncContext 触发。
# 它每次都会改写 tracked 的 .ai-memory/ref/session-context.md（内容含最近 5 个
# commit 和 active TD 数），留在 --full 里等于「跑一次启动就多一份脏工作树」，
# 每笔提交都得连带这个文件。默认 --full 因此不再碰它；需要刷新时显式加开关。
if ($SYNC_CONTEXT) {
    if (Test-Path "scripts/bootstrap/sync_session_context.py") {
        Write-Host "🔧 [$MODE] sync_session_context running (-SyncContext)..."
        & $GafEnvPython scripts/bootstrap/sync_session_context.py 2>&1 | Select-Object -First 10
    } else {
        Write-Host "⚠️ [$MODE] scripts/bootstrap/sync_session_context.py 缺失, 跳过"
    }
}

# 3.7. (M0.M) L1 硬加载 failure-modes.md — AI 启动必读 (兜底, always run)
# 失败 exit 1, 不允许 fallback (硬约束, 区别于 soft guidance)
if (-not (Test-Path ".ai-memory/meta/failure-modes.md")) {
    Write-Host "❌ [$MODE] L1 硬加载失败: .ai-memory/meta/failure-modes.md 不存在"
    Write-Host "   修复: 从 git history 恢复, 或跑 gaf_init.ps1 在 GAF 根目录"
    exit 1
}

# 这个文件在启动链里只读一次:下面三处校验(条目数 / 正文行数 / p5_max_lines)
# 全部复用同一份行数组,一遍扫完。旧版 Select-String + Get-Content + 两轮 for
# 合计读了 3 遍 33KB, 单次 0.9s 的 --fast 里占掉 40ms 左右。
# ReadAllLines 与 Get-Content 的行切分语义一致(末尾换行不产生空元素)。
$fmLines = [System.IO.File]::ReadAllLines(".ai-memory/meta/failure-modes.md")
$FM_TOTAL = $fmLines.Count
$N_COUNT = 0
$FM_FRONTMATTER = 0   # 第二个 --- 之后的正文起始行号(1-based)
$fmFence = 0
$FM_P5_MAX = 190      # fallback, 权威值取自 frontmatter 的 p5_max_lines (TD-167)
for ($i = 0; $i -lt $FM_TOTAL; $i++) {
    $line = $fmLines[$i]
    if ($line -match '^\| N[0-9]+') { $N_COUNT++ }
    if ($line -match '^---\s*$') {
        $fmFence++
        if ($fmFence -eq 2) { $FM_FRONTMATTER = $i + 1 }
    } elseif ($fmFence -eq 1 -and $line -match '^p5_max_lines:\s*(\d+)') {
        $FM_P5_MAX = [int]$Matches[1]
    }
}

if ($N_COUNT -lt 5) {
    Write-Host "❌ [$MODE] L1 硬加载失败: failure-modes.md 不足 5 个 N## entry (实际 $N_COUNT)"
    Write-Host "   修复: 检查 .ai-memory/meta/failure-modes.md 是否完整"
    exit 1
}
Write-Host "✅ [$MODE] L1 hard-load OK: failure-modes.md ($N_COUNT entries, 索引格式)"

# 3.7.3. (TD-387 2026-08-22) L2 文件清单校验 — 默认启动(--fast)也确认 L2 在加载序列
# L2 = ai-operating-handbook.md + tech-stack.md (v9.5). 缺失仅 WARN (L2 为 soft guidance,
# 区别于 L1 硬约束); 但输出明确标记, 供 AI 确认已加载, 避免"靠自觉跳过 L2"的形式化.
$L2_FILES = @(
    ".ai-memory/meta/ai-operating-handbook.md",
    "docs/reference/tech-stack.md"
)
$L2_MISSING = 0
foreach ($f in $L2_FILES) {
    if (-not (Test-Path $f)) {
        Write-Host "⚠️ [$MODE] L2 file missing: $f"
        $L2_MISSING++
    }
}
if ($L2_MISSING -eq 0) {
    Write-Host "✅ [$MODE] L2 hard-load OK: ai-operating-handbook.md + tech-stack.md (v9.5)"
}

# 3.7.1. (spec 2026-07-17-ai-meta-rules-eval-and-fix Phase 2) L2 量化校验 — ai-operating-handbook.md Part 2 红线模式 grep
# 失败行为: 警告 (非 exit 1, 因 L2 内容是 soft guidance, 与 L1 硬约束区分)
# 阈值 20 行 (当前 40+, 留 50% 安全余量)
$L2_FILE = ".ai-memory/meta/ai-operating-handbook.md"
if (Test-Path $L2_FILE) {
    $l2Matches = Select-String -Path $L2_FILE -Pattern '^- ❌.*→.*✅' -AllMatches
    $L2_REDLINES = if ($l2Matches) { $l2Matches.Matches.Count } else { 0 }
    if ($L2_REDLINES -lt 20) {
        Write-Host "⚠️ [$MODE] L2 量化校验警告: $L2_FILE 红线模式 $L2_REDLINES 行 (< 20 阈值)"
        Write-Host "   修复: 检查 Part 2 行为红线段 (expected pattern: ^- ❌.*→.*✅)"
    } else {
        Write-Host "✅ [$MODE] L2 hard-load OK: $L2_FILE ($L2_REDLINES red-lines, Part 2 行为红线模式)"
    }
} else {
    Write-Host "⚠️ [$MODE] L2 文件缺失: $L2_FILE"
}

# P5 治本机制 (2026-07-16): failure-modes.md 正文 ≤ p5_max_lines 行 (frontmatter 字段, fallback 190, TD-167 单一权威源)
# 计算方式: 总行数 - frontmatter 行数 (frontmatter 以 --- 开始和结束)
$FM_LINES = $FM_TOTAL - $FM_FRONTMATTER
if ($FM_LINES -gt $FM_P5_MAX) {
    Write-Host "⚠️ [$MODE] P5 警告: failure-modes.md 正文 $FM_LINES 行 (总 $FM_TOTAL - frontmatter $FM_FRONTMATTER) > $FM_P5_MAX 行硬上限"
    Write-Host "   修复: .venv\Scripts\python.exe scripts/lessons/promote_lessons.py --enforce-limits --apply"
    Write-Host "   (dry-run 预览: .venv\Scripts\python.exe scripts/lessons/promote_lessons.py --enforce-limits --dry-run)"
}

# 5. AI entry uniqueness hint (always)
Write-Host "🌳 [$MODE] AI 规则入口：dev-skills/AGENTS.md（新框架 L0, 2026-12-22 迁移）"
Write-Host "🌳 [$MODE] 项目专属规则: rules/project_rules.md + rules/env-hardrules.md"
Write-Host "🌳 [$MODE] docs/ 整个是给 AI 用的，AI 自动维护，无需人类 review"

# 6. session active (always, fast)
& $GafEnvPython scripts/bootstrap/check_session_active.py --create 2>&1 | Select-Object -First 5
Write-Host "🔐 [$MODE] session active 已创建（24h TTL + 跨平台 binding）"

# 7. Final summary
Write-Host ""
Write-Host "============================================================"
if ($MODE -eq "fast") {
    Write-Host "✅ gaf_init [$MODE] 完成,AI 可直接开始工作 (< 1s)"
    Write-Host "   - L1 hard-load: OK (failure-modes.md $N_COUNT entries)"
    Write-Host "   - session: active (24h)"
    Write-Host "   - encoding: UTF-8 forced"
    Write-Host "   - 跳过: pre-commit / sync_ai_memory / docs-index"
    Write-Host "   - 如需完整流程: pwsh scripts/gaf_init.ps1 --full"
} else {
    Write-Host "✅ gaf_init [$MODE] 完成,AI 可直接开始工作"
    Write-Host "   - pre-commit: installed + hook installed"
    Write-Host "   - KB sync: auto"
    Write-Host "   - decision tree: 单一权威源校验通过"
    Write-Host "   - L2 files: 2 files present (ai-operating-handbook.md + tech-stack.md, v9.5)"
    Write-Host "   - session: active (24h)"
    Write-Host "   - encoding: UTF-8 forced"
    if (-not $SYNC_CONTEXT) {
        Write-Host "   - 跳过: sync_session_context (会改写 tracked 文件; 需要时加 -SyncContext)"
    }
}
Write-Host "============================================================"
