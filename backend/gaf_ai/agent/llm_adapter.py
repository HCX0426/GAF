"""LLM adapter — bridges GAF's 4-level fallback config to LangChain ChatOpenAI."""
import logging

import httpx
from langchain_openai import ChatOpenAI

from gaf_ai.magpie_gateway import is_magpie_endpoint, magpie_base_url, magpie_model_catalog

logger = logging.getLogger(__name__)

#: 三个降级档共用一个不读环境代理的 http 客户端。httpx 默认 ``trust_env=True``，
#: Windows 上 ``HTTP_PROXY`` / ``HTTPS_PROXY`` 会把环回请求也送进代理，症状是
#: 「本机网关明明起了，Agent 却连不上」。``qa_llm_client.OpenAIClient`` 已经传了
#: ``trust_env=False``，这里不跟上的话同一份配置会在两套客户端上一好一坏。
#: 连接池跨调用复用，比每次新建省掉 TLS/握手准备。
_NO_PROXY_HTTP = httpx.Client(trust_env=False, timeout=httpx.Timeout(60.0, connect=10.0))

#: 没有目录数据时用的输出上限。只作为**兜底**，正常路径读 ``LLMConfig.max_tokens``
#: 与网关目录的 ``max_output_tokens`` 取小值。从前三档都写死 1024，长文生成到一半
#: 就断，且不报错 —— 用户看到的是「答到一半没了」（TD-442）。
_DEFAULT_MAX_TOKENS = 4096


def _output_cap(model: str, base_url: str | None, configured: int | None) -> int:
    """这一发该发多少 ``max_tokens``。

    取 ``min(配置值, 模型目录里的 max_output_tokens)``，两处都缺时用缺省。

    - **配置值**来自 ``LLMConfig.max_tokens``（设置页可改，缺省 4096）。
    - **模型上限**只在端点确实是本机网关时去查目录：公网供应商拉目录要么慢、
      要么要鉴权，不该为一次生成多打一发请求；查不到就当没有上限。
    - 目录里没有这一项（网关不知道模型上限）时**不塞猜测值** —— 按配置值发，
      让供应商自己判；猜小了就是静默截断。
    """
    cap = configured if configured and configured > 0 else _DEFAULT_MAX_TOKENS
    if not is_magpie_endpoint(base_url):
        return cap
    try:
        # ``magpie_model_catalog`` 自己拼 ``/v1/models``，要的是**不带 /v1** 的根；
        # 而这里收到的 ``base_url`` 已经被归一成带 ``/v1`` 的形状，不能直接传。
        for row in magpie_model_catalog(endpoint=magpie_base_url(), timeout=2.0):
            if row.get("id") == model:
                limit = row.get("max_output_tokens")
                if isinstance(limit, int) and limit > 0:
                    return min(cap, limit)
                break
    except Exception as exc:  # 目录是锦上添花，查不到就按配置值发
        logger.debug("读取模型输出上限失败, 按配置值发: %s", exc)
    return cap


