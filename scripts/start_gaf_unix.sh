#!/usr/bin/env bash
set -e

echo "============================================"
echo "  GAF 一键启动脚本"
echo "============================================"
echo ""

GAF_ROOT="$(cd "$(dirname "$0")" && pwd)"
START_DESKTOP=false
if [ "${2:-}" = "--with-desktop" ]; then
    START_DESKTOP=true
fi
if [ "${1:-}" = "--with-desktop" ]; then
    START_DESKTOP=true
fi

echo "[桌面] $START_DESKTOP"
echo ""

# 检查 .env 文件
if [ ! -f "$GAF_ROOT/.env" ]; then
    echo "[配置] .env 文件不存在，从模板创建..."
    cp "$GAF_ROOT/.env.example" "$GAF_ROOT/.env"
    echo "[配置] .env 已创建，请按需修改后重新运行"
fi

# 检查仓库 .venv (N188: uv sync 产物, 不再用 conda)
echo "[检查] 仓库 .venv..."
VENV_PY="$GAF_ROOT/.venv/bin/python"
[[ -x "$VENV_PY" ]] || VENV_PY="$GAF_ROOT/.venv/Scripts/python.exe"
if ! "$VENV_PY" --version >/dev/null 2>&1; then
    echo "[错误] 仓库 .venv 不存在，请先运行: uv sync --locked --extra dev --extra worker"
    exit 1
fi

# 检查 Redis
echo "[检查] Redis..."
if command -v redis-server >/dev/null 2>&1; then
    if ! redis-cli ping >/dev/null 2>&1; then
        echo "[启动] Redis 服务..."
        redis-server --daemonize yes
        sleep 2
    else
        echo "[OK] Redis 已运行"
    fi
else
    echo "[警告] 未找到 redis-server，Redis 不会启动"
    echo "       装一个: apt install redis-server / brew install redis，或直接把 redis-server 放进 PATH"
fi

# 数据库迁移
if [ -f "$GAF_ROOT/backend/manage.py" ]; then
    echo "[迁移] 数据库迁移..."
    cd "$GAF_ROOT/backend"
    "$VENV_PY" manage.py migrate --noinput 2>/dev/null || true
    cd "$GAF_ROOT"
fi

# 启动后端 (只监听 loopback: 单机工具, 不对局域网/公网暴露)
echo "[启动] Django 后端 (127.0.0.1)..."
if [ -f "$GAF_ROOT/backend/manage.py" ]; then
    cd "$GAF_ROOT/backend"
    "$VENV_PY" manage.py runserver 127.0.0.1:8000 &
    BACKEND_PID=$!
    cd "$GAF_ROOT"
fi

# 启动 Worker (目录名 worker/; REST 路由仍叫 /agents/, 见 README 术语表)
echo "[启动] GAF Worker..."
if [ -f "$GAF_ROOT/worker/src/__main__.py" ]; then
    cd "$GAF_ROOT/worker"
    # N188: 环境归一化 — 统一仓库 .venv (uv sync), 废弃 conda env gaf / venv gaf-agent
    "$VENV_PY" -m src &
    WORKER_PID=$!
    cd "$GAF_ROOT"
fi

# 启动前端
if [ -f "$GAF_ROOT/frontend/package.json" ]; then
    echo "[启动] React 前端..."
    cd "$GAF_ROOT/frontend"
    [ ! -d "node_modules" ] && npm install
    npm run dev &
    FRONTEND_PID=$!
    cd "$GAF_ROOT"
fi

# 启动桌面（默认跳过；使用 --with-desktop 启用）
if [ "$START_DESKTOP" = "true" ]; then
    if [ -f "$GAF_ROOT/desktop/package.json" ]; then
        echo "[启动] Electron 桌面..."
        cd "$GAF_ROOT/desktop"
        [ ! -d "node_modules" ] && npm install
        npm run dev &
        DESKTOP_PID=$!
        cd "$GAF_ROOT"
    fi
else
    echo "[跳过] Electron 桌面（使用 --with-desktop 启用）"
fi

# 从 .env 读取端口（默认 8000 / 5173）
_BACKEND_PORT=$(grep -oP '^BACKEND_PORT=\K\d+' "$GAF_ROOT/.env" 2>/dev/null || echo "8000")
_FRONTEND_PORT=$(grep -oP '^FRONTEND_PORT=\K\d+' "$GAF_ROOT/.env" 2>/dev/null || echo "5173")

echo ""
echo "============================================"
echo "  GAF 启动完成！"
echo "  后端: http://localhost:${_BACKEND_PORT}"
echo "  前端: http://localhost:${_FRONTEND_PORT}"
echo "  桌面: $START_DESKTOP（开发模式使用 --with-desktop 启用）"
echo "  Worker: ws://127.0.0.1:${_BACKEND_PORT}/${GAF_WS_AGENT_PATH:-ws/protocol/agents/}"
echo "============================================"
echo ""
echo "停止: 前台按 Ctrl+C; 后台起的用 pkill -f gaf 或 python scripts/gaf_daemon.py stop"
wait
