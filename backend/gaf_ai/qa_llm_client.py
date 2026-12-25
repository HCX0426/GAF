"""LLM API client hierarchy (migrated from qa app — 2026-08-04).

Task 2.1 (2026-08-08): ``BaseLLMClient``, ``LLMMessage``, ``LLMResponse``,
and exception classes extracted to ``gaf_ai.base_client``. This module
re-exports them for backward compatibility and keeps the concrete
implementations (``OpenAIClient``).
"""

import ipaddress
import json
import logging
import os
import socket
from urllib.parse import urlparse

import requests

from gaf_ai.base_client import (
    BaseLLMClient,
    LLMAPIError,
    LLMTimeoutError,
)

logger = logging.getLogger(__name__)

MODEL_CONFIGS = {
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "chat_endpoint": "/chat/completions",
        "default_model": "gpt-4o",
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "chat_endpoint": "/chat/completions",
        "default_model": "deepseek-chat",
    },
    "custom": {
        "base_url": "",
        "chat_endpoint": "/chat/completions",
        "default_model": "",
    },
}


# ── SSRF 防护 (评审 2026-09-05) ────────────────────────────────────────────
# LLM base_url 来自管理员配置 (LLMConfig.api_base) 或环境变量, 若不加约束可让服务端
# 主动请求内网地址 —— 典型目标是云元数据 169.254.169.254。此处分 3 层校验:
#   1. 仅允许 http/https  (阻断 file:// / gopher:// / ftp:// 等危险协议)
#   2. 链路本地 169.254.0.0/16 (云元数据) 与内网保留域名 —— 无条件阻断
#   3. 其余私有 / 回环 / 保留地址 —— 需主机位于 GAF_LLM_ALLOWED_HOSTS 白名单
# 默认白名单保留 localhost / 127.0.0.1, 以保证 LLM_LOCAL_BASE_URL 本地 Ollama
# 这条降级链在单机模式下仍可用 (见 .env.example:66)。
# 单机形态没有容器, 因此不再放行 host.docker.internal (它已被下面的 .internal
# 后缀无条件拦截, 写进白名单只会多一条绕过面)。
_DEFAULT_ALLOWED_LLM_HOSTS = frozenset({
    "localhost", "127.0.0.1", "::1", "ollama",
})
# 云厂商元数据域名 —— 永不放行
_BLOCKED_HOST_SUFFIXES = (".internal", ".local", "metadata.google.internal", "instance-data")


# ── 端点归一 (TD-431) ────────────────────────────────────────────────────
# 客户端拼 URL 时统一按 base + "/chat/completions" 拼, 所以 base_url 只应保留到
# /v1 为止。用户经常直接把文档里的整条端点粘进来, 于是拼成 …/v1/chat/completions/chat/completions。
# 这里把已知的端点后缀剥掉 —— 只匹配精确后缀, 其余路径一字不动
# (自建网关常有 /v1/proxy/llm 这类自定义前缀, 剥掉就错了)。
# 本机网关是多协议的: Anthropic 走 /v1/messages, Gemini 走 :generateContent,
# 用户会从文档里照抄这两族地址, 一并认。长后缀在前 (count_tokens 不能被 /messages 截半)。
# 一律小写 —— 下面拿 url.lower() 比, 写 :generateContent 永远匹配不上。
_LLM_ENDPOINT_SUFFIXES = (
    "/chat/completions",
    "/responses",
    "/completions",
    "/messages/count_tokens",
    "/messages",
    ":streamgeneratecontent",
    ":generatecontent",
)


def normalize_llm_base_url(base_url):
    """把「整条端点」归一成 base_url。纯字符串处理, 不触网。

    http://127.0.0.1:3425/v1/chat/completions → http://127.0.0.1:3425/v1
    http://127.0.0.1:3425/v1/responses        → http://127.0.0.1:3425/v1
    http://127.0.0.1:3425/v1                  → 原样 (只去尾斜杠)
    """
    if not base_url or not isinstance(base_url, str):
        return base_url
    url = base_url.strip().rstrip("/")
    lowered = url.lower()
    for suffix in _LLM_ENDPOINT_SUFFIXES:
        if lowered.endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
            break
    return url


def _http_error_reason(status_code):
    """HTTP 状态码 → 降级原因档 (口径见 base_client.classify_llm_failure)。"""
    if status_code in (401, 403):
        return "auth"
    if status_code in (402, 429):
        return "quota"
    return "other"


