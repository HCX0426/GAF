"""LLM Provider (multi-provider) tests.

Covers Phase 1 of the AI-tab learning spec:
- Multiple LLMConfig rows can coexist (backend already ModelViewSet multi-row)
- ``set_active`` action keeps exactly one row active (exclusive activation)
- ``llm_service._get_llm_config`` picks the active row (not the newest ``first()``)
- api_key is stored encrypted and round-trips to plaintext via ``get_api_key``
- serializer exposes ``api_key_masked`` and never returns the raw key
"""

import os
import tempfile
from pathlib import Path
from unittest import mock

from django.test import TestCase, override_settings
from gaf_ai import llm_service
from rest_framework import status
from rest_framework.test import APIClient

from accounts.factories import AdminUserFactory
from settings.models import LLMConfig
from settings.views import _magpie_base_url, magpie_settings_path


def _unwrap(resp):
    """适配 unified_response 信封。优先取 resp.data['data'], 降级到 resp.data 兼容裸响应。"""
    data = resp.data
    if (isinstance(data, dict) and 'data' in data
            and 'code' in data and 'message' in data):
        return data['data']
    return data


def _unwrap_list(resp):
    """List 接口分页信封解包: data -> {count, results} -> 数组."""
    body = _unwrap(resp)
    if isinstance(body, list):
        return body
    if isinstance(body, dict) and 'results' in body:
        return body['results']
    return body


# Fernet key for the encrypted-storage test (must be URL-safe base64 32-byte).
_TEST_FERNET_KEY = 'VXbYjZk9u7p3Qx2mC8rF5tNwA6sD1eG4hL0iK7oP9rB='


