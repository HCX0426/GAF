<#
.SYNOPSIS
    为安装包铺好便携 Python 运行时 (runtime/)。

.DESCRIPTION
    Electron 安装包不能假定目标机器装了 Python, 所以把解释器 + 依赖整份带上。
    选 python-build-standalone (PBS) 而不是 PyInstaller 冻结: 后端要 import
    cv2 / chromadb / onnxruntime / pywin32, 冻结后这几个经常找不到自己的 .pyd
    和模型文件, 打出来的包换台机器就崩。PBS 就是一个解压即用的 Python, 跑的是
    和开发机同一套 wheel。

    依赖版本跟 uv.lock 走 (不是 pip install 现解析): 安装包里跑的东西必须和
    门禁验过的一致, 否则"本机能跑、别人机器上炸"。

    产物布局 (对应 desktop/src/main/backend.ts 的 resolveRuntimeLayout):
        runtime/python/python.exe     PBS 解释器
        runtime/python/Lib/site-packages/   依赖 (uv export 后装进解释器自身)

    为什么装进解释器自己的 Lib\site-packages 而不是旁边单开一个目录再用
    PYTHONPATH 注入: .pth 文件只在解释器自身的 site-packages 里被执行。
    pywin32 的 win32api / win32gui 全靠 pywin32.pth 把 win32、win32\lib、
    pythonwin 三个子目录加进 sys.path 并跑 pywin32_bootstrap; 通过 PYTHONPATH
    注入时 .pth 被忽略, import win32api 直接 DLL load failed。Windows 上的
    窗口发现与截图全走 pywin32, 注入式布局在安装版上必崩。

    重复执行是幂等的。

.PARAMETER Force
    连解释器一起重下 (升级 Python 版本时用)。

.EXAMPLE
    pwsh scripts/build-runtime.ps1
#>
[CmdletBinding()]
param(
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$RootDir = Split-Path -Parent $PSScriptRoot
$RuntimeDir = Join-Path $RootDir 'runtime'
$PythonDir = Join-Path $RuntimeDir 'python'
# 依赖装进解释器自身的 Lib\site-packages: 只有这里才会执行 .pth (pywin32
# 依赖它注册 win32 / win32\lib / pythonwin)。代价是这份目录里 PBS 自带的
# pip/setuptools 与装出来的依赖混在一起 —— 反正整个 runtime/ 都是构建产物,
# 不需要分辨。
$SitePackages = Join-Path $PythonDir 'Lib\site-packages'

# PBS 版本与 Python 版本: 对齐 pyproject.toml 的 requires-python 和 CI 的 3.12。
$PbsVersion = '20241206'
$PyVersion = '3.12.8'
$PyTag = "cpython-$PyVersion+$PbsVersion-x86_64-pc-windows-msvc-install_only.tar.gz"
$PbsUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/$PbsVersion/$PyTag"

function Write-Step([string]$Message) {
    Write-Host "[runtime] $Message" -ForegroundColor Cyan
}

# ------------------------------------------------------------------ 解释器
$PythonExe = Join-Path $PythonDir 'python.exe'
if ($Force -or -not (Test-Path $PythonExe)) {
    Write-Step "下载便携 Python $PyVersion ..."
    if (-not (Test-Path $RuntimeDir)) {
        New-Item -ItemType Directory -Path $RuntimeDir -Force | Out-Null
    }
    $TarPath = Join-Path $RuntimeDir $PyTag
    if (-not (Test-Path $TarPath)) {
        Invoke-WebRequest -Uri $PbsUrl -OutFile $TarPath -UseBasicParsing
    }

    Write-Step "解压到 $PythonDir ..."
    # PBS 的 tar 顶层就是 python/ 目录, 直接解到 runtime/ 即可
    tar -xzf $TarPath -C $RuntimeDir
    Remove-Item $TarPath -Force

    if (-not (Test-Path $PythonExe)) {
        throw "解压后仍找不到 $PythonExe —— 下载包结构可能变了, 检查 $PbsUrl"
    }
} else {
    Write-Step "解释器已存在, 跳过下载 ($PythonExe)"
}

# -------------------------------------------------------------------- 依赖
Write-Step "按 uv.lock 把运行时依赖装进便携解释器 (base + worker, 不含 dev) ..."
# 直接装到便携解释器的 Lib\site-packages, 不经过仓库的 .venv: 从 .venv 整目录拷会
# 顺带搬走开发专用的 .pth (a1_coverage / pytest-cov) 和绝对路径, 而且要先
# 用 --no-dev 重写 .venv 才能保证拷贝面干净 —— 构建脚本不该改动开发环境。
#
# uv export 先把锁文件摊成 requirements.txt, 再用便携解释器自己的 pip 装:
# 目标机跑的是 3.12.x, 而锁文件里可能有仅对其它版本生效的 marker, 让 pip
# 在这个解释器上求值, 装出来的就是它实际需要的集合。
$UvExe = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $UvExe) {
    throw "找不到 uv。先跑 scripts/setup-dev-env.ps1, 或装 https://docs.astral.sh/uv/"
}