def _generic_error_reason(exc):
    """非 HTTPError 的异常 → 原因档: 连接类算 transport, 解析类等算 other。"""
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "transport"
    return "other"


def _post_without_env_proxy(url, **kwargs):
    """``requests.post``，但不吃 ``HTTP_PROXY`` / ``HTTPS_PROXY``（TD-439）。

    ``trust_env`` 是 ``Session`` 的**属性**，不是 ``requests.post`` 的关键字 ——
    从前把它当关键字传，``requests`` 直接抛 ``TypeError: Session.request() got an
    unexpected keyword argument``，每一发都失败，报错却写成"LLM 调用失败"。
    默认端点是本机网关/本机 Ollama，Windows 系统代理会把环回请求劫持成 502，
    所以显式传空的 ``proxies``：它压过环境变量，只影响这一发，不动用户的代理配置。
    """
    kwargs.setdefault("proxies", {"http": None, "https": None})
    return requests.post(url, **kwargs)


def _llm_allowed_hosts() -> set:
    """白名单 = 默认本机项 + GAF_LLM_ALLOWED_HOSTS (逗号或 os.pathsep 分隔)。"""
    raw = os.getenv("GAF_LLM_ALLOWED_HOSTS", "")
    extra = {h.strip().lower() for h in raw.replace(os.pathsep, ",").split(",") if h.strip()}
    return set(_DEFAULT_ALLOWED_LLM_HOSTS) | extra


def _validate_llm_host_dns(host: str) -> None:
    """可选深度校验: 解析域名并检查其 IP。

    仅当 GAF_LLM_SSRF_DNS_CHECK=1 时启用 —— 默认关闭, 避免单元测试依赖外网 DNS
    而变得不稳定。生产环境建议开启以覆盖"域名解析到内网 IP"的绕过方式。
    """
    if os.getenv("GAF_LLM_SSRF_DNS_CHECK", "").strip().lower() not in ("1", "true", "yes"):
        return
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        logger.debug("LLM base_url 主机无法解析, 跳过 DNS SSRF 校验: %s", host)
        return
    for info in infos:
        try:
            rip = ipaddress.ip_address(info[4][0])
        except ValueError:
            # N182/N183: 不静默吞错 —— 记录后跳过该条非 IP 解析结果
            logger.debug("LLM SSRF 深度校验: 跳过非 IP 解析结果 %s", info[4][0])
            continue
        if rip.is_link_local or rip.is_loopback or rip.is_private or rip.is_reserved:
            raise LLMAPIError(
                f"LLM base_url 主机 {host!r} 解析到内网地址 {info[4][0]}, 已阻断。"
                f"若为本地 LLM 服务, 请将该主机加入 GAF_LLM_ALLOWED_HOSTS"
            )


