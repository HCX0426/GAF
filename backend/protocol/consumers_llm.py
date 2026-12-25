"""LLM RPC：`llm.call` 上行帧的处理与 `llm.result` 回发
（`_send_llm_result`），供 Agent 通过 WebSocket 反向调用后端 LLM。

不管什么：不实现供应商适配与配额（`gaf_ai` / `protocol.quota` 负责），
本模块只做帧层转发与错误帧回发。

"""

from __future__ import annotations

import asyncio
import logging

from channels.generic.websocket import AsyncWebsocketConsumer

from protocol.constants import MessageType
from protocol.serializers import serialize_frame

logger = logging.getLogger(__name__)


class LlmMixin(AsyncWebsocketConsumer):
    """Agent 发起的 LLM 调用 RPC。

    失败时回发错误帧而不是抛异常，保持连接可用。
    """

    async def _handle_llm_call(self, frame):
        """Handle LLM call from agent via WebSocket RPC (Task 2.1).

        The agent sends ``llm.call`` frames to delegate LLM requests to the
        backend's ``LLMRouter`` (4-level fallback chain). This avoids the
        agent needing its own LLM provider configs and lets it benefit from
        the preferred → backup → local → offline fallback.

        Request payload (from agent):
            ``{"messages": [...], "model": "deepseek-chat",
              "temperature": 0.7, "max_tokens": 4096}``

        Response (``llm.result``, server → agent):
            ``{"status": "success", "content": "...", "model": "...",
              "usage": {"input_tokens": N, "output_tokens": N},
              "route": "preferred"}``

        On error:
            ``{"status": "error", "error": "message"}``

        Args:
            frame: Validated message frame with ``payload`` containing
                ``messages``, optional ``model`` / ``temperature`` /
                ``max_tokens``.
        """
        payload = frame.get("payload", {})
        messages = payload.get("messages", [])
        model = payload.get("model")
        temperature = payload.get("temperature", 0.7)
        max_tokens = payload.get("max_tokens", 4096)
        request_id = frame.get("trace_id", frame.get("seq", ""))

        if not messages:
            error_payload = {
                "status": "error",
                "error": "llm.call: 'messages' is required",
            }
            await self._send_llm_result(request_id, error_payload)
            return

        try:
            # Delegate to the backend's LLM service (call_llm uses LLMRouter
            # with 4-level fallback). Run in thread pool to avoid blocking
            # the async event loop (LLM calls can take 5-30s).
            from gaf_ai.llm_service import call_llm

            def _sync_call():
                return call_llm(
                    messages=messages,
                    model=model or "gpt-4o-mini",
                    temperature=float(temperature),
                    max_tokens=int(max_tokens),
                )

            result = await asyncio.get_event_loop().run_in_executor(None, _sync_call)

            response_payload = {
                "status": "success",
                "content": result.get("content", ""),
                "model": result.get("model", model or "gpt-4o-mini"),
                "usage": {
                    "input_tokens": result.get("input_tokens", 0),
                    "output_tokens": result.get("output_tokens", 0),
                },
                "route": result.get("route", "unknown"),
            }
            await self._send_llm_result(request_id, response_payload)

        except Exception as exc:
            logger.exception(
                "LLM call via WS RPC failed: agent_id=%s, request_id=%s",
                self.agent_id,
                request_id,
            )
            error_payload = {
                "status": "error",
                "error": f"LLM call failed: {exc}",
            }
            await self._send_llm_result(request_id, error_payload)

    async def _send_llm_result(self, request_id: str, payload: dict) -> None:
        """Send an ``llm.result`` frame back to the agent.

        Args:
            request_id: Trace ID or seq from the original request frame.
            payload: Response payload dict (status, content, etc.).
        """
        frame = serialize_frame(
            msg_type=MessageType.LLM_RESULT,
            payload={
                "request_id": request_id,
                **payload,
            },
        )
        await self.send(text_data=frame)