# --no-dev 只导运行时依赖; --extra worker 是运行必需的 (adbutils/mss/
# uiautomation); ocr-paddle 是可选重依赖, 不进安装包。
$ReqFile = Join-Path $RuntimeDir 'requirements-runtime.txt'
& $UvExe export --locked --no-dev --extra worker --no-emit-project `
    --format requirements.txt -o $ReqFile
if ($LASTEXITCODE -ne 0) {
    throw "uv export 失败 (exit=$LASTEXITCODE)"
}

Write-Step "安装依赖到 $SitePackages ..."
# 用便携解释器自己的 pip 装到一个一次性 venv, 再把 site-packages 搬出来:
# --target 装到解释器自身的 Lib\site-packages 会让 pip 反复重装自己, 而
# venv 只带一份干净的 Lib\site-packages, 不掺 Scripts/ 壳。
$StageVenv = Join-Path $RuntimeDir '_stage'
if (Test-Path $StageVenv) {
    [System.IO.Directory]::Delete($StageVenv, $true)
}
& $PythonExe -m venv $StageVenv
if ($LASTEXITCODE -ne 0) {
    throw "建临时 venv 失败 (exit=$LASTEXITCODE)"
}
$StageSite = Join-Path $StageVenv 'Lib\site-packages'
& (Join-Path $StageVenv 'Scripts\python.exe') -m pip install `
    --no-warn-script-location --disable-pip-version-check --no-input `
    -r $ReqFile
if ($LASTEXITCODE -ne 0) {
    throw "依赖安装失败 (exit=$LASTEXITCODE)"
}

# 用本次锁文件导出的完整集合替换 site-packages。只做覆盖复制会让已经从
# pyproject/uv.lock 删除的包永久留在便携运行时里，安装包也无法反映当前依赖。
# 临时 venv 自带 pip，足以保留安装版运行时需要的解释器工具。
if (Test-Path $SitePackages) {
    [System.IO.Directory]::Delete($SitePackages, $true)
}
New-Item -ItemType Directory -Path $SitePackages -Force | Out-Null
Copy-Item (Join-Path $StageSite '*') $SitePackages -Recurse -Force
[System.IO.Directory]::Delete($StageVenv, $true)
[System.IO.File]::Delete($ReqFile)

# 旧布局 (runtime/site-packages + PYTHONPATH 注入) 的残留目录: 里面还有一份
# 依赖副本, 不删会让安装包白白多占几百 MB。
$LegacySite = Join-Path $RuntimeDir 'site-packages'
if (Test-Path $LegacySite) {
    [System.IO.Directory]::Delete($LegacySite, $true)
    Write-Step "已清理旧布局的 runtime/site-packages"
}

# 自检必须模拟安装包里的真实调用方式 (解释器自己的 site-packages), 不能只看 venv。
$env:PYTHONPATH = ''

# ------------------------------------------------------------------- 自检
Write-Step "自检: 关键依赖能否 import ..."
# win32api / win32gui 单独列出来: 它们走 pywin32 的 .pth 注册, 布局一错就
# DLL load failed —— 这正是本脚本曾经踩过的坑, 必须留在自检里防回归。
$Probe = 'import django, celery, channels, daphne, cv2, adbutils, chromadb; ' +
    'import win32api, win32gui, win32con; ' +
    'print("runtime ok", django.VERSION)'
& $PythonExe -c $Probe
if ($LASTEXITCODE -ne 0) {
    throw "运行时自检失败: 装出来的依赖缺关键包"
}

$SizeMb = [math]::Round(((Get-ChildItem $RuntimeDir -Recurse -File |
    Measure-Object -Property Length -Sum).Sum / 1MB), 1)
Write-Step "完成, runtime/ 共 $SizeMb MB"
