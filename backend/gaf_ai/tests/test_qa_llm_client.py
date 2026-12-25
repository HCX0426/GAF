"""Tests for OpenAIClient HTTP integration (migrated from qa app — 2026-08-04).

Covers OpenAIClient:
- chat() with mocked requests.post (success path)
- chat() raises LLMTimeoutError on requests.Timeout
- chat() raises LLMAPIError on HTTP error (raise_for_status)
- chat() raises LLMAPIError on JSON parse error
- chat() parses choices[0].message.content correctly
- chat() parses usage tokens correctly
- chat() forwards model/temperature/max_tokens/kwargs in payload
- chat() sends Bearer auth header
- stream_chat() yields content chunks from SSE lines
- stream_chat() raises LLMTimeoutError on timeout
- stream_chat() raises LLMAPIError on HTTP error
- stream_chat() stops at [DONE] marker
- stream_chat() skips malformed JSON chunks
- LLMClient backward-compat alias
- MODEL_CONFIGS defaults for openai/deepseek/custom
"""
import json
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.test import SimpleTestCase

from gaf_ai.qa_llm_client import (
    MODEL_CONFIGS,
    LLMAPIError,
    LLMClient,
    LLMTimeoutError,
    OpenAIClient,
)

pytestmark = pytest.mark.unit


def _mock_response(json_data=None, status_code=200, content=None):
    """Build a mock requests.Response."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data or {}
    resp.content = content if content is not None else (json.dumps(json_data or {}).encode())
    resp.raise_for_status = MagicMock(
        side_effect=requests.exceptions.HTTPError(response=resp) if status_code >= 400 else None
    )
    return resp


class OpenAIClientChatTest(SimpleTestCase):
    """Tests for OpenAIClient.chat() HTTP integration."""

    def _make_client(self, **kwargs):
        defaults = {
            'api_key': 'sk-test',
            'provider': 'custom',
            'base_url': 'https://fake.api/v1',
            'model': 'test-model',
            'timeout': 30,
        }
        defaults.update(kwargs)
        return OpenAIClient(**defaults)

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_success_returns_content_and_usage(self, mock_post):
        """Successful chat returns dict with content/usage/model."""
        mock_post.return_value = _mock_response({
            'choices': [{'message': {'content': 'Hello!'}}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15},
            'model': 'test-model',
        })
        client = self._make_client()
        result = client.chat(messages=[{'role': 'user', 'content': 'hi'}])
        self.assertEqual(result['content'], 'Hello!')
        self.assertEqual(result['usage']['input_tokens'], 10)
        self.assertEqual(result['usage']['output_tokens'], 5)
        self.assertEqual(result['usage']['total_tokens'], 15)
        self.assertEqual(result['model'], 'test-model')

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_sends_bearer_auth_header(self, mock_post):
        """Authorization header should be 'Bearer {api_key}'."""
        mock_post.return_value = _mock_response({'choices': [{'message': {'content': 'ok'}}]})
        client = self._make_client(api_key='sk-secret')
        client.chat(messages=[{'role': 'user', 'content': 'hi'}])
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs['headers']['Authorization'], 'Bearer sk-secret')
        self.assertEqual(kwargs['headers']['Content-Type'], 'application/json')

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_forwards_model_temperature_max_tokens(self, mock_post):
        """Payload should include model, messages, temperature, max_tokens."""
        mock_post.return_value = _mock_response({'choices': [{'message': {'content': 'ok'}}]})
        client = self._make_client()
        client.chat(
            messages=[{'role': 'user', 'content': 'hi'}],
            model='override-model',
            temperature=0.1,
            max_tokens=100,
        )
        _, kwargs = mock_post.call_args
        payload = kwargs['json']
        self.assertEqual(payload['model'], 'override-model')
        self.assertEqual(payload['temperature'], 0.1)
        self.assertEqual(payload['max_tokens'], 100)
        self.assertEqual(payload['messages'], [{'role': 'user', 'content': 'hi'}])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_uses_default_model_when_not_overridden(self, mock_post):
        """When model=None, the client's default model is used."""
        mock_post.return_value = _mock_response({'choices': [{'message': {'content': 'ok'}}]})
        client = self._make_client(model='default-m')
        client.chat(messages=[])
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs['json']['model'], 'default-m')

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_timeout_raises_llm_timeout_error(self, mock_post):
        """requests.Timeout → LLMTimeoutError."""
        mock_post.side_effect = requests.exceptions.Timeout('timed out')
        client = self._make_client()
        with self.assertRaises(LLMTimeoutError):
            client.chat(messages=[])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_http_error_raises_llm_api_error(self, mock_post):
        """HTTP 4xx/5xx → LLMAPIError."""
        mock_post.side_effect = requests.exceptions.HTTPError('500 error')
        client = self._make_client()
        with self.assertRaises(LLMAPIError):
            client.chat(messages=[])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_json_parse_error_raises_llm_api_error(self, mock_post):
        """If response.json() fails, LLMAPIError is raised."""
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.side_effect = ValueError('not JSON')
        mock_post.return_value = resp
        client = self._make_client()
        with self.assertRaises(LLMAPIError):
            client.chat(messages=[])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_empty_choices_returns_empty_content(self, mock_post):
        """If choices array is empty, content should be ''."""
        mock_post.return_value = _mock_response({'choices': [], 'usage': {}})
        client = self._make_client()
        result = client.chat(messages=[])
        self.assertEqual(result['content'], '')

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_missing_choices_key_returns_empty_content(self, mock_post):
        """If 'choices' key is missing entirely, content should be ''."""
        mock_post.return_value = _mock_response({})
        client = self._make_client()
        result = client.chat(messages=[])
        self.assertEqual(result['content'], '')

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_extra_kwargs_included_in_payload(self, mock_post):
        """Extra kwargs (e.g. top_p) should be added to the payload."""
        mock_post.return_value = _mock_response({'choices': [{'message': {'content': 'ok'}}]})
        client = self._make_client()
        client.chat(messages=[], top_p=0.9, frequency_penalty=0.5)
        _, kwargs = mock_post.call_args
        payload = kwargs['json']
        self.assertEqual(payload['top_p'], 0.9)
        self.assertEqual(payload['frequency_penalty'], 0.5)


