"""Pipeline CRUD / 快照 / 恢复 / validate / estimate-time 视图。

从 ``test_views.py`` 按被测场景拆出（TD-437）: 只搬代码, 断言未改。
URL prefix: /api/v2/pipeline/
"""
from unittest import mock

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from workers.models import Worker

from accounts.models import User
from pipeline.models import Pipeline, PipelineSnapshot
from pipeline.tests.pipeline_views_test_helpers import (
    PIPELINE_URL,
    VALID_GRAPH,
    VALID_GRAPH_2,
    _get_results,
    _login,
    _unwrap,
)
from tasks.models import TaskExecution


class PipelineCRUDTests(TestCase):
    """Pipeline ViewSet CRUD: list, create, retrieve, update, destroy."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='pipe_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        self.operator = User.objects.create_user(
            username='pipe_op', password='OpPass123!', role=User.Role.OPERATOR,
        )
        _login(self.client, 'pipe_admin', 'AdminPass123!')

    def test_list_empty(self):
        resp = self.client.get(PIPELINE_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(_get_results(resp)), 0)

    def test_create_pipeline(self):
        resp = self.client.post(PIPELINE_URL, {
            'name': 'API Pipeline',
            'description': 'via API',
            'graph_data': VALID_GRAPH,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        unwrapped = _unwrap(resp)
        self.assertEqual(unwrapped['name'], 'API Pipeline')
        self.assertEqual(unwrapped['version'], 1)
        self.assertEqual(unwrapped['user'], self.admin.id)

    def test_create_pipeline_sets_user_automatically(self):
        """perform_create binds current user; 'user' is read-only."""
        resp = self.client.post(PIPELINE_URL, {
            'name': 'Auto User',
            'graph_data': VALID_GRAPH,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        pipe = Pipeline.objects.get(pk=_unwrap(resp)['id'])
        self.assertEqual(pipe.user, self.admin)

    def test_retrieve_pipeline(self):
        pipe = Pipeline.objects.create(
            name='Retrieve Me', user=self.admin, graph_data=VALID_GRAPH,
        )
        resp = self.client.get(f'{PIPELINE_URL}{pipe.id}/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        unwrapped = _unwrap(resp)
        self.assertEqual(unwrapped['name'], 'Retrieve Me')
        self.assertIn('graph_data', unwrapped)

    def test_list_uses_list_serializer(self):
        """List serializer omits graph_data."""
        Pipeline.objects.create(name='List Item', user=self.admin, graph_data=VALID_GRAPH)
        resp = self.client.get(PIPELINE_URL)
        results = _get_results(resp)
        self.assertEqual(len(results), 1)
        self.assertNotIn('graph_data', results[0])
        self.assertIn('name', results[0])

    def test_update_pipeline_increments_version(self):
        pipe = Pipeline.objects.create(
            name='Update Me', user=self.admin, graph_data=VALID_GRAPH, version=1,
        )
        resp = self.client.put(f'{PIPELINE_URL}{pipe.id}/', {
            'name': 'Updated',
            'description': 'updated desc',
            'graph_data': VALID_GRAPH_2,
            'is_template': False,
            'estimated_duration_ms': 0,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        self.assertEqual(_unwrap(resp)['version'], 2)
        pipe.refresh_from_db()
        self.assertEqual(pipe.version, 2)
        self.assertEqual(pipe.name, 'Updated')

    def test_update_creates_snapshot(self):
        pipe = Pipeline.objects.create(
            name='Snap Test', user=self.admin, graph_data=VALID_GRAPH, version=1,
        )
        self.client.put(f'{PIPELINE_URL}{pipe.id}/', {
            'name': 'Snap Test',
            'description': '',
            'graph_data': VALID_GRAPH_2,
            'is_template': False,
            'estimated_duration_ms': 0,
        }, format='json')
        self.assertEqual(pipe.snapshots.count(), 1)
        snap = pipe.snapshots.first()
        self.assertEqual(snap.version, 1)
        self.assertIn('节点数', snap.change_summary)

    def test_partial_update_pipeline(self):
        pipe = Pipeline.objects.create(
            name='Patch Me', user=self.admin, graph_data=VALID_GRAPH,
        )
        resp = self.client.patch(f'{PIPELINE_URL}{pipe.id}/', {
            'name': 'Patched Name',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        pipe.refresh_from_db()
        self.assertEqual(pipe.name, 'Patched Name')

    def test_destroy_pipeline(self):
        pipe = Pipeline.objects.create(
            name='Delete Me', user=self.admin, graph_data=VALID_GRAPH,
        )
        resp = self.client.delete(f'{PIPELINE_URL}{pipe.id}/')
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Pipeline.objects.filter(id=pipe.id).exists())

    def test_search_filter(self):
        Pipeline.objects.create(name='Alpha', user=self.admin, graph_data=VALID_GRAPH)
        Pipeline.objects.create(name='Beta', user=self.admin, graph_data=VALID_GRAPH)
        resp = self.client.get(f'{PIPELINE_URL}?search=Alpha')
        results = _get_results(resp)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['name'], 'Alpha')

    def test_is_template_filter(self):
        Pipeline.objects.create(name='T1', user=self.admin, graph_data=VALID_GRAPH, is_template=True)
        Pipeline.objects.create(name='T2', user=self.admin, graph_data=VALID_GRAPH, is_template=False)
        resp = self.client.get(f'{PIPELINE_URL}?is_template=true')
        results = _get_results(resp)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['name'], 'T1')

    def test_invalid_graph_data_rejected(self):
        """graph_data missing required schema fields -> 400."""
        resp = self.client.post(PIPELINE_URL, {
            'name': 'Bad Graph',
            'graph_data': {'nodes': [{'id': 'n1'}]},  # missing type, position, data
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class PipelineSnapshotActionTests(TestCase):
    """Pipeline snapshots/, snapshots/{version}/, restore/{version}/ actions."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='snap_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        _login(self.client, 'snap_admin', 'AdminPass123!')
        self.pipe = Pipeline.objects.create(
            name='Snap Pipe', user=self.admin, graph_data=VALID_GRAPH, version=1,
        )
        PipelineSnapshot.objects.create(
            pipeline=self.pipe, version=1, graph_data=VALID_GRAPH, change_summary='v1',
        )

    def test_list_snapshots(self):
        resp = self.client.get(f'{PIPELINE_URL}{self.pipe.id}/snapshots/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 7.3 (N192 B1): unified_response 信封后, list 在 resp.data['data'].
        snapshots = _unwrap(resp)
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]['version'], 1)

    def test_get_snapshot_detail(self):
        resp = self.client.get(f'{PIPELINE_URL}{self.pipe.id}/snapshots/1/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        unwrapped = _unwrap(resp)
        self.assertEqual(unwrapped['version'], 1)
        self.assertEqual(unwrapped['change_summary'], 'v1')

    def test_get_snapshot_not_found(self):
        resp = self.client.get(f'{PIPELINE_URL}{self.pipe.id}/snapshots/999/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_restore_pipeline(self):
        """Restore creates a new snapshot and increments version."""
        original_version = self.pipe.version
        resp = self.client.post(f'{PIPELINE_URL}{self.pipe.id}/restore/1/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.pipe.refresh_from_db()
        self.assertEqual(self.pipe.version, original_version + 1)
        # A new snapshot was created for the pre-restore state
        self.assertEqual(self.pipe.snapshots.count(), 2)

    def test_restore_not_found(self):
        resp = self.client.post(f'{PIPELINE_URL}{self.pipe.id}/restore/999/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)


class PipelineValidateEstimateTests(TestCase):
    """PipelineValidateView and PipelineEstimateTimeView (APIView POST).

    ✅ FIXED (TD-074, commit 0c435e39): explicit path() entries for
    'pipelines/validate/' and 'pipelines/estimate-time/' are declared
    BEFORE include(router.urls) in urls.py, so they match first and
    bypass DefaultRouter's pipelines/<pk>/ detail route. 4 tests pass.
    """

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='val_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        _login(self.client, 'val_admin', 'AdminPass123!')

    def test_validate_endpoint(self):
        resp = self.client.post(f'{PIPELINE_URL}validate/', {
            'graph_data': VALID_GRAPH,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        unwrapped = _unwrap(resp)
        self.assertIn('results', unwrapped)
        self.assertIsInstance(unwrapped['results'], list)
        self.assertGreater(len(unwrapped['results']), 0)

    def test_validate_empty_graph(self):
        resp = self.client.post(f'{PIPELINE_URL}validate/', {
            'graph_data': {'nodes': [], 'edges': []},
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        ee = [r for r in _unwrap(resp)['results'] if r['check'] == 'entry_exit']
        self.assertEqual(ee[0]['status'], 'fail')

    def test_estimate_time_endpoint(self):
        resp = self.client.post(f'{PIPELINE_URL}estimate-time/', {
            'graph_data': VALID_GRAPH,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        unwrapped = _unwrap(resp)
        self.assertIn('total_ms', unwrapped)
        self.assertIn('breakdown', unwrapped)

    def test_estimate_time_empty_graph(self):
        resp = self.client.post(f'{PIPELINE_URL}estimate-time/', {
            'graph_data': {},
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        self.assertEqual(_unwrap(resp)['total_ms'], 0)


class PipelinePermissionTests(TestCase):
    """Role-based permissions: viewer read-only, operator can write, admin full."""

    def setUp(self):
        self.client = APIClient()
        self.viewer = User.objects.create_user(
            username='pipe_viewer', password='ViewerPass123!', role=User.Role.VIEWER,
        )
        self.operator = User.objects.create_user(
            username='pipe_op2', password='OpPass123!', role=User.Role.OPERATOR,
        )
        self.admin = User.objects.create_user(
            username='pipe_admin2', password='AdminPass123!', role=User.Role.ADMIN,
        )

    def test_viewer_can_list_pipelines(self):
        _login(self.client, 'pipe_viewer', 'ViewerPass123!')
        resp = self.client.get(PIPELINE_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_viewer_can_retrieve_pipeline(self):
        # Viewer can only retrieve their own pipelines (queryset filters by user).
        pipe = Pipeline.objects.create(
            name='Viewer Own', user=self.viewer, graph_data=VALID_GRAPH,
        )
        _login(self.client, 'pipe_viewer', 'ViewerPass123!')
        resp = self.client.get(f'{PIPELINE_URL}{pipe.id}/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_viewer_cannot_create_pipeline(self):
        _login(self.client, 'pipe_viewer', 'ViewerPass123!')
        resp = self.client.post(PIPELINE_URL, {
            'name': 'Denied', 'graph_data': VALID_GRAPH,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_viewer_cannot_update_pipeline(self):
        pipe = Pipeline.objects.create(
            name='Viewer Update', user=self.admin, graph_data=VALID_GRAPH,
        )
        _login(self.client, 'pipe_viewer', 'ViewerPass123!')
        resp = self.client.patch(f'{PIPELINE_URL}{pipe.id}/', {'name': 'Hacked'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_viewer_cannot_destroy_pipeline(self):
        pipe = Pipeline.objects.create(
            name='Viewer Delete', user=self.admin, graph_data=VALID_GRAPH,
        )
        _login(self.client, 'pipe_viewer', 'ViewerPass123!')
        resp = self.client.delete(f'{PIPELINE_URL}{pipe.id}/')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_viewer_cannot_restore_pipeline(self):
        pipe = Pipeline.objects.create(
            name='Viewer Restore', user=self.admin, graph_data=VALID_GRAPH,
        )
        PipelineSnapshot.objects.create(
            pipeline=pipe, version=1, graph_data=VALID_GRAPH,
        )
        _login(self.client, 'pipe_viewer', 'ViewerPass123!')
        resp = self.client.post(f'{PIPELINE_URL}{pipe.id}/restore/1/')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_operator_can_create_pipeline(self):
        _login(self.client, 'pipe_op2', 'OpPass123!')
        resp = self.client.post(PIPELINE_URL, {
            'name': 'Op Created', 'graph_data': VALID_GRAPH,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_operator_can_update_pipeline(self):
        pipe = Pipeline.objects.create(
            name='Op Update', user=self.operator, graph_data=VALID_GRAPH,
        )
        _login(self.client, 'pipe_op2', 'OpPass123!')
        resp = self.client.patch(f'{PIPELINE_URL}{pipe.id}/', {'name': 'Op Updated'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_operator_can_destroy_own_pipeline(self):
        pipe = Pipeline.objects.create(
            name='Op Delete', user=self.operator, graph_data=VALID_GRAPH,
        )
        _login(self.client, 'pipe_op2', 'OpPass123!')
        resp = self.client.delete(f'{PIPELINE_URL}{pipe.id}/')
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)

    def test_admin_sees_all_pipelines(self):
        Pipeline.objects.create(name='Admin Sees', user=self.operator, graph_data=VALID_GRAPH)
        _login(self.client, 'pipe_admin2', 'AdminPass123!')
        resp = self.client.get(PIPELINE_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(_get_results(resp)), 1)

    def test_operator_only_sees_own_pipelines(self):
        Pipeline.objects.create(name='Op Pipe', user=self.operator, graph_data=VALID_GRAPH)
        Pipeline.objects.create(name='Admin Pipe', user=self.admin, graph_data=VALID_GRAPH)
        _login(self.client, 'pipe_op2', 'OpPass123!')
        resp = self.client.get(PIPELINE_URL)
        results = _get_results(resp)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['name'], 'Op Pipe')

    def test_unauthenticated_denied(self):
        resp = self.client.get(PIPELINE_URL)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)


class PipelineExecuteTests(TestCase):
    """Pipeline execute action: requires online agent, creates TaskExecution."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='exec_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        _login(self.client, 'exec_admin', 'AdminPass123!')
        self.pipe = Pipeline.objects.create(
            name='Exec Pipe', user=self.admin, graph_data=VALID_GRAPH,
        )
        self.agent = Worker.objects.create(
            agent_id='exec-agent-001', hostname='exec-host', status=Worker.Status.IDLE,
        )

    @mock.patch('tasks.tasks.dispatch_task')
    def test_execute_success(self, mock_dispatch):
        resp = self.client.post(f'{PIPELINE_URL}{self.pipe.id}/execute/', {
            'agent_id': 'exec-agent-001',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # spec-2026-08-02-backend-execution-unification: 响应改为 dispatch_task 格式
        # UnifiedResponseMiddleware 包装为 {code, message, data}，业务数据在 data 内层
        inner = resp.data['data']
        self.assertEqual(inner['status'], 'dispatched')
        self.assertIn('execution_id', inner)
        self.assertIn('pipeline_id', inner)
        self.assertIn('agent_id', inner)
        mock_dispatch.delay.assert_called_once()
        # TaskExecution was created
        execution = TaskExecution.objects.get(pk=inner['execution_id'])
        self.assertEqual(execution.pipeline, self.pipe)
        self.assertEqual(execution.status, TaskExecution.Status.PENDING)

    def test_execute_no_online_agent(self):
        Worker.objects.filter(agent_id='exec-agent-001').update(status=Worker.Status.OFFLINE)
        resp = self.client.post(f'{PIPELINE_URL}{self.pipe.id}/execute/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @mock.patch('tasks.tasks.dispatch_task.delay', side_effect=Exception('dispatch failed'))
    def test_execute_dispatch_failure_returns_500(self, mock_delay):
        """dispatch_task.delay 失败时 view 返回 500，execution 仍为 PENDING。"""
        resp = self.client.post(f'{PIPELINE_URL}{self.pipe.id}/execute/', {
            'agent_id': 'exec-agent-001',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        # Execution was created before the dispatch call, so it's still PENDING
        execution = TaskExecution.objects.filter(pipeline=self.pipe).first()
        self.assertIsNotNone(execution)
        self.assertEqual(execution.status, TaskExecution.Status.PENDING)

    def test_viewer_cannot_execute(self):
        User.objects.create_user(
            username='exec_viewer', password='ViewerPass123!', role=User.Role.VIEWER,
        )
        _login(self.client, 'exec_viewer', 'ViewerPass123!')
        resp = self.client.post(f'{PIPELINE_URL}{self.pipe.id}/execute/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
