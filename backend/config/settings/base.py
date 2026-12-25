import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

from config.app_info import API_PREFIX, APP_ROUTES, APP_VERSION
from config.settings import runtime_defaults

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# 数据根 (库、截图、备份)。安装包形态由 Electron 壳注入 GAF_DATA_DIR
# (= %APPDATA%\GAF), 否则跟着安装目录走会出事: 覆盖安装整目录替换
# resources/, 卸载时 NSIS 删安装目录 —— 库和截图都会一起没。开发态不设,
# 仍用仓库根, 与 DEBUG_DIR 同一套取舍。
DATA_DIR = Path(os.getenv("GAF_DATA_DIR") or BASE_DIR)

# SQLite 不会自己建父目录: 首装时 %APPDATA%\GAF 还不存在, 直接连库会报
# "unable to open database file", migrate 第一步就死。开发态 DATA_DIR 就是
# 仓库根, exist_ok 让这条在已有目录上是空操作。
DATA_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(BASE_DIR.parent / ".env")

# 装到别人机器上时 .env 里大概率还是仓库里的占位密钥 —— 那是公开的, 等于
# 没有密钥。占位值一律换成首启生成的随机值并落盘到项目根 .secret_key, 用户
# 什么都不用改就能用; 想自带密钥仍可写 SECRET_KEY。详见 runtime_defaults。
SECRET_KEY = runtime_defaults.resolve_secret_key(
    os.getenv("SECRET_KEY"), BASE_DIR
)
# 单机安装形态: 只有「本机是否开着调试」一个开关, 没有 dev/prod 两套环境.
# DEBUG=True 时 daphne 会把静态文件与调试页一起交出去; 关掉即为正式运行.
# .env.example 默认 DEBUG=True (本机自用), 换机器装时按需改.
DEBUG = os.getenv("DEBUG", "False").lower() in ("true", "1", "yes")

ALLOWED_HOSTS = os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "config.apps.LazyDaphneConfig",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "django_filters",
    "django_celery_beat",
    "drf_spectacular",
    "channels",
    "accounts",
    "workers",
    "tasks",
    "resources",
    "monitors",
    "skills",
    "debug",
    # "qa" — 2026-08-04 合并到 gaf_ai
    "protocol",
    "notifications",
    "gamestate",
    "plugins",
    "scheduler",
    "pipeline",
    # "executions" — 2026-12-22: 空壳 app（仅 views/urls、无 models/migrations）
    # 已并入 tasks/analytics_views.py；URL 前缀仍由 executions/urls.py 挂载。
    "settings",
    # "search" — 2026-08-04 合并到 gaf_core.search
    "gaf_ai",
    # "i18n" — 2026-08-04 合并到 gaf_core.i18n
    # "tracing" — 2026-08-04 合并到 gaf_core.tracing
    "gaf_core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "gaf_core.tracing.middleware.TracingMiddleware",
    "gaf_core.middleware.PerfMiddleware",
    "gaf_core.middleware.UnifiedResponseMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": os.getenv("DB_ENGINE", "django.db.backends.sqlite3"),
        "NAME": os.getenv("DB_NAME", str(DATA_DIR / "db.sqlite3")),
        # 单机安装: SQLite + WAL, 本机并发 < 100 场景
        # WAL 模式: 读写并发不阻塞, 写性能 ~1000 TPS
        # synchronous=NORMAL: 崩溃时可能丢最后一两个事务, 单机可接受
        # busy_timeout=5000: 写锁等待 5s, 避免 SQLITE_BUSY 立即失败
        "OPTIONS": {
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000;",
            "transaction_mode": "IMMEDIATE",
        },
    }
}

# Cache — 进程内 LocMemCache. 单机安装不共享缓存, 无需外部缓存服务.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "gaf-cache",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

AUTH_USER_MODEL = "accounts.User"

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = True

# ---------- i18n Configuration (P-033 Phase 4) ----------
# Available languages for backend API responses (must match frontend i18n locales)
LANGUAGES = [
    ("zh-hans", "简体中文"),
    ("en", "English"),
    ("ja", "日本語"),
    ("ko", "한국어"),
]
# Translation files location: backend/locale/<lang>/LC_MESSAGES/django.po
LOCALE_PATHS = [BASE_DIR / "locale"]

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = DATA_DIR / "media"