class OpenAIClientStreamChatTest(SimpleTestCase):
    """Tests for OpenAIClient.stream_chat() SSE parsing."""

    def _make_client(self, **kwargs):
        defaults = {
            'api_key': 'sk-test',
            'provider': 'custom',
            'base_url': 'https://fake.api/v1',
            'model': 'test-model',
            'timeout': 30,
        }
        defaults.update(kwargs)
        return OpenAIClient(**defaults)

    def _mock_stream_response(self, lines):
        """Mock a streaming response with SSE lines."""
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.iter_lines.return_value = [line.encode('utf-8') if isinstance(line, str) else line for line in lines]
        return resp

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_yields_content_chunks(self, mock_post):
        """SSE 'data: {...}' lines with delta.content are yielded."""
        lines = [
            'data: ' + json.dumps({'choices': [{'delta': {'content': 'Hello'}}]}),
            'data: ' + json.dumps({'choices': [{'delta': {'content': ' world'}}]}),
            'data: [DONE]',
        ]
        mock_post.return_value = self._mock_stream_response(lines)
        client = self._make_client()
        chunks = list(client.stream_chat(messages=[]))
        self.assertEqual(chunks, ['Hello', ' world'])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_tolerates_empty_choices_usage_tail(self, mock_post):
        """``[DONE]`` 前那个只带 ``usage`` 的尾块 ``choices`` 是空列表, 不能炸。

        回归: 从前直接取 ``choices[0]``, 抛 ``IndexError``, 被外层
        ``except Exception`` 包成"流式调用失败" —— 内容其实已经收完, 用户看到的
        却是报错。网关(以及不少 OpenAI 兼容实现)都会发这个尾块。
        """
        lines = [
            'data: ' + json.dumps({'choices': [{'delta': {'content': 'Hello'}}]}),
            'data: ' + json.dumps({
                'choices': [],
                'usage': {'prompt_tokens': 5, 'completion_tokens': 1, 'total_tokens': 6},
            }),
            'data: [DONE]',
        ]
        mock_post.return_value = self._mock_stream_response(lines)
        client = self._make_client()
        self.assertEqual(list(client.stream_chat(messages=[])), ['Hello'])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_stops_at_done_marker(self, mock_post):
        """The [DONE] marker stops the stream."""
        lines = [
            'data: ' + json.dumps({'choices': [{'delta': {'content': 'A'}}]}),
            'data: [DONE]',
            'data: ' + json.dumps({'choices': [{'delta': {'content': 'should not appear'}}]}),
        ]
        mock_post.return_value = self._mock_stream_response(lines)
        client = self._make_client()
        chunks = list(client.stream_chat(messages=[]))
        self.assertEqual(chunks, ['A'])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_skips_empty_lines(self, mock_post):
        """Empty lines in the stream are skipped."""
        lines = ['', 'data: ' + json.dumps({'choices': [{'delta': {'content': 'X'}}]}), '', 'data: [DONE]']
        mock_post.return_value = self._mock_stream_response(lines)
        client = self._make_client()
        chunks = list(client.stream_chat(messages=[]))
        self.assertEqual(chunks, ['X'])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_skips_lines_without_data_prefix(self, mock_post):
        """Lines that don't start with 'data: ' are skipped."""
        lines = [
            ': comment line',
            'event: ping',
            'data: ' + json.dumps({'choices': [{'delta': {'content': 'Y'}}]}),
            'data: [DONE]',
        ]
        mock_post.return_value = self._mock_stream_response(lines)
        client = self._make_client()
        chunks = list(client.stream_chat(messages=[]))
        self.assertEqual(chunks, ['Y'])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_skips_malformed_json(self, mock_post):
        """Malformed JSON chunks are skipped (no crash)."""
        lines = [
            'data: {broken json',
            'data: ' + json.dumps({'choices': [{'delta': {'content': 'Z'}}]}),
            'data: [DONE]',
        ]
        mock_post.return_value = self._mock_stream_response(lines)
        client = self._make_client()
        chunks = list(client.stream_chat(messages=[]))
        self.assertEqual(chunks, ['Z'])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_skips_chunks_with_no_content(self, mock_post):
        """Chunks where delta.content is empty/missing are skipped."""
        lines = [
            'data: ' + json.dumps({'choices': [{'delta': {'role': 'assistant'}}]}),
            'data: ' + json.dumps({'choices': [{'delta': {'content': ''}}]}),
            'data: ' + json.dumps({'choices': [{'delta': {'content': 'real'}}]}),
            'data: [DONE]',
        ]
        mock_post.return_value = self._mock_stream_response(lines)
        client = self._make_client()
        chunks = list(client.stream_chat(messages=[]))
        self.assertEqual(chunks, ['real'])

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_timeout_raises_llm_timeout_error(self, mock_post):
        """requests.Timeout → LLMTimeoutError."""
        mock_post.side_effect = requests.exceptions.Timeout('timed out')
        client = self._make_client()
        with self.assertRaises(LLMTimeoutError):
            list(client.stream_chat(messages=[]))

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_http_error_raises_llm_api_error(self, mock_post):
        """HTTP error → LLMAPIError."""
        mock_post.side_effect = requests.exceptions.HTTPError('502')
        client = self._make_client()
        with self.assertRaises(LLMAPIError):
            list(client.stream_chat(messages=[]))

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_payload_includes_stream_true(self, mock_post):
        """The stream payload should include 'stream': True."""
        mock_post.return_value = self._mock_stream_response(['data: [DONE]'])
        client = self._make_client()
        list(client.stream_chat(messages=[]))
        _, kwargs = mock_post.call_args
        self.assertTrue(kwargs['json']['stream'])
        self.assertTrue(kwargs['stream'])


