"""LLMRouter 4 级降级链测试（P-032）: 从 test_llm.py 按被测单元拆出（TD-437）: 只搬代码, 断言未改。

Covers:
- Normal progression: preferred -> backup -> local -> offline
- Skip unregistered levels (partial chain)
- LLMAllClientsFailedError when no clients registered
- LLMAllClientsFailedError when all live clients fail and no offline fallback
- Unknown exceptions are caught (defensive BLE001)
- last_successful_level tracking
- route field tagging
- stream_chat fallback (best-effort, commits after first chunk)
- OfflineClient returns default content with offline=True flag
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from gaf_ai.llm_router import (
    LLMAllClientsFailedError,
    LLMRouter,
    LLMRouterError,
    OfflineClient,
)
from gaf_ai.qa_llm_client import BaseLLMClient, LLMAPIError, LLMTimeoutError


class FakeLLMClient(BaseLLMClient):
    """Test double that returns a preset response or raises a preset error.

    Usage:
        client = FakeLLMClient(route_name='preferred', content='hi')
        client = FakeLLMClient(raises=LLMAPIError('boom'))
    """

    def __init__(
        self,
        route_name: str = 'fake',
        content: str = 'fake-response',
        raises: Exception | None = None,
        stream_chunks: list[str] | None = None,
    ):
        self.route_name = route_name
        self._content = content
        self._raises = raises
        self._stream_chunks = stream_chunks if stream_chunks is not None else [content]
        self.chat_calls = 0
        self.stream_calls = 0

    def chat(self, messages, model=None, temperature=0.7, max_tokens=4096, **kwargs):
        self.chat_calls += 1
        if self._raises is not None:
            raise self._raises
        return {
            'content': self._content,
            'usage': {'input_tokens': 5, 'output_tokens': 10, 'total_tokens': 15},
            'model': self.route_name,
        }

    def stream_chat(self, messages, model=None, temperature=0.7, max_tokens=4096, **kwargs):
        self.stream_calls += 1
        if self._raises is not None:
            raise self._raises
        # If raises mid-stream, the first next() will surface it.
        yield from self._stream_chunks


# ── OfflineClient tests ─────────────────────────────────────────
class OfflineClientTest(SimpleTestCase):
    """OfflineClient is the always-succeeds last-resort fallback."""

    def test_returns_default_content(self):
        client = OfflineClient()
        result = client.chat(messages=[{'role': 'user', 'content': 'hi'}])
        self.assertEqual(result['content'], OfflineClient.DEFAULT_CONTENT)
        self.assertTrue(result['offline'])
        self.assertEqual(result['model'], 'offline')
        self.assertEqual(result['usage']['total_tokens'], 0)

    def test_custom_default_content(self):
        custom = '[offline] custom message'
        client = OfflineClient(default_content=custom)
        result = client.chat(messages=[])
        self.assertEqual(result['content'], custom)

    def test_stream_yields_single_chunk(self):
        client = OfflineClient()
        chunks = list(client.stream_chat(messages=[]))
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0], OfflineClient.DEFAULT_CONTENT)


# ── LLMRouter registration tests ────────────────────────────────
class LLMRouterRegistrationTest(SimpleTestCase):
    """Router registration and property accessors."""

    def test_default_levels(self):
        router = LLMRouter()
        self.assertEqual(router.levels, ('preferred', 'backup', 'local', 'offline'))

    def test_custom_levels(self):
        router = LLMRouter(levels=('primary', 'secondary'))
        self.assertEqual(router.levels, ('primary', 'secondary'))

    def test_register_unknown_level_raises(self):
        router = LLMRouter()
        with self.assertRaises(LLMRouterError):
            router.register('unknown', FakeLLMClient())

    def test_registered_levels_in_chain_order(self):
        router = LLMRouter()
        router.register('offline', OfflineClient())
        router.register('preferred', FakeLLMClient())
        # Should be in chain order, not registration order.
        self.assertEqual(router.registered_levels, ['preferred', 'offline'])

    def test_get_client_returns_none_for_unregistered(self):
        router = LLMRouter()
        self.assertIsNone(router.get_client('preferred'))

    def test_last_successful_level_starts_none(self):
        router = LLMRouter()
        self.assertIsNone(router.last_successful_level)


# ── LLMRouter chat() fallback tests ─────────────────────────────
class LLMRouterChatTest(SimpleTestCase):
    """chat() fallback behavior across the 4-level chain."""

    def test_preferred_succeeds_no_fallback(self):
        """If preferred returns successfully, backup/local/offline are not called."""
        router = LLMRouter()
        preferred = FakeLLMClient(route_name='preferred', content='from-preferred')
        backup = FakeLLMClient(route_name='backup')
        router.register('preferred', preferred)
        router.register('backup', backup)

        result = router.chat(messages=[{'role': 'user', 'content': 'hi'}])

        self.assertEqual(result['content'], 'from-preferred')
        self.assertEqual(result['route'], 'preferred')
        self.assertEqual(router.last_successful_level, 'preferred')
        self.assertEqual(preferred.chat_calls, 1)
        self.assertEqual(backup.chat_calls, 0, 'backup should not be called when preferred succeeds')

    def test_preferred_fails_falls_back_to_backup(self):
        """LLMAPIError on preferred → backup is tried."""
        router = LLMRouter()
        preferred = FakeLLMClient(raises=LLMAPIError('preferred down'))
        backup = FakeLLMClient(route_name='backup', content='from-backup')
        router.register('preferred', preferred)
        router.register('backup', backup)

        result = router.chat(messages=[])

        self.assertEqual(result['content'], 'from-backup')
        self.assertEqual(result['route'], 'backup')
        self.assertEqual(preferred.chat_calls, 1)
        self.assertEqual(backup.chat_calls, 1)

    def test_timeout_falls_back_to_backup(self):
        """LLMTimeoutError is also caught and triggers fallback."""
        router = LLMRouter()
        preferred = FakeLLMClient(raises=LLMTimeoutError('preferred timed out'))
        backup = FakeLLMClient(route_name='backup', content='from-backup')
        router.register('preferred', preferred)
        router.register('backup', backup)

        result = router.chat(messages=[])

        self.assertEqual(result['route'], 'backup')

    def test_preferred_and_backup_fail_falls_to_local(self):
        """Both cloud levels fail → local is tried."""
        router = LLMRouter()
        router.register('preferred', FakeLLMClient(raises=LLMAPIError('down')))
        router.register('backup', FakeLLMClient(raises=LLMAPIError('down')))
        router.register('local', FakeLLMClient(route_name='local', content='from-local'))

        result = router.chat(messages=[])

        self.assertEqual(result['content'], 'from-local')
        self.assertEqual(result['route'], 'local')

    def test_all_live_fail_falls_to_offline(self):
        """All live clients fail → offline level returns default."""
        router = LLMRouter()
        router.register('preferred', FakeLLMClient(raises=LLMAPIError('down')))
        router.register('backup', FakeLLMClient(raises=LLMAPIError('down')))
        router.register('local', FakeLLMClient(raises=LLMAPIError('down')))
        router.register('offline', OfflineClient())

        result = router.chat(messages=[])

        self.assertEqual(result['route'], 'offline')
        self.assertTrue(result['offline'])
        self.assertEqual(router.last_successful_level, 'offline')

    def test_skips_unregistered_levels(self):
        """If only preferred + offline are registered, backup/local are skipped."""
        router = LLMRouter()
        router.register('preferred', FakeLLMClient(raises=LLMAPIError('down')))
        router.register('offline', OfflineClient())

        result = router.chat(messages=[])

        # Should skip backup and local (not registered) and land on offline.
        self.assertEqual(result['route'], 'offline')

    def test_no_clients_registered_raises(self):
        """Calling chat() with no clients raises LLMAllClientsFailedError."""
        router = LLMRouter()
        with self.assertRaises(LLMAllClientsFailedError):
            router.chat(messages=[])

    def test_all_live_fail_no_offline_raises(self):
        """All live clients fail + no offline fallback → raise."""
        router = LLMRouter()
        router.register('preferred', FakeLLMClient(raises=LLMAPIError('down')))
        # Note: no offline level registered.
        with self.assertRaises(LLMAllClientsFailedError):
            router.chat(messages=[])

    def test_unknown_exception_also_triggers_fallback(self):
        """Non-LLM exceptions (e.g. ConnectionError) should also trigger fallback (BLE001 defense)."""
        router = LLMRouter()
        # ConnectionError is not LLMAPIError/LLMTimeoutError, but should still fall through.
        router.register('preferred', FakeLLMClient(raises=ConnectionError('network gone')))
        router.register('backup', FakeLLMClient(route_name='backup', content='from-backup'))

        result = router.chat(messages=[])

        self.assertEqual(result['route'], 'backup')

    def test_route_field_added_to_response(self):
        """Successful response should be tagged with the 'route' key."""
        router = LLMRouter()
        router.register('preferred', FakeLLMClient(content='hi'))

        result = router.chat(messages=[])

        self.assertIn('route', result)
        self.assertEqual(result['route'], 'preferred')

    def test_kwargs_forwarded_to_client(self):
        """Extra kwargs (e.g. timeout) should be forwarded to client.chat()."""
        router = LLMRouter()
        client = FakeLLMClient(content='ok')
        router.register('preferred', client)

        with patch.object(
            FakeLLMClient, 'chat',
            autospec=True,
            side_effect=lambda self, messages, **kw: {
                'content': 'ok',
                'usage': {'total_tokens': 0},
                'model': 'fake',
                'received_kwargs': kw,
            },
        ) as mock_chat:
            router.chat(messages=[], timeout=30, custom_flag=True)
            mock_chat.assert_called_once()
            # The kwargs forwarded should include timeout and custom_flag.
            _, kwargs = mock_chat.call_args
            self.assertEqual(kwargs.get('timeout'), 30)
            self.assertTrue(kwargs.get('custom_flag'))
        # The patched response won't have 'route' since we bypassed the real chat;
        # but the real implementation adds it. This test only verifies forwarding.


# ── LLMRouter stream_chat() fallback tests ──────────────────────
class LLMRouterStreamTest(SimpleTestCase):
    """stream_chat() best-effort fallback semantics.

    Unlike chat(), streaming commits to the first client that yields
    a chunk — we cannot fall back mid-stream.
    """

    def test_stream_preferred_succeeds(self):
        router = LLMRouter()
        preferred = FakeLLMClient(
            route_name='preferred',
            stream_chunks=['chunk1', 'chunk2', 'chunk3'],
        )
        backup = FakeLLMClient(route_name='backup')
        router.register('preferred', preferred)
        router.register('backup', backup)

        chunks = list(router.stream_chat(messages=[]))

        self.assertEqual(chunks, ['chunk1', 'chunk2', 'chunk3'])
        self.assertEqual(preferred.stream_calls, 1)
        self.assertEqual(backup.stream_calls, 0)
        self.assertEqual(router.last_successful_level, 'preferred')

    def test_stream_preferred_fails_falls_to_backup(self):
        """If preferred raises before yielding, backup is tried."""
        router = LLMRouter()
        preferred = FakeLLMClient(raises=LLMAPIError('preferred down'))
        backup = FakeLLMClient(
            route_name='backup',
            stream_chunks=['backup-chunk'],
        )
        router.register('preferred', preferred)
        router.register('backup', backup)

        chunks = list(router.stream_chat(messages=[]))

        self.assertEqual(chunks, ['backup-chunk'])
        self.assertEqual(router.last_successful_level, 'backup')

    def test_stream_no_clients_raises(self):
        router = LLMRouter()
        with self.assertRaises(LLMAllClientsFailedError):
            list(router.stream_chat(messages=[]))

    def test_stream_offline_yields_default(self):
        router = LLMRouter()
        router.register('offline', OfflineClient())

        chunks = list(router.stream_chat(messages=[]))

        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0], OfflineClient.DEFAULT_CONTENT)


# ── Integration-style: full 4-level chain ───────────────────────
class LLMRouterFullChainTest(SimpleTestCase):
    """End-to-end exercise of all 4 levels in a single test."""

    def test_full_chain_progression(self):
        """All live clients fail in sequence, offline catches at the end."""
        router = LLMRouter()
        preferred = FakeLLMClient(raises=LLMAPIError('preferred 5xx'))
        backup = FakeLLMClient(raises=LLMTimeoutError('backup timeout'))
        local = FakeLLMClient(raises=ConnectionError('local unreachable'))
        offline = OfflineClient()
        router.register('preferred', preferred)
        router.register('backup', backup)
        router.register('local', local)
        router.register('offline', offline)

        result = router.chat(messages=[{'role': 'user', 'content': 'help'}])

        self.assertEqual(result['route'], 'offline')
        self.assertTrue(result['offline'])
        self.assertEqual(preferred.chat_calls, 1)
        self.assertEqual(backup.chat_calls, 1)
        self.assertEqual(local.chat_calls, 1)
        # OfflineClient doesn't track chat_calls via FakeLLMClient, but we can
        # verify the response content matches the default.
        self.assertEqual(result['content'], OfflineClient.DEFAULT_CONTENT)
        self.assertEqual(router.last_successful_level, 'offline')


class TestVisionCapabilityRouting(SimpleTestCase):
    """spec §7.2.2 — LLM 路由按模型能力暴露视觉工具.

    覆盖 ``is_vision_capable(model)`` + ``get_tools_for_model(model)``:
    - 网关 ``modalities.input`` 声明含 image 的模型应得到 6 个工具
      (含 get_screenshot_base64).
    - 声明仅 text / 未知模型应得到 5 个工具
      (不含 get_screenshot_base64), 避免调用视觉工具后 base64 解码失败.
    - 网关不可达或没声明 modalities 时才回退到 ``VISION_CAPABLE_MODELS`` 名单.
    """

    def setUp(self):
        self.catalog = patch(
            'gaf_ai.llm_router._gateway_declared_modalities',
            return_value={
                'openai/gpt-4o': True,
                'anthropic/claude-3-5-sonnet': True,
                'deepseek/deepseek-chat': False,
            },
        )
        self.catalog.start()
        self.addCleanup(self.catalog.stop)

    def test_is_vision_capable_trusts_gateway_declaration(self):
        """网关声明优先于硬编码名单; 声明仅有 text 时不能靠名字翻案."""
        from gaf_ai.llm_router import is_vision_capable

        self.assertTrue(is_vision_capable('openai/gpt-4o'))
        self.assertTrue(is_vision_capable('anthropic/claude-3-5-sonnet'))
        self.assertFalse(is_vision_capable('deepseek/deepseek-chat'))
        self.assertFalse(is_vision_capable('gpt-4o'))

    def test_is_vision_capable_falls_back_when_gateway_silent(self):
        """网关不可达/没声明 modalities 时才用名单兜底."""
        from gaf_ai.llm_router import is_vision_capable

        self.catalog.stop()
        with patch('gaf_ai.llm_router._gateway_declared_modalities', return_value={}):
            self.assertTrue(is_vision_capable('gpt-4o'))
            self.assertTrue(is_vision_capable('gpt-4o-2024-08-06'))
            self.assertTrue(is_vision_capable('openai/gpt-4o'))
            self.assertTrue(is_vision_capable('anthropic/claude-3-5-sonnet'))
            self.assertFalse(is_vision_capable('deepseek-chat'))
            self.assertFalse(is_vision_capable('unknown-model'))
            self.assertFalse(is_vision_capable(''))

    def test_is_vision_capable_returns_false_for_unlisted_models(self):
        """网关在跑但目录里没这个模型时保守判纯文本."""
        from gaf_ai.llm_router import is_vision_capable

        self.assertFalse(is_vision_capable('qwen2.5'))
        self.assertFalse(is_vision_capable('unknown-model'))

    def test_get_tools_for_model_includes_screenshot_tool_for_vision_models(self):
        """视觉模型应拿到 6 个工具, 含 get_screenshot_base64."""
        from gaf_ai.llm_router import get_tools_for_model

        tools = get_tools_for_model('openai/gpt-4o')
        tool_names = [t.name for t in tools]
        self.assertIn('get_screenshot_base64', tool_names)
        self.assertIn('get_structured_log', tool_names)
        self.assertEqual(len(tools), 6)

    def test_get_tools_for_model_excludes_screenshot_tool_for_text_models(self):
        """纯文本模型应拿到 5 个工具, 不含 get_screenshot_base64."""
        from gaf_ai.llm_router import get_tools_for_model

        tools = get_tools_for_model('deepseek/deepseek-chat')
        tool_names = [t.name for t in tools]
        self.assertNotIn('get_screenshot_base64', tool_names)
        self.assertIn('get_structured_log', tool_names)
        self.assertEqual(len(tools), 5)

    def test_get_tools_for_model_unknown_model_defaults_to_text_only(self):
        """未知模型保守默认为纯文本 (5 个工具), 避免视觉工具调用失败."""
        from gaf_ai.llm_router import get_tools_for_model

        tools = get_tools_for_model('group/cheap-first')
        tool_names = [t.name for t in tools]
        self.assertNotIn('get_screenshot_base64', tool_names)
        self.assertEqual(len(tools), 5)

# ── TD-430: 降级链可观测 ─────────────────────────────────────────
class LLMRouterDegradationTraceTest(SimpleTestCase):
    """降级必须留痕: 结构化字段 + 原因分档 + 恢复时记「已切回」。

    覆盖 backend/gaf_ai/llm_router.py 的 _record_degradation / _note_success
    与 base_client.classify_llm_failure 的口径。
    """

    def _quota_error(self):
        return LLMAPIError('402 Payment Required', status_code=402, reason='quota')

    def test_degradation_records_structured_fields(self):
        """preferred 402 → 一条含 from/to/reason/status_code 的记录。"""
        router = LLMRouter()
        router.register('preferred', FakeLLMClient(raises=self._quota_error()))
        router.register('backup', FakeLLMClient(route_name='backup', content='from-backup'))

        with self.assertLogs('gaf_ai.llm_router', level='WARNING') as logs:
            router.chat(messages=[])

        self.assertEqual(router.last_degradation['from_level'], 'preferred')
        self.assertEqual(router.last_degradation['to_level'], 'backup')
        self.assertEqual(router.last_degradation['reason'], 'quota')
        self.assertEqual(router.last_degradation['status_code'], 402)
        self.assertIn('reason=quota', logs.output[0])
        self.assertIn('from_level=preferred', logs.output[0])

    def test_reason_classification_by_status_code(self):
        """401/403 → auth, 402/429 → quota, 超时/连接 → transport。"""
        cases = [
            (LLMAPIError('unauthorized', status_code=401), 'auth'),
            (LLMAPIError('forbidden', status_code=403), 'auth'),
            (LLMAPIError('payment', status_code=402), 'quota'),
            (LLMAPIError('rate limit', status_code=429), 'quota'),
            (LLMTimeoutError('timed out'), 'transport'),
            (ConnectionError('refused'), 'transport'),
            (LLMAPIError('boom'), 'other'),
        ]
        for exc, expected in cases:
            with self.subTest(exc=type(exc).__name__, expected=expected):
                router = LLMRouter()
                router.register('preferred', FakeLLMClient(raises=exc))
                router.register('backup', FakeLLMClient(route_name='backup'))
                router.chat(messages=[])
                self.assertEqual(router.last_degradation['reason'], expected)

    def test_other_levels_failing_also_recorded(self):
        """后备层再往下掉也要记 (from_level 不是 preferred 时同样留痕)。"""
        router = LLMRouter()
        router.register('preferred', FakeLLMClient(raises=LLMTimeoutError('slow')))
        router.register('backup', FakeLLMClient(raises=LLMAPIError('bad key', status_code=403)))
        router.register('local', FakeLLMClient(raises=LLMAPIError('quota', status_code=402)))
        router.register('offline', OfflineClient())

        result = router.chat(messages=[])

        self.assertEqual(result['route'], 'offline')
        # 最后一条降级记录来自 local → offline
        self.assertEqual(router.last_degradation['from_level'], 'local')
        self.assertEqual(router.last_degradation['to_level'], 'offline')

    def test_recovery_logged_once_when_preferred_recovers(self):
        """首选层恢复后首次成功记一条「已切回」, 之后不再重复记。"""
        router = LLMRouter()
        preferred = FakeLLMClient(raises=self._quota_error())
        router.register('preferred', preferred)
        router.register('backup', FakeLLMClient(route_name='backup', content='from-backup'))

        router.chat(messages=[])
        self.assertEqual(router.last_successful_level, 'backup')

        # 首选层恢复
        preferred._raises = None
        with self.assertLogs('gaf_ai.llm_router', level='INFO') as logs:
            router.chat(messages=[])
        self.assertTrue(any('已切回' in line for line in logs.output), logs.output)

        # 之后每次成功都还会打「request handled by」, 但「已切回」只应出现一次
        with self.assertLogs('gaf_ai.llm_router', level='INFO') as logs2:
            router.chat(messages=[])
        self.assertFalse(any('已切回' in line for line in logs2.output), logs2.output)

    def test_no_degradation_recorded_on_first_try_success(self):
        """首选层一次成功时不应有降级记录。"""
        router = LLMRouter()
        router.register('preferred', FakeLLMClient(route_name='preferred'))
        router.chat(messages=[])
        self.assertIsNone(router.last_degradation)

    def test_stream_degradation_also_recorded(self):
        """stream_chat 的降级同样留痕。"""
        router = LLMRouter()
        router.register('preferred', FakeLLMClient(raises=LLMAPIError('quota', status_code=429)))
        router.register('backup', FakeLLMClient(route_name='backup', stream_chunks=['c']))

        chunks = list(router.stream_chat(messages=[]))

        self.assertEqual(chunks, ['c'])
        self.assertEqual(router.last_degradation['reason'], 'quota')
        self.assertEqual(router.last_degradation['status_code'], 429)


class LLMRouterInfoTest(SimpleTestCase):
    """get_router_info() 暴露的降级读数 (服务页读这个)。"""

    def test_info_has_degradation_fields(self):
        from gaf_ai.llm_service import _llm_action_hint

        hint = _llm_action_hint(
            {'from_level': 'preferred', 'to_level': 'local', 'reason': 'quota'}, 'local',
        )
        self.assertIn('额度', hint)
        self.assertIn('local', hint)
        self.assertIsNone(_llm_action_hint(None, 'preferred'))
        self.assertIsNone(_llm_action_hint(
            {'from_level': 'preferred', 'to_level': 'backup', 'reason': 'transport'}, 'backup',
        ))
        self.assertIn('鉴权', _llm_action_hint(
            {'from_level': 'preferred', 'to_level': 'backup', 'reason': 'auth'}, 'backup',
        ))


class AgentLLMOutputCapTest(SimpleTestCase):
    """``_output_cap`` —— 输出上限读配置与模型目录，不再写死 1024（TD-442）。

    从前三档都写死 ``max_tokens=1024``，长文生成到一半静默断掉，且不报错。

    实现住在 ``magpie_gateway.output_token_cap``（单一事实源），
    ``agent.llm_adapter._output_cap`` 只是它的别名 —— 所以补丁打在实现所在模块上。
    """

    def test_configured_value_used_for_non_gateway(self):
        """非本机网关**不查目录**（公网供应商拉目录慢且要鉴权），直接用配置值。"""
        from gaf_ai.agent.llm_adapter import _output_cap

        with patch('gaf_ai.magpie_gateway.magpie_model_catalog') as catalog:
            self.assertEqual(_output_cap('gpt-4o-mini', 'https://api.openai.com/v1', 8192), 8192)
            self.assertEqual(_output_cap('gpt-4o-mini', None, 2048), 2048)
            catalog.assert_not_called()

    def test_default_when_nothing_configured(self):
        """配置值缺失/非法时退回缺省，不再落到 1024。"""
        from gaf_ai.agent.llm_adapter import _DEFAULT_MAX_TOKENS, _output_cap

        self.assertEqual(_output_cap('m', None, None), _DEFAULT_MAX_TOKENS)
        self.assertEqual(_output_cap('m', None, 0), _DEFAULT_MAX_TOKENS)
        self.assertEqual(_output_cap('m', None, -5), _DEFAULT_MAX_TOKENS)
        self.assertGreater(_DEFAULT_MAX_TOKENS, 1024)

    def test_gateway_model_limit_wins(self):
        """网关目录给了更小的 ``max_output_tokens`` ⇒ 取小值，免得供应商回 400。"""
        from gaf_ai.agent.llm_adapter import _output_cap

        rows = [{'id': 'tiny', 'max_output_tokens': 512}]
        with patch('gaf_ai.magpie_gateway.magpie_model_catalog', return_value=rows), \
                patch('gaf_ai.magpie_gateway.is_magpie_endpoint', return_value=True), \
                patch('gaf_ai.magpie_gateway.magpie_base_url', return_value='http://127.0.0.1:3425'):
            self.assertEqual(_output_cap('tiny', 'http://127.0.0.1:3425/v1', 8192), 512)

    def test_gateway_without_limit_keeps_configured(self):
        """目录里没有这一项（网关不知道上限）⇒ **不猜**，按配置值发。"""
        from gaf_ai.agent.llm_adapter import _output_cap

        rows = [{'id': 'unknown-limit'}]
        with patch('gaf_ai.magpie_gateway.magpie_model_catalog', return_value=rows), \
                patch('gaf_ai.magpie_gateway.is_magpie_endpoint', return_value=True), \
                patch('gaf_ai.magpie_gateway.magpie_base_url', return_value='http://127.0.0.1:3425'):
            self.assertEqual(_output_cap('unknown-limit', 'http://127.0.0.1:3425/v1', 8192), 8192)

    def test_catalog_failure_falls_back_to_configured(self):
        """目录请求炸了不能连累生成 —— 退回配置值，不抛。"""
        from gaf_ai.agent.llm_adapter import _output_cap

        with patch('gaf_ai.magpie_gateway.magpie_model_catalog', side_effect=RuntimeError('boom')), \
                patch('gaf_ai.magpie_gateway.is_magpie_endpoint', return_value=True), \
                patch('gaf_ai.magpie_gateway.magpie_base_url', return_value='http://127.0.0.1:3425'):
            self.assertEqual(_output_cap('m', 'http://127.0.0.1:3425/v1', 4096), 4096)

    def test_preferred_level_reads_db_max_tokens(self):
        """``build_agent_llm`` 的第一档必须把 ``LLMConfig.max_tokens`` 传下去。"""
        from gaf_ai.agent import llm_adapter

        config = MagicMock()
        config.default_model = 'gpt-4o-mini'
        config.api_base = 'https://api.openai.com/v1'
        config.get_api_key.return_value = 'sk-x'
        config.max_tokens = 8192

        with patch('gaf_ai.llm_service._get_llm_config', return_value=config), \
                patch('gaf_ai.llm_service._settings_get', return_value=None), \
                patch.object(llm_adapter, 'ChatOpenAI') as chat:
            llm_adapter.build_agent_llm()
            self.assertEqual(chat.call_args.kwargs['max_tokens'], 8192)


class CallLLMOutputCapTest(SimpleTestCase):
    """``call_llm`` 这一路也读配置与目录 —— TD-442 的另一半。

    从前只有 Agent 那一路读了 ``LLMConfig.max_tokens``，QA / 技能 / 调试走的是
    ``call_llm`` 的签名缺省 4096，设置页改输出上限对它们不生效。
    """

    def _call(self, *, configured_max_tokens, catalog_rows=None, requested=None):
        """跑一次 ``call_llm``，返回实际发给 router 的 ``max_tokens``。"""
        from gaf_ai import llm_service

        config = MagicMock()
        config.max_tokens = configured_max_tokens
        config.api_base = 'http://127.0.0.1:3425/v1'
        config.default_model = 'group/cheap-first'

        with patch('gaf_ai.llm_service._get_llm_config', return_value=config), \
                patch('gaf_ai.magpie_gateway.is_magpie_endpoint', return_value=True), \
                patch('gaf_ai.magpie_gateway.magpie_base_url', return_value='http://127.0.0.1:3425'), \
                patch('gaf_ai.magpie_gateway.magpie_model_catalog',
                      return_value=catalog_rows or []) as catalog, \
                patch.object(llm_service, '_get_llm_router') as router_factory:
            router_factory.return_value.chat.return_value = {
                'content': 'ok',
                'usage': {'input_tokens': 1, 'output_tokens': 1},
                'model': 'group/cheap-first',
                'route': 'preferred',
            }
            llm_service.call_llm(
                [{'role': 'user', 'content': 'hi'}],
                **({'max_tokens': requested} if requested is not None else {}),
            )
        return router_factory.return_value.chat.call_args.kwargs['max_tokens'], catalog

    def test_reads_db_max_tokens(self):
        """DB 里把上限改成 8192 ⇒ 这一发就该发 8192，不再是签名缺省 4096。"""
        sent, _ = self._call(configured_max_tokens=8192)
        self.assertEqual(sent, 8192)

    def test_catalog_limit_caps_db_value(self):
        """目录声明模型上限更小 ⇒ 按目录封顶，免得供应商回 400。"""
        sent, catalog = self._call(
            configured_max_tokens=8192,
            catalog_rows=[{'id': 'group/cheap-first', 'max_output_tokens': 512}],
        )
        self.assertEqual(sent, 512)
        catalog.assert_called_once()

    def test_caller_request_wins_when_smaller(self):
        """调用方点名要更小的值（设置页连通性测试只要 10）⇒ 不被配置抬上去。"""
        sent, _ = self._call(configured_max_tokens=8192, requested=10)
        self.assertEqual(sent, 10)