# ---------- Debug directory (N194 归一化, 2026-07-28) ----------
# Root for ALL per-execution debug artifacts (backend + agent): run.log,
# structured.jsonl, screenshots/, meta.json, archives/.
#
# 归一化前: backend 写 <BASE_DIR>/debug/ (即 backend/debug/), agent 写 ./debug/
# (相对 CWD 飘忽). 两者不归一, 用户调试要跨多个根目录翻找.
#
# 归一化后: 统一到 d:/code/GAF/debug/. 每次执行一个目录:
#   <DEBUG_DIR>/<YYYYMMDD_HHMMSS>_<safe_task_name>_<exec_id_suffix8>/
#     ├── meta.json            # 用户可读元信息 (视角 B)
#     ├── run.log              # backend FileLogHandler
#     ├── structured.jsonl     # agent StructuredLogger
#     └── screenshots/{annotated,raw}/  # agent DebugImageSaver
#
# FileLogHandler reads this via getattr(settings, "DEBUG_DIR", "./debug")
# so unsetting here would fall back to "./debug" (relative to CWD) — keep
# it explicit so all deployments land in the same on-disk location.
#
# 默认使用 <项目根>/debug, 与 agent 侧 WorkerConfig.debug_dir 默认值对齐.
# BASE_DIR 是 backend/, 所以要 .parent 才能拿到项目根.
# 冻结态(装到 Program Files 等只读位置)改落 %LOCALAPPDATA%\GAF\debug,
# 否则日志目录建不出来. 通过 DEBUG_DIR 环境变量可覆盖.
DEBUG_DIR = os.getenv("DEBUG_DIR") or str(runtime_defaults.resolve_debug_dir(BASE_DIR))
# Archives subdir — derived from DEBUG_DIR unless explicitly overridden.
# cleanup_old_archives scans here for *.tar.gz older than 30 days.
DEBUG_ARCHIVE_DIR = os.getenv("DEBUG_ARCHIVE_DIR", os.path.join(DEBUG_DIR, "archives"))
# Archive retention — cleanup_old_archives deletes files older than this
# many days (spec §8.3 — default 30 days).
DEBUG_ARCHIVE_RETENTION_DAYS = int(os.getenv("DEBUG_ARCHIVE_RETENTION_DAYS", "30"))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ),
    "EXCEPTION_HANDLER": "gaf_core.exceptions.unified_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # H8 fix: enable global rate limiting to mitigate brute-force / credential
    # stuffing on auth endpoints and to protect the platform from runaway
    # authenticated clients. Per-IP anon bucket catches unauthenticated abuse;
    # per-user bucket catches authenticated abuse. Login endpoint adds a
    # stricter 'login' scoped throttle (see accounts/views.py login view).
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/min",
        # 600/min: 2026-08-28 full_routes 月度全量 E2E（80s 内 46 路由多请求）
        # 实测触发 429，调宽避免健康测试自造限流假红；登录端 login 仍 5/min。
        "user": "600/min",
        "login": "5/min",
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "GAF API",
    "DESCRIPTION": "Game Automation Framework API 文档",
    # H22 fix: source API doc version from app_info.APP_VERSION (single source
    # of truth) instead of a hardcoded "1.0.0" that drifted out of sync.
    "VERSION": APP_VERSION,
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SECURITY": [{"BearerAuth": []}],
    "APPEND_COMPONENTS": {
        "securitySchemes": {
            "BearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
            },
        },
    },
    # TD-268: resolve enum naming collisions for fields named "status"/"role"
    # that have different choice sets across models. drf-spectacular expects
    # keys = desired public enum names, values = dotted module path strings
    # pointing at the TextChoices subclass (see _load_enum_name_overrides in
    # drf_spectacular.plumbing).
    "ENUM_NAME_OVERRIDES": {
        # [pending, running, success, failed, cancelled] — chain execution status
        "ChainExecutionStatusEnum": "pipeline.models.TaskChainExecution.Status",
        # [online, offline, busy, idle] — worker heartbeat status
        "WorkerHeartbeatStatusEnum": "workers.models.Worker.Status",
        # [online, offline, busy, error] — device lifecycle status
        "DeviceStatusEnum": "workers.models.Device.Status",
        # [pending, running, completed, failed] — shared by ModelEvaluation
        # and AgentSession (gaf_ai); single override resolves the collision
        # since both use the same choice set.
        "AgentSessionStatusEnum": "gaf_ai.agent.models.AgentSession.Status",
        # [online, offline] — protocol WorkerSession (WebSocket connection state)
        "WorkerSessionStatusEnum": "protocol.models.WorkerSession.Status",
        # [pending, running, paused, success, failed, cancelled, force_terminated]
        "TaskExecutionStatusEnum": "tasks.models.TaskExecution.Status",
        # [pending, running, success, failed, skipped]
        "ExecutionStepStatusEnum": "tasks.models.ExecutionStep.Status",
        # [idle, running, stopped, error] — plugin sandbox lifecycle
        "PluginSandboxStatusEnum": "plugins.models.PluginSandbox.Status",
        # [init, running, paused, stopping, stopped, failed] — unattended session
        "UnattendedSessionStatusEnum": "scheduler.models.UnattendedSession.Status",
        # [viewer, operator, admin] — user role
        "UserRoleEnum": "accounts.models.User.Role",
    },
}