class ModelConfigsTest(SimpleTestCase):
    """Tests for MODEL_CONFIGS defaults and LLMClient alias."""

    def test_openai_config(self):
        cfg = MODEL_CONFIGS['openai']
        self.assertEqual(cfg['base_url'], 'https://api.openai.com/v1')
        self.assertEqual(cfg['chat_endpoint'], '/chat/completions')
        self.assertEqual(cfg['default_model'], 'gpt-4o')

    def test_deepseek_config(self):
        cfg = MODEL_CONFIGS['deepseek']
        self.assertEqual(cfg['base_url'], 'https://api.deepseek.com/v1')
        self.assertEqual(cfg['default_model'], 'deepseek-chat')

    def test_custom_config_has_empty_defaults(self):
        cfg = MODEL_CONFIGS['custom']
        self.assertEqual(cfg['base_url'], '')
        self.assertEqual(cfg['default_model'], '')

    def test_llm_client_alias_is_openai_client(self):
        """LLMClient is a backward-compat alias for OpenAIClient."""
        self.assertIs(LLMClient, OpenAIClient)

    def test_openai_client_uses_provider_config_defaults(self):
        """When base_url/model not passed, provider config defaults are used."""
        client = OpenAIClient(api_key='sk-x', provider='openai')
        self.assertEqual(client.base_url, 'https://api.openai.com/v1')
        self.assertEqual(client.model, 'gpt-4o')

    def test_openai_client_explicit_overrides(self):
        """Explicit base_url/model override provider config."""
        client = OpenAIClient(api_key='sk-x', provider='openai', base_url='https://custom.api/v1', model='custom-model')
        self.assertEqual(client.base_url, 'https://custom.api/v1')
        self.assertEqual(client.model, 'custom-model')

    def test_unknown_provider_falls_back_to_custom(self):
        """Unknown provider uses 'custom' config (empty defaults)."""
        client = OpenAIClient(api_key='sk-x', provider='unknown_provider')
        self.assertEqual(client.base_url, '')
        self.assertEqual(client.model, '')

    def test_chat_stream_alias_works(self):
        """chat_stream() is a deprecated alias for stream_chat()."""
        client = OpenAIClient(api_key='sk-x', provider='custom', base_url='https://fake', model='m')
        self.assertTrue(callable(getattr(client, 'chat_stream', None)))