def build_agent_llm() -> ChatOpenAI:
    """Build LangChain LLM with multi-level fallback, mirroring GAF's LLMRouter.

    Reads the same configuration sources as LLMRouter:
      - preferred: LLMConfig DB row (provider / api_key / api_base / default_model)
      - backup:    LLM_BACKUP_* env / Django settings
      - local:     LLM_LOCAL_* env / Django settings (typically Ollama)

    Returns a ChatOpenAI (or a fallback-wrapped ChatOpenAI) that LangGraph
    can use directly. If no LLM is configured, raises RuntimeError.

    Note: The 'offline' level from LLMRouter is intentionally omitted —
    Agent analysis requires a real LLM; returning a placeholder is worse
    than failing fast.
    """
    from gaf_ai.llm_service import _get_llm_config, _settings_get

    # 空 key 的兜底：端点若指向本机 magpie 网关就报 ``magpie-gaf``。从前这里一律
    # ``not-needed`` —— 用户没填 key 时那一发在用量页里记成 ``not-needed``，与设置页
    # 目录请求的 ``gaf`` 对不上，等于这一路流量看不见。官方口径：不带
    # ``magpie-<应用名>`` 就按 User-Agent 第一词记账，SDK 自带 UA 会被记成 SDK 名。
    from gaf_ai.magpie_gateway import magpie_api_key

    # ChatOpenAI 也按 base_url + "/chat/completions" 拼, 与 OpenAIClient 同理,
    # 整条端点粘进来会拼重 —— 走同一个归一函数, 避免两条路径口径分叉 (TD-431)
    from gaf_ai.qa_llm_client import normalize_llm_base_url

    clients: list[ChatOpenAI] = []

    # Level 1: preferred (DB config)
    # 「配过没有」看 DB 行不看 key：有 ``is_active`` 的行就是用户配了这一级。网关接受
    # 任意 key，清空预填的 ``magpie-gaf`` 是合理操作，拿 key 判会整级静默消失。
    config = _get_llm_config()
    if config:
        _base = normalize_llm_base_url(config.api_base) or None
        _model = config.default_model or 'gpt-4o-mini'
        clients.append(ChatOpenAI(
            model=_model,
            api_key=magpie_api_key(
                config.api_base, config.get_api_key(),
            ),
            base_url=_base,
            temperature=0.3,
            max_tokens=_output_cap(_model, _base, config.max_tokens),
            http_client=_NO_PROXY_HTTP,
        ))
        logger.debug("Agent LLM: preferred level configured (model=%s)", config.default_model)

    # Level 2: backup (ENV / settings)
    # 只能以 key 非空为信号：provider/base/model 三项都有缺省值，改判它们会在空环境里
    # 凭空注册一档指向 SDK 默认端点的假备份（同 ``llm_service._get_llm_router``）。
    backup_key = _settings_get('LLM_BACKUP_API_KEY')
    if backup_key:
        _base = normalize_llm_base_url(_settings_get('LLM_BACKUP_BASE_URL')) or None
        _model = _settings_get('LLM_BACKUP_MODEL') or 'gpt-4o-mini'
        clients.append(ChatOpenAI(
            model=_model,
            api_key=backup_key,
            base_url=_base,
            temperature=0.3,
            max_tokens=_output_cap(_model, _base, None),
            http_client=_NO_PROXY_HTTP,
        ))
        logger.debug("Agent LLM: backup level configured")

    # Level 3: local (Ollama)
    # NOTE: env var name is LLM_LOCAL_BASE_URL (not LLM_LOCAL_API_BASE) —
    # must match backend/config/settings/base.py L223.
    local_base = _settings_get('LLM_LOCAL_BASE_URL')
    if local_base:
        local_base = normalize_llm_base_url(local_base)
        _model = _settings_get('LLM_LOCAL_MODEL') or 'qwen2.5'
        clients.append(ChatOpenAI(
            model=_model,
            api_key=magpie_api_key(local_base, _settings_get('LLM_LOCAL_API_KEY')),
            base_url=local_base,
            temperature=0.3,
            max_tokens=_output_cap(_model, local_base, None),
            http_client=_NO_PROXY_HTTP,
        ))
        logger.debug("Agent LLM: local level configured (base=%s)", local_base)

    if not clients:
        raise RuntimeError(
            "No LLM configured for Agent. Please configure LLMConfig in DB "
            "or set LLM_BACKUP_API_KEY / LLM_LOCAL_BASE_URL in environment."
        )

    # Single client — return directly
    if len(clients) == 1:
        return clients[0]

    # Multiple clients — chain with .with_fallbacks()
    logger.info(
        "Agent LLM: %d levels configured, using .with_fallbacks()",
        len(clients),
    )
    return clients[0].with_fallbacks(clients[1:])