GAF_REMEMBER_ME_DAYS = int(os.getenv("GAF_REMEMBER_ME_DAYS", "30"))

GAF_APP_NAME = os.getenv("GAF_APP_NAME", "GAF")

# ── LLM configuration ──────────────────────────────────────────────
# Preferred provider is configured in DB (LLMConfig). Backup, local,
# and the API-key encryption key are env-driven so they can be kept
# out of the database and rotated without a migration.
#
# To enable API-key encryption at rest, generate a key with:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# and set it as GAF_LLM_API_KEY_ENCRYPTION_KEY in your .env. When unset,
# keys are stored as plaintext (backward compat — see settings/crypto.py).
GAF_LLM_API_KEY_ENCRYPTION_KEY = os.getenv("GAF_LLM_API_KEY_ENCRYPTION_KEY", "")

# Backup provider (used when the preferred DB-configured provider fails).
LLM_BACKUP_API_KEY = os.getenv("LLM_BACKUP_API_KEY", "")
LLM_BACKUP_PROVIDER = os.getenv("LLM_BACKUP_PROVIDER", "openai")
LLM_BACKUP_BASE_URL = os.getenv("LLM_BACKUP_BASE_URL", "")
LLM_BACKUP_MODEL = os.getenv("LLM_BACKUP_MODEL", "")

# Local provider (Ollama / vLLM on localhost — usually no API key needed).
LLM_LOCAL_BASE_URL = os.getenv("LLM_LOCAL_BASE_URL", "")
LLM_LOCAL_API_KEY = os.getenv("LLM_LOCAL_API_KEY", "")
LLM_LOCAL_PROVIDER = os.getenv("LLM_LOCAL_PROVIDER", "custom")
LLM_LOCAL_MODEL = os.getenv("LLM_LOCAL_MODEL", "llama3")

# Unified API response envelope. When enabled, all JSON responses are wrapped as
# { code, message, data }. P0-2 fix (AI 可调试性, 2026-07-27): default changed
# from False to True — consistent response structure lets AI classify errors
# by `code` field without parsing free-form error messages. Frontend
# api/client.ts response interceptor unwraps the envelope transparently, so
# existing frontend code keeps working with raw payloads. Set to False via
# env var only for legacy clients that expect DRF default format.
GAF_UNIFIED_RESPONSE_ENABLED = (
    os.getenv("GAF_UNIFIED_RESPONSE_ENABLED", "True").lower() in ("true", "1", "yes")
)

BACKEND_PORT = int(os.getenv("BACKEND_PORT", "8000"))
FRONTEND_PORT = int(os.getenv("FRONTEND_PORT", "5173"))
FRONTEND_URL = os.getenv("FRONTEND_URL", f"http://localhost:{FRONTEND_PORT}")

GITHUB_CLIENT_ID = os.getenv("GITHUB_CLIENT_ID", "")
GITHUB_CLIENT_SECRET = os.getenv("GITHUB_CLIENT_SECRET", "")
GITHUB_REDIRECT_URI = os.getenv("GITHUB_REDIRECT_URI", f"http://localhost:{BACKEND_PORT}/{API_PREFIX}/{APP_ROUTES['accounts']}/auth/oauth/github/callback/")

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", f"http://localhost:{BACKEND_PORT}/{API_PREFIX}/{APP_ROUTES['accounts']}/auth/oauth/google/callback/")

SIMPLE_JWT = {
    # TD-334: JWT access token 寿命对齐 api-contract.md (15 分钟)
    "ACCESS_TOKEN_LIFETIME": timedelta(
        minutes=int(os.getenv("JWT_ACCESS_TOKEN_LIFETIME", "15"))
    ),
    "REFRESH_TOKEN_LIFETIME": timedelta(
        days=int(os.getenv("JWT_REFRESH_TOKEN_LIFETIME", "7"))
    ),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}
# P2-7: 30min access token reduces refresh frequency (was 15min).
# 30 days * 24h * 2 refreshes/h = ~1440 refreshes vs ~2880 at 15min.
# Less refresh = less chance of concurrent refresh race condition.