class OpenAIClientPropertiesTest(SimpleTestCase):
    """Tests for OpenAIClient property accessors."""

    def test_provider_property(self):
        client = OpenAIClient(api_key='sk-x', provider='deepseek')
        self.assertEqual(client.provider, 'deepseek')

    def test_base_url_property(self):
        client = OpenAIClient(api_key='sk-x', provider='custom', base_url='https://my.api/v1')
        self.assertEqual(client.base_url, 'https://my.api/v1')

    def test_model_property(self):
        client = OpenAIClient(api_key='sk-x', provider='custom', model='my-model')
        self.assertEqual(client.model, 'my-model')

    def test_timeout_stored(self):
        client = OpenAIClient(api_key='sk-x', provider='custom', timeout=60)
        self.assertEqual(client._timeout, 60)

class NormalizeBaseUrlTest(SimpleTestCase):
    """TD-431: 端点归一 —— 整条端点粘进来也要能用。"""

    def test_strips_known_endpoint_suffixes(self):
        from gaf_ai.qa_llm_client import normalize_llm_base_url

        cases = {
            'http://127.0.0.1:3425/v1/chat/completions': 'http://127.0.0.1:3425/v1',
            'http://127.0.0.1:3425/v1/responses': 'http://127.0.0.1:3425/v1',
            'http://127.0.0.1:3425/v1/completions': 'http://127.0.0.1:3425/v1',
            'https://api.deepseek.com/chat/completions': 'https://api.deepseek.com',
            # 本机网关是多协议的: 用户会从文档里照抄 Anthropic / Gemini 的整条地址。
            # 只裁尾巴, 不推断 base 该不该带 /v1 —— 那由用户在 URL 里写。
            'https://api.anthropic.com/v1/messages': 'https://api.anthropic.com/v1',
            'https://api.anthropic.com/v1/messages/count_tokens': 'https://api.anthropic.com/v1',
            'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:generateContent':
                'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro',
            'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:streamGenerateContent':
                'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro',
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_llm_base_url(raw), expected)

    def test_keeps_base_and_custom_paths_untouched(self):
        """base 原样保留; 自定义路径不动 (自建网关常有 /v1/proxy/llm 这类前缀)。"""
        from gaf_ai.qa_llm_client import normalize_llm_base_url

        for raw in (
            'http://127.0.0.1:3425/v1',
            'http://127.0.0.1:3425/v1/proxy/llm',
            'https://open.bigmodel.cn/api/paas/v4',
        ):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_llm_base_url(raw), raw)

    def test_strips_trailing_slash_and_handles_empty(self):
        from gaf_ai.qa_llm_client import normalize_llm_base_url

        self.assertEqual(normalize_llm_base_url('http://127.0.0.1:3425/v1/'), 'http://127.0.0.1:3425/v1')
        self.assertEqual(
            normalize_llm_base_url('http://127.0.0.1:3425/v1/chat/completions/'),
            'http://127.0.0.1:3425/v1',
        )
        self.assertEqual(normalize_llm_base_url(''), '')
        self.assertIsNone(normalize_llm_base_url(None))

    def test_client_normalizes_before_use(self):
        """构造客户端时归一, 请求 URL 不会拼成 …/chat/completions/chat/completions。"""
        client = OpenAIClient(
            api_key='magpie-gaf',
            provider='custom',
            base_url='http://127.0.0.1:3425/v1/chat/completions',
            model='gpt-4o-mini',
        )
        self.assertEqual(client.base_url, 'http://127.0.0.1:3425/v1')


