"""``test_views_*.py`` 共用的登录辅助与 URL 常量（TD-437 拆分时抽出）。

拆 ``test_views.py`` 之前 ``_login`` / ``_unwrap`` / ``_get_results`` 与四个 URL
常量住在同一个文件里，三段都在用。按场景分文件后它们需要一个共同落点。

放 ``tests/`` 下而不是 ``conftest.py``：这些是普通函数与常量不是 fixture，
显式 import 比隐式注入更容易看出每个文件真正依赖什么。
"""

PIPELINE_URL = '/api/v2/pipeline/pipelines/'
TASK_CHAIN_URL = '/api/v2/pipeline/task-chains/'
RECORDING_URL = '/api/v2/pipeline/recordings/'
CHAIN_NODES_URL = '/api/v2/pipeline/chain-nodes/'

# A valid graph_data that passes PIPELINE_GRAPH_SCHEMA validation.
VALID_GRAPH = {
    'nodes': [
        {'id': 'n1', 'type': 'click', 'position': {'x': 0, 'y': 0},
         'data': {'x': 100, 'y': 200}},
    ],
    'edges': [],
}

VALID_GRAPH_2 = {
    'nodes': [
        {'id': 'n1', 'type': 'click', 'position': {'x': 0, 'y': 0},
         'data': {'x': 10, 'y': 20}},
        {'id': 'n2', 'type': 'swipe', 'position': {'x': 100, 'y': 100},
         'data': {'x1': 1, 'y1': 2, 'x2': 3, 'y2': 4}},
    ],
    'edges': [
        {'id': 'e1', 'source': 'n1', 'target': 'n2'},
    ],
}


def _login(client, username, password):
    """Login and set Bearer token on client. Returns the response.

    Task 4.49 (P0-12, 2026-07-28): 修复 token 取值路径。
    unified_response 信封返回 `{code, data: {access, ...}, message}`,
    但旧代码直接取 `resp.data['access']` 顶层,导致 30+ 测试在 setUp 失败。
    现优先取 `resp.data['data']['access']`,降级到 `resp.data['access']` 兼容裸响应。
    """
    resp = client.post('/api/v2/accounts/auth/login/', {
        'username': username, 'password': password,
    }, format='json')
    assert resp.status_code == 200, f'Login failed: {resp.status_code} {resp.data}'
    assert isinstance(resp.data, dict), f'Login resp not dict: {resp.data}'
    # 优先 unified_response 信封 (data.access),降级到裸响应 (access)
    if isinstance(resp.data.get('data'), dict) and 'access' in resp.data['data']:
        token = resp.data['data']['access']
    elif 'access' in resp.data:
        token = resp.data['access']
    else:
        raise AssertionError(f'Login resp missing access token: {resp.data}')
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    return resp


def _unwrap(resp):
    """Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封。
    优先取 resp.data['data'],降级到 resp.data 兼容裸响应。
    支持 data 字段为 dict (单对象/分页) 或 list (无分页列表)。
    用 code+message+data 三键同时存在判断,避免误判业务 dict 字段名 'data'。
    """
    data = resp.data
    # unified_response 信封: {code, message, data: <实际数据>}
    if (isinstance(data, dict) and 'data' in data
            and 'code' in data and 'message' in data):
        return data['data']
    return data


def _get_results(resp):
    """Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封 + 分页。
    先解信封, 再取分页 results 字段。
    """
    data = _unwrap(resp)
    if isinstance(data, dict) and 'results' in data:
        return data['results']
    return data