# 单机安装的用户机器上不一定有 Redis, 所以这里默认 auto: 探一次端口, 通则用
# Redis, 不通就降级成进程内 channel layer 并打 WARN。显式设
# GAF_CHANNEL_LAYER=redis 表示"我确实要 Redis", 那连不上就直接启动失败,
# 免得静默降级后排查半天。判定逻辑与理由见 runtime_defaults。
CHANNEL_LAYERS_HOST = os.getenv("CHANNEL_LAYERS_HOST", runtime_defaults.REDIS_DEFAULT_HOST)
CHANNEL_LAYERS_PORT = int(os.getenv("CHANNEL_LAYERS_PORT", str(runtime_defaults.REDIS_DEFAULT_PORT)))

# pytest 用 config.settings.test, 它自带内存 channel layer; 这里再花 0.2s
# 探一次端口纯属浪费, 直接给内存档。
_LOADING_TEST_SETTINGS = os.getenv("DJANGO_SETTINGS_MODULE", "").endswith(".test")

CHANNEL_LAYER_DECISION = runtime_defaults.resolve_channel_layer(
    "memory" if _LOADING_TEST_SETTINGS else os.getenv("GAF_CHANNEL_LAYER"),
    CHANNEL_LAYERS_HOST,
    CHANNEL_LAYERS_PORT,
)

_CHANNEL_CONFIG = runtime_defaults.channel_layer_config(
    CHANNEL_LAYER_DECISION, CHANNEL_LAYERS_HOST, CHANNEL_LAYERS_PORT
)
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": CHANNEL_LAYER_DECISION.backend,
        # 内存档没有 CONFIG (原因见 channel_layer_config)。
        **({"CONFIG": _CHANNEL_CONFIG} if _CHANNEL_CONFIG else {}),
    }
}

# Celery 在本产品里恒为 eager(任务在 daphne 进程内同步跑), broker 实际不发
# 消息; 但启动时 Django/Celery 仍会解析这两个 URL, 指着连不上的 redis 会报错。
# 所以跟 channel layer 同进同退。
_default_broker, _default_result_backend = runtime_defaults.resolve_celery_urls(
    CHANNEL_LAYER_DECISION, CHANNEL_LAYERS_HOST
)
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", _default_broker)
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", _default_result_backend)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
# Celery 执行模式: "eager" (单机安装唯一形态, 任务在 daphne 进程内同步执行)
# 或 "celery" (需要独立 Worker + Beat 进程, 本产品不再提供 —— GAF 没有分布式部署).
# 默认 eager; 定时任务由 gaf_core.inproc_scheduler 在同一进程里跑, 不另起进程.
GAF_CELERY_MODE = os.getenv("GAF_CELERY_MODE", "eager").lower()
CELERY_TASK_ALWAYS_EAGER = (GAF_CELERY_MODE == "eager")
# 只在 GAF_CELERY_MODE=celery (本产品不提供) 时才有意义 —— 那时真 Beat 进程
# 从这里挑调度器类。eager 模式下没有任何代码读它: 单机调度走
# gaf_core.inproc_scheduler, 它直接读 celery.py 的 beat_schedule 字典。
# django_celery_beat 这个 app 本身仍要装 —— 它拥有 PeriodicTask 表,
# tasks/beat.py 的 sync_scheduled_tasks 在往里写。
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"

# ---------- Device Health & Agent Auto-Start ----------
# Device heartbeat polling interval in seconds.
# Previous default was 2s which caused excessive adb subprocess spawning and
# led to GPU driver crashes (black screen incident 2026-07-11). 30s is safe
# as a default; lower it via env var only after confirming adb can take it.
GAF_HEARTBEAT_INTERVAL = int(os.getenv("GAF_HEARTBEAT_INTERVAL", "30"))

# Log retention: LogEntry records older than this many days are deleted by
# the cleanup-old-logs celery beat task (runs daily). Default 7 days —
# enough to debug issues from the past week without unbounded table growth.
LOG_RETENTION_DAYS = int(os.getenv("LOG_RETENTION_DAYS", "7"))

# Whether to auto-start the local Agent subprocess when Django runserver starts.
# Default: DISABLED — admin-elevated agent processes survive Django autoreload,
# causing multiple agents to stack during code changes. Each agent's MonitorManager
# takes screenshots every 30s, and N agent processes = N× screenshots, which can
# trigger GPU driver TDR (black screen incident 2026-07-11, recurred 2026-07-11).
# Enable explicitly with GAF_AUTO_START_AGENT=1 when you need task pipeline testing.
GAF_AUTO_START_AGENT = os.getenv("GAF_AUTO_START_AGENT", "0").lower() in ("true", "1", "yes")