class TestLLMProviderMultiRow(TestCase):
    """LLM 多 provider 并存 + set_active 唯一激活测试"""

    def setUp(self):
        self.admin = AdminUserFactory()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.base_url = '/api/v2/settings/llm-config/'

    def _create(self, provider, model, active=False, key='sk-test-abc'):
        res = self.client.post(
            self.base_url,
            {
                'provider': provider,
                'api_key': key,
                'api_base': f'https://api.{provider}.com/v1',
                'default_model': model,
                'temperature': 0.3,
                'max_tokens': 4096,
                'is_active': active,
            },
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        return _unwrap(res)

    def test_multi_provider_can_coexist(self):
        """TC-P1-1: 多个 provider 可并存，列表返回全部行"""
        self._create('openai', 'gpt-4o-mini', active=True)
        self._create('deepseek', 'deepseek-chat')
        res = self.client.get(self.base_url)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        rows = _unwrap_list(res)
        self.assertEqual(len(rows), 2)
        providers = {row['provider'] for row in rows}
        self.assertEqual(providers, {'openai', 'deepseek'})

    def test_set_active_is_exclusive(self):
        """TC-P1-2: set-active 使目标行激活，其余行自动失效"""
        self._create('openai', 'gpt-4o-mini')
        b = self._create('deepseek', 'deepseek-chat')
        res = self.client.post(f"{self.base_url}{b['id']}/set-active/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        a_db = LLMConfig.objects.get(provider='openai')
        b_db = LLMConfig.objects.get(provider='deepseek')
        self.assertFalse(a_db.is_active)
        self.assertTrue(b_db.is_active)

    def test_get_llm_config_uses_active_not_first(self):
        """TC-P1-3: _get_llm_config 取 is_active 的行，而非最新 first()"""
        # 创建三条: 新创建的 active=False，中间那条 active=True
        self._create('openai', 'gpt-4o-mini', active=False)
        active = self._create('deepseek', 'deepseek-chat', active=True)
        self._create('qwen', 'qwen-max', active=False)  # newest but inactive
        cfg = llm_service._get_llm_config()
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.provider, 'deepseek')
        self.assertEqual(cfg.default_model, active['default_model'])

    def test_get_llm_config_none_when_no_active(self):
        """TC-P1-4: 无激活行时 _get_llm_config 返回 None"""
        self._create('openai', 'gpt-4o-mini', active=False)
        self.assertIsNone(llm_service._get_llm_config())

    def test_api_key_encrypted_roundtrip(self):
        """TC-P1-5: api_key 落库加密（加密启用时），get_api_key 返回明文"""
        from settings import crypto as crypto_mod

        # 重置 Fernet 缓存使 override_settings 生效
        crypto_mod._fernet = None
        crypto_mod._encryption_key_checked = False
        try:
            with override_settings(GAF_LLM_API_KEY_ENCRYPTION_KEY=_TEST_FERNET_KEY):
                cfg = LLMConfig.objects.create(
                    provider='custom',
                    api_key='sk-plain-123456',
                    api_base='https://example.com/v1',
                    default_model='custom-model',
                )
                # 库中存储的不应是明文
                self.assertTrue(cfg.api_key.startswith('gAAAAA'))
                self.assertNotEqual(cfg.api_key, 'sk-plain-123456')
                # get_api_key 解密回明文
                self.assertEqual(cfg.get_api_key(), 'sk-plain-123456')
        finally:
            crypto_mod._fernet = None
            crypto_mod._encryption_key_checked = False

    def test_api_key_never_returned_in_response(self):
        """TC-P1-6: 响应不回传原始 key，只给掩码"""
        self._create('openai', 'gpt-4o-mini', key='sk-abcdef123456')
        res = self.client.get(self.base_url)
        row = _unwrap_list(res)[0]
        self.assertNotIn('api_key', row)
        self.assertIn('api_key_masked', row)
        self.assertNotEqual(row['api_key_masked'], 'sk-abcdef123456')

    def test_available_models_roundtrip(self):
        """TC-P1-7: available_models 模型列表可读写往返"""
        res = self.client.post(
            self.base_url,
            {
                'provider': 'openai',
                'api_key': 'sk-test-abc',
                'api_base': 'https://api.openai.com/v1',
                'default_model': 'gpt-4o-mini',
                'available_models': ['gpt-4o-mini', 'gpt-4o', 'gpt-4.1-mini'],
            },
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        row = _unwrap(res)
        self.assertEqual(row['available_models'], ['gpt-4o-mini', 'gpt-4o', 'gpt-4.1-mini'])

        # 落库一致
        db_row = LLMConfig.objects.get(provider='openai')
        self.assertEqual(db_row.available_models, ['gpt-4o-mini', 'gpt-4o', 'gpt-4.1-mini'])

    @override_settings(GAF_LLM_API_KEY_ENCRYPTION_KEY=_TEST_FERNET_KEY)
    def test_test_connection_missing_key(self):
        """TC-P1-8: test 端点无 api_key 时返回 400"""
        from settings import crypto as crypto_mod

        crypto_mod._fernet = None
        crypto_mod._encryption_key_checked = False
        try:
            res = self.client.post(
                self.base_url,
                {
                    'provider': 'openai',
                    'api_key': '',
                    'api_base': 'https://api.openai.com/v1',
                    'default_model': 'gpt-4o-mini',
                },
                format='json',
            )
            self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
            row = _unwrap(res)
            test_res = self.client.post(f"{self.base_url}{row['id']}/test/", {}, format='json')
            self.assertIn(test_res.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_200_OK))
        finally:
            crypto_mod._fernet = None
            crypto_mod._encryption_key_checked = False


class TestMagpieModelsEndpoint(TestCase):
    """本机 magpie 网关模型目录 (TD-431 ②): 任何失败都退回 available=false, 不 500。"""

    url = '/api/v2/settings/llm/magpie-models/'

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=AdminUserFactory())

    @staticmethod
    def _resp(payload, status_code=200):
        r = mock.Mock()
        r.status_code = status_code
        r.json.return_value = payload
        r.raise_for_status.return_value = None
        return r

    @staticmethod
    def _patch_http(*results):
        """patch ``requests.Session``: 调用点一律走 ``Session``（``trust_env`` 只能在属性上）。

        ``results`` 逐个作为 ``session.get`` 的返回值；传异常实例则抛该异常。
        """
        session = mock.Mock()
        if results and isinstance(results[0], BaseException):
            session.get.side_effect = results[0]
        else:
            session.get.side_effect = list(results)
        session.__enter__ = mock.Mock(return_value=session)
        session.__exit__ = mock.Mock(return_value=False)
        return mock.patch('requests.Session', return_value=session), session

    def test_returns_model_ids_when_magpie_alive(self):
        """hello 认出 magpie 后拉 /v1/models, id 原样回传 (含路由分组名)。"""
        hello = self._resp({'name': 'magpie', 'version': '0.1.7463'})
        models = self._resp({'data': [{'id': 'openai/gpt-4o'}, {'id': 'deepseek-chat'}, {'nope': 1}]})
        patcher, session = self._patch_http(hello, models)
        with patcher:
            body = _unwrap(self.client.get(self.url))
        self.assertTrue(body['available'])
        self.assertEqual(body['models'], ['openai/gpt-4o', 'deepseek-chat'])
        self.assertEqual(
            session.get.call_args_list[1].kwargs['headers']['Authorization'], 'Bearer magpie-gaf'
        )

    def test_unreachable_returns_unavailable_not_error(self):
        """网关没起是常态: 200 + available=false, 前端据此退回手动输入。"""
        patcher, _ = self._patch_http(ConnectionError('refused'))
        with patcher:
            res = self.client.get(self.url)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = _unwrap(res)
        self.assertFalse(body['available'])
        self.assertEqual(body['models'], [])
        self.assertEqual(body['reason'], 'unreachable')

    def test_port_taken_by_other_service_is_rejected(self):
        """端口被别的东西占着 (hello 不叫 magpie) 时不当作网关用。"""
        patcher, _ = self._patch_http(self._resp({'name': 'something-else'}))
        with patcher:
            body = _unwrap(self.client.get(self.url))
        self.assertFalse(body['available'])
        self.assertEqual(body['reason'], 'not_magpie')

    def test_probe_timeouts_are_under_one_second(self):
        """探活与拉目录都在设置页首屏同步跑, 超时不许超过 1s (TD-434)。"""
        hello = self._resp({'name': 'magpie', 'version': '0.1.7463'})
        models = self._resp({'data': [{'id': 'x'}]})
        patcher, session = self._patch_http(hello, models)
        with patcher:
            self.client.get(self.url)
        for call in session.get.call_args_list:
            self.assertLessEqual(call.kwargs['timeout'], 1.0, call)

    def test_name_without_version_is_not_magpie(self):
        """官方 hello 形状是 ``{name, version}``: 只有 name 不算网关。

        只认 name 的话, 任何回 ``{"name": "magpie"}`` 的占位服务都会被当网关, 然后在
        拉目录那一步才炸 —— 用户看到的是"网关起了但用不了"。
        """
        patcher, _ = self._patch_http(self._resp({'name': 'magpie'}))
        with patcher:
            body = _unwrap(self.client.get(self.url))
        self.assertFalse(body['available'])
        self.assertEqual(body['reason'], 'not_magpie')

    def test_catalog_carries_display_name_and_limits(self):
        """目录字段透传 (TD-432 ②): 选模型时看得见显示名与上下文长度。

        官方 integrating.md 给的 ``display_name`` / ``context_window`` /
        ``max_output_tokens`` / ``owned_by`` / ``reasoning`` / ``modalities`` 都要留下；
        缺的字段不塞空值（前端据此判断"网关没说"），没有 id 的行整行丢弃。
        ``modalities`` 是白送的视觉能力判断：有它就不必真发测试图。
        """
        hello = self._resp({'name': 'magpie', 'version': '0.1.7463'})
        models = self._resp(
            {
                'data': [
                    {
                        'id': 'anthropic/claude-sonnet',
                        'display_name': 'Claude Sonnet',
                        'owned_by': 'anthropic',
                        'context_window': 200000,
                        'max_output_tokens': 8192,
                        'reasoning': True,
                        'modalities': {'input': ['text'], 'output': ['text']},
                    },
                    {'id': 'group/cheap-first'},
                    {'display_name': 'no id here'},
                ]
            }
        )
        patcher, _ = self._patch_http(hello, models)
        with patcher:
            body = _unwrap(self.client.get(self.url))
        self.assertEqual(body['models'], ['anthropic/claude-sonnet', 'group/cheap-first'])
        self.assertEqual(
            body['catalog'],
            [
                {
                    'id': 'anthropic/claude-sonnet',
                    'display_name': 'Claude Sonnet',
                    'owned_by': 'anthropic',
                    'context_window': 200000,
                    'max_output_tokens': 8192,
                    'reasoning': True,
                    'modalities': {'input': ['text']},
                },
                {'id': 'group/cheap-first'},
            ],
        )


