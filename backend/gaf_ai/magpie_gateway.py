"""本机 magpie 网关的**唯一**事实源：端口、配置文件位置、应用名。

为什么单独一个模块：``settings/views.py``（设置页的模型目录接口）与
``agent/llm_adapter.py``（跑模型那一发）都要知道「网关在哪个端口、该报什么名字」。
从前这段只在 ``settings/views.py`` 里，于是适配器那一发拿的是 ``not-needed`` ——
目录请求按 ``gaf`` 记账、真正跑模型的那一发记到 ``not-needed`` 名下，用量页看不到它。

口径照官方 ``docs/integrating.md`` §1「Talk to the gateway」
（https://github.com/yetone/magpie/blob/main/docs/integrating.md）：

- 网关监听 ``127.0.0.1:3425``，或 ``settings.json`` 里的 ``port``。
- 该文件在 ``$XDG_CONFIG_HOME/magpie/settings.json``，未设该变量时
  ``~/.config/magpie/settings.json``（Windows 上 ``.config`` 就在用户目录下，
  **不要**换成 ``%APPDATA%`` —— 网关自己不这么放）。**只读，任何代码不得写它**。
- key 写 ``magpie-<应用名>`` 才按应用名记账；不带 key 时按 ``User-Agent`` 第一词
  记账，SDK 自带 UA 会被记成 SDK 名。
"""

import json
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

import requests

logger = logging.getLogger(__name__)

MAGPIE_DEFAULT_PORT = 3425

#: 本应用在网关用量页里的名字（``Authorization: Bearer magpie-gaf`` ⇒ 记作 ``gaf``）。
#: 网关接受任意 key，这一格只是让账目归到本应用名下。
MAGPIE_APP_KEY = "magpie-gaf"


def magpie_settings_path() -> Path:
    """magpie 网关的 ``settings.json`` 路径（**只读，任何代码不得写它**）。

    路径解析只此一处：别处禁止再拼 ``Path.home()/".config"``。
    """
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "magpie" / "settings.json"


def magpie_port() -> int:
    """网关端口：读它自己的配置文件，读不到或值不合理就用缺省 3425。

    任何异常都退回缺省 —— 网关没装是常态，不是故障。
    """
    try:
        raw = json.loads(magpie_settings_path().read_text(encoding="utf-8"))
        port = int(raw.get("port") or MAGPIE_DEFAULT_PORT)
    except (OSError, ValueError, TypeError) as exc:
        logger.debug("读取 magpie settings.json 失败, 用默认端口: %s", exc)
        return MAGPIE_DEFAULT_PORT
    return port if 0 < port < 65536 else MAGPIE_DEFAULT_PORT


def magpie_base_url() -> str:
    """本机网关的根（**不带** ``/v1``）；OpenAI 客户端自己拼 ``/v1``。"""
    return f"http://127.0.0.1:{magpie_port()}"