# 统一调试模式（N196, 2026-08-01）：控制所有 app 的调试行为。
# agent 保存标注调试截图、backend 传递 debug_mode=True、结构化日志全量输出。
# 设为 1 启用，所有 app 通过此单一配置控制调试模式。
# 各 app 的独立调试开关以此值为默认值，可被各自命令行参数覆盖。
GAF_DEBUG = os.getenv("GAF_DEBUG", "0").lower() in ("true", "1", "yes")
GAF_ALLOW_LOCALHOST_BYPASS = os.getenv("GAF_ALLOW_LOCALHOST_BYPASS", "0").lower() in ("true", "1", "yes")

# ---------- TLS / SSL 配置（用于 Daphne ASGI Server） ----------
# SSL 证书文件路径（PEM 格式），留空则不启用 HTTPS
GAF_SSL_CERT_FILE = os.getenv("SSL_CERT_FILE", "")
# SSL 私钥文件路径
GAF_SSL_KEY_FILE = os.getenv("SSL_KEY_FILE", "")
# 是否启用 HTTPS（由证书路径是否同时存在自动判定）
GAF_SSL_ENABLED = bool(GAF_SSL_CERT_FILE and GAF_SSL_KEY_FILE)
# HTTPS 监听端口
GAF_HTTPS_PORT = int(os.getenv("HTTPS_PORT", "8443"))

# CORS 允许的前端源 — 优先从 CORS_ALLOWED_ORIGINS 环境变量读取（逗号分隔），
# 未设置时用默认集合: Vite 开发服务器 + 后端自带的调试页(8000) + Electron
# 打包态。Electron 的页面是 file://, 浏览器发出的 Origin 是字符串 "null",
# 所以清单里那一项必须写 "null" 而不是 "file://"。
# 环境变量格式: "http://localhost:5173,http://127.0.0.1:5173,null"
_env_cors = os.getenv("CORS_ALLOWED_ORIGINS")
if _env_cors:
    CORS_ALLOWED_ORIGINS = [o.strip() for o in _env_cors.split(",") if o.strip()]
else:
    CORS_ALLOWED_ORIGINS = runtime_defaults.default_cors_origins(
        FRONTEND_PORT, BACKEND_PORT, FRONTEND_URL
    )
# 额外允许的 origin 正则(逗号分隔), 例如 Electron 自定义协议
# "app://.*"。默认空 —— 单机产品不需要通配。
CORS_ALLOWED_ORIGIN_REGEXES = [
    r.strip() for r in os.getenv("CORS_ALLOWED_ORIGIN_REGEXES", "").split(",") if r.strip()
]
CORS_ALLOW_CREDENTIALS = True

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
        # FileLogHandler archives records to per-execution files
        # at <debug_dir>/logs/<execution_id>/run.log (spec §2.2).
        # N192-A2 fix (2026-07-28, BD2 get_email 测试发现):
        # 原默认 WARNING 阈值太严 — 执行失败时若仅超时 (无 WARNING+ 日志),
        # per-execution 目录根本不创建, AI 调试无法回溯节点执行链路.
        # 改为 INFO 让节点执行日志 (含 step boundary / retry / failure) 落盘.
        # 阈值仍可通过 LOG_DB_LEVEL 环境变量覆盖 (生产可设 WARNING 减少磁盘占用).
        # Legacy handler name "database" kept for back-compat with
        # env vars / deployments that reference it; resolves to
        # FileLogHandler (DatabaseLogHandler is now an alias).
        "database": {
            "level": os.getenv("LOG_DB_LEVEL", "INFO"),
            "class": "gaf_core.handlers.FileLogHandler",
        },
    },
    "root": {
        "handlers": ["console", "database"],
        "level": os.getenv("LOG_LEVEL", "INFO"),
    },
    "loggers": {
        "django": {
            # Django's own request/response/DB logging goes to console only,
            # not to the file archive (avoid bloat from per-request SQL logs).
            "handlers": ["console"],
            "level": os.getenv("LOG_LEVEL", "INFO"),
            "propagate": False,
        },
        # Prevent FileLogHandler's own internal errors from recursing
        # back into the file handler.
        "gaf_core.handlers": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        # P1-1 (2026-12-22): APScheduler 已移除，定时任务统一走 Celery Beat，
        # 此前的 "apscheduler" logger 配置一并删除。
    },
}