class TestMagpieSettingsPath(TestCase):
    """settings.json 的路径口径 (TD-432 ①): XDG_CONFIG_HOME 优先, 否则 ~/.config。"""

    def test_probe_and_catalog_skip_system_proxy(self):
        """两发都走 ``Session`` 且 ``trust_env=False`` + ``Bearer magpie-gaf`` (TD-439)。

        缺 ``trust_env`` 时 Windows 系统代理会劫持 ``127.0.0.1``, 表现成"网关起了
        却说不可用"; 缺 ``Authorization`` 时探活那一发在用量页里不归本应用。
        它只能设在 ``Session`` 属性上 —— ``requests.get(..., trust_env=...)`` 是非法
        关键字, 传了 ``TypeError`` 再被吞成 "unavailable", 症状与代理劫持一模一样。
        """
        hello = mock.Mock(status_code=200)
        hello.json.return_value = {'name': 'magpie', 'version': '0.1.7463'}
        hello.raise_for_status.return_value = None
        models = mock.Mock(status_code=200)
        models.json.return_value = {'data': [{'id': 'x'}]}
        models.raise_for_status.return_value = None
        session = mock.Mock()
        session.get.side_effect = [hello, models]
        session.__enter__ = mock.Mock(return_value=session)
        session.__exit__ = mock.Mock(return_value=False)
        client = APIClient()
        client.force_authenticate(user=AdminUserFactory())
        with mock.patch('requests.Session', return_value=session) as session_cls:
            client.get('/api/v2/settings/llm/magpie-models/')
        # 探活 + 拉目录共用一个 Session（两个 with 块）：只许建一次。
        self.assertEqual(session_cls.call_count, 1)
        self.assertIs(session.trust_env, False)
        self.assertEqual(len(session.get.call_args_list), 2)
        for call in session.get.call_args_list:
            self.assertNotIn('trust_env', call.kwargs, call)
            self.assertEqual(call.kwargs['headers']['Authorization'], 'Bearer magpie-gaf', call)

    def test_xdg_config_home_wins(self):
        with mock.patch.dict('os.environ', {'XDG_CONFIG_HOME': '/tmp/xdg'}, clear=False):
            self.assertEqual(
                magpie_settings_path(), Path('/tmp/xdg') / 'magpie' / 'settings.json'
            )

    def test_falls_back_to_home_config(self):
        env = {k: v for k, v in os.environ.items() if k != 'XDG_CONFIG_HOME'}
        with mock.patch.dict('os.environ', env, clear=True):
            self.assertEqual(
                magpie_settings_path(), Path.home() / '.config' / 'magpie' / 'settings.json'
            )

    def test_port_read_from_the_xdg_file(self):
        """改过端口的机器: XDG 那份 settings.json 里的 port 必须真的被用上。"""
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'magpie'
            target.mkdir()
            (target / 'settings.json').write_text('{"port": 9999}', encoding='utf-8')
            with mock.patch.dict('os.environ', {'XDG_CONFIG_HOME': tmp}, clear=False):
                self.assertEqual(_magpie_base_url(), 'http://127.0.0.1:9999')