class HttpErrorReasonTest(SimpleTestCase):
    """TD-430 输入侧: HTTP 错误带出结构化 status_code / reason。"""

    def test_failure_reasons_are_classified(self):
        """402/429 → quota; 401/403 → auth; 超时 → transport (三种处置各不相同)。"""
        client = OpenAIClient(
            api_key='sk-test', provider='custom',
            base_url='https://fake.api/v1', model='m', timeout=5,
        )
        cases = [
            ('402', _mock_response({}, status_code=402), None, LLMAPIError, 'quota', 402),
            ('429', _mock_response({}, status_code=429), None, LLMAPIError, 'quota', 429),
            ('401', _mock_response({}, status_code=401), None, LLMAPIError, 'auth', 401),
            ('403', _mock_response({}, status_code=403), None, LLMAPIError, 'auth', 403),
            ('timeout', None, requests.exceptions.Timeout(), LLMTimeoutError, 'transport', None),
        ]
        for name, resp, side_effect, exc_type, expected, status_code in cases:
            with (
                self.subTest(name),
                patch('requests.post', return_value=resp, side_effect=side_effect),
                self.assertRaises(exc_type) as ctx,
            ):
                client.chat([{'role': 'user', 'content': 'hi'}])
            self.assertEqual(ctx.exception.reason, expected)
            self.assertEqual(getattr(ctx.exception, 'status_code', None), status_code)


class NoEnvProxyTest(SimpleTestCase):
    """环回请求不能吃 ``HTTP_PROXY`` / ``HTTPS_PROXY``（TD-439）。

    回归: 从前把 ``trust_env`` 当关键字传给 ``requests.post`` —— 那是 ``Session`` 的
    属性, 不是 ``post`` 的关键字。``requests`` 直接抛 ``TypeError``, 于是每一发都
    失败, 报错还写成"LLM 调用失败", 看起来像网关的问题。
    """

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_chat_sends_empty_proxies_never_trust_env(self, mock_post):
        """``trust_env`` 不能当 ``post`` 的关键字; 空 ``proxies`` 才能压过环境变量。"""
        mock_post.return_value = _mock_response(
            {'choices': [{'message': {'content': 'ok'}}], 'model': 'm'},
        )
        client = OpenAIClient(
            api_key='magpie-gaf', provider='custom',
            base_url='http://127.0.0.1:3425/v1', model='group/cheap-first', timeout=5,
        )
        result = client.chat([{'role': 'user', 'content': 'hi'}])

        self.assertEqual(result['content'], 'ok')
        kwargs = mock_post.call_args.kwargs
        self.assertNotIn(
            'trust_env', kwargs,
            'trust_env 是 Session 的属性, 传给 post 会 TypeError',
        )
        self.assertEqual(kwargs['proxies'], {'http': None, 'https': None})

    @patch('gaf_ai.qa_llm_client.requests.post')
    def test_stream_sends_empty_proxies_never_trust_env(self, mock_post):
        mock_post.return_value = MagicMock(
            raise_for_status=MagicMock(),
            iter_lines=MagicMock(return_value=[b'data: [DONE]']),
        )
        client = OpenAIClient(
            api_key='magpie-gaf', provider='custom',
            base_url='http://127.0.0.1:3425/v1', model='group/cheap-first', timeout=5,
        )
        list(client.stream_chat([{'role': 'user', 'content': 'hi'}]))

        kwargs = mock_post.call_args.kwargs
        self.assertNotIn('trust_env', kwargs)
        self.assertEqual(kwargs['proxies'], {'http': None, 'https': None})
        self.assertTrue(kwargs['stream'])