def is_magpie_endpoint(base_url: str | None) -> bool:
    """这个 base 是不是本机网关。用于决定空 key 的兜底 —— 只有网关认 ``magpie-gaf``。

    认 ``127.0.0.1`` 与 ``localhost``（同一条环回，网关绑哪个都一样），端口必须等于
    ``magpie_port()``：写成 ``http://127.0.0.1:11434`` 的 Ollama 不算网关。
    """
    if not base_url:
        return False
    parsed = urlsplit(base_url.strip())
    if parsed.scheme not in ("http", "https"):
        return False
    if (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost"):
        return False
    return (parsed.port or 80) == magpie_port()


def magpie_api_key(
    base_url: str | None, configured: str | None, fallback: str = "not-needed"
) -> str:
    """这一发该带什么 key。

    用户填了就用用户的；没填且端点是本机网关 ⇒ ``magpie-gaf``（用量才按本应用记账）；
    其余情况用调用方给的 ``fallback`` —— 本地 Ollama 之类不校验 key，但 SDK 要求非空。
    """
    if configured:
        return configured
    return MAGPIE_APP_KEY if is_magpie_endpoint(base_url) else fallback


def magpie_model_catalog(
    *, endpoint: str, timeout: float, session: requests.Session | None = None,
) -> list[dict]:
    """拉本机 magpie 网关 ``/v1/models`` 并归一（失败返回空列表，不抛错）。

    设置页目录与 agent 视觉能力判定共用这一处，避免两处各实现一份字段归一。
    ``trust_env=False`` 必须 stays：Windows 系统代理会劫持 ``127.0.0.1``。
    它只能设在 ``Session`` 的属性上 —— ``requests.get(..., trust_env=...)`` 是非法
    关键字（``TypeError``，被下面的 ``except`` 吞成"目录为空"，网关明明起着却读不到
    任何模型）。所以这里一律走 ``Session``，不走模块级 ``requests.get``。
    """
    own_session = session is None
    client = None
    try:
        if own_session:
            client = requests.Session()
            client.trust_env = False
        else:
            client = session
        resp = client.get(
            f"{endpoint}/v1/models",
            headers={"Authorization": f"Bearer {MAGPIE_APP_KEY}"},
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json() or {}
    except Exception as exc:
        logger.debug("读取 magpie /v1/models 失败: %s", exc)
        return []
    finally:
        if own_session and client is not None:
            client.close()

    rows: list[dict] = []
    for raw in data.get("data") or []:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        row: dict = {"id": raw["id"]}
        for key in ("display_name", "owned_by", "context_window", "max_output_tokens"):
            value = raw.get(key)
            if value not in (None, "", []):
                row[key] = value
        if isinstance(raw.get("reasoning"), bool):
            row["reasoning"] = raw["reasoning"]
        # 网关实测形状是 ``{"input": ["text", "image"], "output": ["text"]}``；
        # 兼容纯列表，缺这一格 = 网关不知道，不塞空值也不发测试图去猜。
        modalities = raw.get("modalities")
        if isinstance(modalities, dict):
            inputs = [m for m in (modalities.get("input") or []) if isinstance(m, str) and m]
        elif isinstance(modalities, list):
            inputs = [m for m in modalities if isinstance(m, str) and m]
        else:
            inputs = []
        if inputs:
            row["modalities"] = {"input": inputs}
        rows.append(row)
    return rows


def declared_vision_modalities(catalog: list[dict]) -> dict[str, bool]:
    """从 ``magpie_model_catalog`` 的行里抽出 ``{id: 是否声明 image}``。"""
    return {
        str(row["id"]): "image" in (row.get("modalities") or {}).get("input", [])
        for row in catalog
        if isinstance(row, dict) and row.get("id")
    }


#: 没有配置、也没有目录数据时用的输出上限。只作为**兜底**，正常路径读
#: ``LLMConfig.max_tokens`` 与网关目录的 ``max_output_tokens`` 取小值。
#: 从前几条路径都写死 1024，长文生成到一半就断且不报错 —— 用户看到的是
#: 「答到一半没了」（TD-442）。
DEFAULT_MAX_TOKENS = 4096


def output_token_cap(
    model: str | None, base_url: str | None, configured: int | None
) -> int:
    """这一发该发多少 ``max_tokens``。取 ``min(配置值, 模型目录上限)``。

    这是**唯一**一份实现：``agent/llm_adapter.py``（LangChain 那一路）与
    ``llm_service.call_llm``（QA / RAG / 评测那一路）都调它。从前 Agent 路自己
    抄了一份 ``_output_cap``，而 QA 路没抄 —— 修了 Agent 不等于修了长文截断。

    - **配置值**来自 ``LLMConfig.max_tokens``（设置页可改，缺省 4096）。
    - **模型上限**只在端点确实是本机网关时去查目录：公网供应商拉目录要么慢、
      要么要鉴权，不该为一次生成多打一发请求；查不到就当没有上限。
    - 目录里没有这一项（网关不知道模型上限）时**不塞猜测值** —— 按配置值发，
      让供应商自己判；猜小了就是静默截断。
    """
    cap = configured if configured and configured > 0 else DEFAULT_MAX_TOKENS
    if not model or not is_magpie_endpoint(base_url):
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