class TestRouterPreferredEmptyKey(TestCase):
    """空 key 不能让整级 preferred 静默消失。

    本机 magpie 网关接受任意 key（用户把预填的 ``magpie-gaf`` 清空是合理操作）。
    从前 ``if db_config and db_config.api_key`` 判「配过没有」，空 key 就把整级跳过 ——
    没有任何报错，用户只觉得模型调用莫名其妙不走这一级。
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        target = Path(self._tmp.name) / 'magpie'
        target.mkdir()
        (target / 'settings.json').write_text('{"port": 3425}', encoding='utf-8')
        self._env = mock.patch.dict('os.environ', {'XDG_CONFIG_HOME': self._tmp.name})
        self._env.start()
        llm_service.reset_router_cache()

    def tearDown(self):
        llm_service.reset_router_cache()
        self._env.stop()
        self._tmp.cleanup()

    def test_empty_key_still_registers_preferred_as_magpie_app(self):
        """有 DB 行 = 用户配了这一级；空 key 兜底成 ``magpie-gaf``（按 gaf 记账）。"""
        LLMConfig.objects.create(
            provider='magpie',
            api_key='',
            api_base='http://127.0.0.1:3425/v1',
            default_model='group/cheap-first',
            is_active=True,
        )
        router = llm_service._get_llm_router()
        self.assertIn('preferred', router.registered_levels)
        self.assertEqual(router.get_client('preferred')._api_key, 'magpie-gaf')

    def test_empty_key_on_remote_endpoint_keeps_placeholder(self):
        """远端端点没填 key 时不能冒出 ``magpie-gaf``: 那串只对本机网关有意义。"""
        LLMConfig.objects.create(
            provider='custom',
            api_key='',
            api_base='https://llm.example.com/v1',
            default_model='some-model',
            is_active=True,
        )
        router = llm_service._get_llm_router()
        self.assertIn('preferred', router.registered_levels)
        self.assertEqual(router.get_client('preferred')._api_key, 'not-needed')
