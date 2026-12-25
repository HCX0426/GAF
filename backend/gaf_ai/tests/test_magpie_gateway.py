"""``gaf_ai.magpie_gateway`` 的口径测试: 端点识别与空 key 兜底。

这条链上有个真实故障：适配器那一路从前一律用 ``not-needed`` 占位，于是设置页的目录
请求按 ``gaf`` 记账、真正跑模型的那一发记到 ``not-needed`` 名下，用量页看不见它。
"""

import tempfile
from pathlib import Path
from unittest import mock

import pytest

from gaf_ai import magpie_gateway as gw


class _FakeSession:
    """替身 ``requests.Session``：记下属性与实参，不触网。"""

    def __init__(self, payload=None):
        self.payload = payload if payload is not None else {"data": []}
        self.trust_env = True
        self.closed = False
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        resp = mock.MagicMock()
        resp.raise_for_status = mock.MagicMock()
        resp.json.return_value = self.payload
        return resp

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        resp = mock.MagicMock()
        resp.raise_for_status = mock.MagicMock()
        resp.json.return_value = self.payload
        return resp

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


@pytest.fixture
def default_port():
    """把端口钉在缺省值上，避免本机真有 ``settings.json`` 改端口时用例随机器漂移。"""
    with mock.patch.object(gw, "magpie_port", return_value=gw.MAGPIE_DEFAULT_PORT):
        yield gw.MAGPIE_DEFAULT_PORT


@pytest.mark.parametrize(
    "base_url",
    [
        "http://127.0.0.1:3425",
        "http://127.0.0.1:3425/",
        "http://127.0.0.1:3425/v1",
        "http://localhost:3425/v1",
        "  http://127.0.0.1:3425  ",
    ],
)
def test_endpoint_recognised_as_magpie(default_port, base_url):
    assert gw.is_magpie_endpoint(base_url) is True


@pytest.mark.parametrize(
    "base_url",
    [
        None,
        "",
        "http://127.0.0.1:11434",          # 同机但换端口的 Ollama
        "http://192.168.1.5:3425/v1",      # 同端口但不是本机
        "https://api.openai.com/v1",
        "127.0.0.1:3425",                  # 没有 scheme
    ],
)
def test_other_endpoints_are_not_magpie(default_port, base_url):
    assert gw.is_magpie_endpoint(base_url) is False


def test_configured_key_wins(default_port):
    """用户自己填了 key 就照用 —— 网关接受任意 key, 不该被覆盖。"""
    assert gw.magpie_api_key("http://127.0.0.1:3425/v1", "sk-user") == "sk-user"


def test_empty_key_on_magpie_reports_app_name(default_port):
    """没填 key 且端点是网关 ⇒ ``magpie-gaf``, 这一发才按本应用记账。"""
    assert gw.magpie_api_key("http://127.0.0.1:3425/v1", "") == "magpie-gaf"
    assert gw.magpie_api_key("http://127.0.0.1:3425/v1", None) == "magpie-gaf"


def test_empty_key_elsewhere_uses_fallback(default_port):
    """本地 Ollama 之类不校验 key, 但要一个非空占位让 SDK 构造得起来。"""
    assert gw.magpie_api_key("http://127.0.0.1:11434/v1", "") == "not-needed"
    assert gw.magpie_api_key("http://127.0.0.1:11434/v1", None, "local") == "local"


def test_port_read_from_settings_file():
    """``settings.json`` 里的 port 真的被用上; 读不到就退回 3425。"""
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "magpie"
        target.mkdir()
        (target / "settings.json").write_text('{"port": 9999}', encoding="utf-8")
        with mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": tmp}, clear=False):
            assert gw.magpie_port() == 9999
            assert gw.magpie_base_url() == "http://127.0.0.1:9999"
            assert gw.is_magpie_endpoint("http://127.0.0.1:9999/v1") is True
            assert gw.is_magpie_endpoint("http://127.0.0.1:3425/v1") is False


def test_broken_settings_file_falls_back_to_default_port():
    """坏文件不是故障: 网关没装、文件半写都退回缺省端口。"""
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "magpie"
        target.mkdir()
        (target / "settings.json").write_text("{not json", encoding="utf-8")
        with mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": tmp}, clear=False):
            assert gw.magpie_port() == gw.MAGPIE_DEFAULT_PORT


_CATALOG_ROW = {
    "id": "group/cheap-first",
    "display_name": "免费优先",
    "owned_by": "opencode-zen-free",
    "context_window": 512000,
    "max_output_tokens": 128000,
    "reasoning": True,
    "modalities": {"input": ["text", "image"]},
}


def test_catalog_goes_through_session_never_requests_get():
    """目录请求只能走 ``Session``。

    回归: 从前把 ``trust_env`` 当关键字传给 ``requests.get`` —— 那是非法关键字,
    ``requests`` 抛 ``TypeError``, 又被 ``except`` 吞成"目录为空"。症状是网关明明
    起着(``/api/hello`` 有应答)、设置页却一个模型都列不出来, 且日志里没有报错。
    """
    fake = _FakeSession({"data": [_CATALOG_ROW]})

    def _boom(*_args, **_kwargs):
        raise AssertionError("模块级 requests.get 不接受 trust_env, 必须走 Session")

    with (
        mock.patch.object(gw.requests, "Session", return_value=fake),
        mock.patch.object(gw.requests, "get", side_effect=_boom),
    ):
        rows = gw.magpie_model_catalog(endpoint="http://127.0.0.1:3425", timeout=1.0)

    assert fake.trust_env is False, "环回请求不能吃 HTTP_PROXY / HTTPS_PROXY"
    url, kwargs = fake.calls[0]
    assert url == "http://127.0.0.1:3425/v1/models"
    assert kwargs["headers"]["Authorization"] == "Bearer magpie-gaf"
    assert "trust_env" not in kwargs
    assert fake.closed is True, "自己开的 session 要关"
    assert rows == [
        {
            "id": "group/cheap-first",
            "display_name": "免费优先",
            "owned_by": "opencode-zen-free",
            "context_window": 512000,
            "max_output_tokens": 128000,
            "reasoning": True,
            "modalities": {"input": ["text", "image"]},
        }
    ]


def test_catalog_borrowed_session_is_left_open():
    """调用方给的 session 由调用方管: 不覆盖它的 trust_env, 也不关它。"""
    fake = _FakeSession({"data": [_CATALOG_ROW]})
    fake.trust_env = True

    gw.magpie_model_catalog(endpoint="http://127.0.0.1:3425", timeout=1.0, session=fake)

    assert fake.trust_env is True
    assert fake.closed is False


def test_catalog_failure_returns_empty_list():
    """网关没起是常态, 不是故障: 失败返回空列表, 不抛。"""
    with mock.patch.object(gw.requests, "Session", side_effect=OSError("no gateway")):
        assert gw.magpie_model_catalog(endpoint="http://127.0.0.1:3425", timeout=1.0) == []
