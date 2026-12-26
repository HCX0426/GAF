"""RAG 是可选能力：缺依赖时降级而不是报错，且状态可被界面读到。

为什么有这组用例：RAG 栈（chromadb + fastembed，约 74 MB）默认**不进**基础
安装 —— 它的嵌入模型本来就是运行时联网下载的，不随安装包走。装包因此小得多，
代价是「语义检索默认不可用」。这几条钉住降级行为与状态端点，避免以后
有人把可选栈挪回基础依赖时静默改变行为。
"""

from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from gaf_ai.rag import rag_available


def _unwrap(resp):
    """适配 unified_response 信封。"""
    data = resp.data
    if isinstance(data, dict) and 'data' in data and 'code' in data and 'message' in data:
        return data['data']
    return data


class TestRagAvailability(TestCase):
    """rag_available() 的判定。"""

    def test_reports_unavailable_when_chromadb_missing(self):
        with mock.patch('gaf_ai.rag.CHROMADB_AVAILABLE', False):
            self.assertFalse(rag_available())

    def test_reports_unavailable_when_collection_missing(self):
        """chromadb 装了但连不上库（_collection 为 None）同样算不可用。"""
        retriever = mock.Mock()
        retriever._collection = None
        with mock.patch('gaf_ai.rag._load_chromadb', return_value=True), mock.patch(
            'gaf_ai.rag.get_rag_retriever', return_value=retriever
        ):
            self.assertFalse(rag_available())

    def test_reports_available_when_collection_present(self):
        retriever = mock.Mock()
        retriever._collection = mock.Mock()
        with mock.patch('gaf_ai.rag._load_chromadb', return_value=True), mock.patch(
            'gaf_ai.rag.get_rag_retriever', return_value=retriever
        ):
            self.assertTrue(rag_available())


class TestRagStatusEndpoint(TestCase):
    """GET /api/v2/ai/rag-status/"""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='rag_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )

    def test_requires_authentication(self):
        response = self.client.get('/api/v2/ai/rag-status/')
        self.assertIn(response.status_code, (401, 403))

    def test_reports_unavailable_with_install_hint(self):
        self.client.force_authenticate(user=self.admin)
        with mock.patch('gaf_ai.rag.rag_available', return_value=False):
            response = self.client.get('/api/v2/ai/rag-status/')
        self.assertEqual(response.status_code, 200)
        body = _unwrap(response)
        self.assertFalse(body['available'])
        self.assertIn('install_rag', body['install_hint'])

    def test_reports_available_without_hint(self):
        self.client.force_authenticate(user=self.admin)
        with mock.patch('gaf_ai.rag.rag_available', return_value=True):
            response = self.client.get('/api/v2/ai/rag-status/')
        self.assertEqual(response.status_code, 200)
        body = _unwrap(response)
        self.assertTrue(body['available'])
        self.assertIsNone(body['install_hint'])