def _validate_llm_base_url(base_url):
    """校验 LLM base_url, 阻断 SSRF 目标。返回原值; 违规则抛 LLMAPIError。

    抛 LLMAPIError (而非 ValueError) 是为了接入既有降级链:
    ``llm_service.py`` 构造各级客户端时已 try/except, ``LLMRouter`` 也会在
    chat 阶段捕获该异常 —— 被阻断的那一级会被跳过并降级到 offline, 而非 500。
    """
    if not base_url:
        # custom provider 默认为空 (未配置), 交由请求阶段报错
        return base_url
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https"):
        raise LLMAPIError(f"LLM base_url 必须使用 http/https: {base_url!r}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise LLMAPIError(f"LLM base_url 无法解析主机名: {base_url!r}")
    if any(host.endswith(sfx) for sfx in _BLOCKED_HOST_SUFFIXES):
        raise LLMAPIError(f"LLM base_url 指向内网元数据域名, 已阻断: {host!r}")
    if host in _llm_allowed_hosts():
        return base_url
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # 域名形式: 默认放行 (离线无法判定), 深度校验见 _validate_llm_host_dns
        _validate_llm_host_dns(host)
        return base_url
    if ip.is_link_local:
        raise LLMAPIError(f"LLM base_url 指向链路本地地址 (云元数据), 已阻断: {host!r}")
    if ip.is_loopback or ip.is_private or ip.is_reserved or ip.is_unspecified:
        raise LLMAPIError(
            f"LLM base_url 指向内网/回环地址: {host!r}。"
            f"若为本地 LLM 服务, 请将该主机加入 GAF_LLM_ALLOWED_HOSTS"
        )
    return base_url


class OpenAIClient(BaseLLMClient):
    def __init__(self, api_key, provider="openai", base_url=None, model=None, timeout=120):
        self._api_key = api_key
        self._provider = provider
        self._timeout = timeout
        config = MODEL_CONFIGS.get(provider, MODEL_CONFIGS["custom"])
        # 端点归一先于校验: 用户填的可能是整条端点, 归一后再判断主机是否可出站
        normalized = normalize_llm_base_url(base_url or config["base_url"])
        # SSRF 防护: base_url 出自管理员配置/环境变量, 出站请求前先校验
        self._base_url = _validate_llm_base_url(normalized)
        self._model = model or config["default_model"]
        self._chat_endpoint = config["chat_endpoint"]

    @property
    def provider(self):
        return self._provider

    @property
    def base_url(self):
        return self._base_url

    @property
    def model(self):
        return self._model

    def chat(self, messages, model=None, temperature=0.7, max_tokens=4096, **kwargs):
        url = f"{self._base_url}{self._chat_endpoint}"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model or self._model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            **kwargs,
        }
        # 不走环境代理: 见 ``_post_without_env_proxy``。真要经代理出公网, 就把代理地址
        # 直接写进 ``base_url``, 别指望环境变量。
        try:
            response = _post_without_env_proxy(
                url, headers=headers, json=payload,
                timeout=self._timeout,
            )
            response.raise_for_status()
            data = response.json()
            content = ""
            choices = data.get("choices", [])
            if choices:
                content = choices[0].get("message", {}).get("content", "")
            usage = data.get("usage", {})
            return {
                "content": content,
                "usage": {
                    "input_tokens": usage.get("prompt_tokens", 0),
                    "output_tokens": usage.get("completion_tokens", 0),
                    "total_tokens": usage.get("total_tokens", 0),
                },
                "model": data.get("model", model or self._model),
            }
        except requests.exceptions.Timeout:
            logger.error("LLM API 请求超时 (%ds)", self._timeout)
            raise LLMTimeoutError(f"LLM 请求超时 ({self._timeout}s)") from None
        except requests.exceptions.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "unknown"
            logger.error("LLM API HTTP 错误: %s", exc)
            raise LLMAPIError(
                f"LLM API 错误: {status}",
                status_code=status if isinstance(status, int) else None,
                reason=_http_error_reason(status),
            ) from exc
        except Exception as exc:
            logger.error("LLM API 调用异常: %s", exc)
            raise LLMAPIError(
                f"LLM 调用失败: {exc}", reason=_generic_error_reason(exc),
            ) from exc

    def stream_chat(self, messages, model=None, temperature=0.7, max_tokens=4096, **kwargs):
        url = f"{self._base_url}{self._chat_endpoint}"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model or self._model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            **kwargs,
        }
        try:
            response = _post_without_env_proxy(
                url, headers=headers, json=payload,
                timeout=self._timeout, stream=True,
            )
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                line = line.decode("utf-8")
                if not line.startswith("data: "):
                    continue
                data_str = line[6:]
                if data_str.strip() == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                # 网关(以及不少 OpenAI 兼容实现)会在 ``[DONE]`` 前多发一个只带
                # ``usage`` 的尾块, ``choices`` 是**空列表**。从前直接取 ``[0]``,
                # 抛 ``IndexError``, 被外层 ``except Exception`` 包成"流式调用失败" ——
                # 内容其实已经收完, 用户看到的却是报错。
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                content = (choices[0] or {}).get("delta", {}).get("content", "")
                if content:
                    yield content
        except requests.exceptions.Timeout:
            logger.error("LLM 流式请求超时")
            raise LLMTimeoutError("LLM 流式请求超时") from None
        except requests.exceptions.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "unknown"
            logger.error("LLM 流式 HTTP 错误: %s", exc)
            raise LLMAPIError(
                f"LLM API 错误: {status}",
                status_code=status if isinstance(status, int) else None,
                reason=_http_error_reason(status),
            ) from exc
        except Exception as exc:
            logger.error("LLM 流式调用异常: %s", exc)
            raise LLMAPIError(
                f"LLM 流式调用失败: {exc}", reason=_generic_error_reason(exc),
            ) from exc

    def chat_stream(self, *args, **kwargs):
        return self.stream_chat(*args, **kwargs)


LLMClient = OpenAIClient
