"""URL 路由反向解析与权限护栏。

从 ``test_views.py`` 按被测场景拆出（TD-437）: 只搬代码, 断言未改。
URL prefix: /api/v2/pipeline/
"""
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from pipeline.tests.pipeline_views_test_helpers import (
    CHAIN_NODES_URL,
    PIPELINE_URL,
    RECORDING_URL,
    TASK_CHAIN_URL,
    _login,
)


class URLRoutingTests(TestCase):
    """Verify all URL routes in urls.py are accessible."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='url_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        _login(self.client, 'url_admin', 'AdminPass123!')

    def test_pipelines_list_route(self):
        resp = self.client.get(PIPELINE_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_pipeline_validate_route(self):
        resp = self.client.post(f'{PIPELINE_URL}validate/', {'graph_data': {}}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_pipeline_estimate_time_route(self):
        resp = self.client.post(f'{PIPELINE_URL}estimate-time/', {'graph_data': {}}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_task_chains_list_route(self):
        resp = self.client.get(TASK_CHAIN_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_recordings_list_route(self):
        resp = self.client.get(RECORDING_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_chain_nodes_list_route(self):
        resp = self.client.get(CHAIN_NODES_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_chain_nodes_check_circular_route(self):
        resp = self.client.post(f'{CHAIN_NODES_URL}check-circular/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
