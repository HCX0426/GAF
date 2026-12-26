"""TaskChain CRUD / ChainNode 操作 / Recording CRUD 与转 pipeline。

从 ``test_views.py`` 按被测场景拆出（TD-437）: 只搬代码, 断言未改。
URL prefix: /api/v2/pipeline/
"""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from gaf_core.utils.tokens import hash_token
from rest_framework import status
from rest_framework.test import APIClient
from workers.models import Worker

from accounts.models import User
from pipeline.models import (
    Pipeline,
    Recording,
    TaskChain,
    TaskChainNode,
)
from pipeline.tests.pipeline_views_test_helpers import (
    CHAIN_NODES_URL,
    RECORDING_URL,
    TASK_CHAIN_URL,
    VALID_GRAPH,
    _get_results,
    _login,
    _unwrap,
)
from tasks.models import Task


class TaskChainCRUDTests(TestCase):
    """TaskChain ViewSet CRUD.

    TD-078: TaskChainViewSet now overrides get_permissions so viewer can read
    (list/retrieve) while operator+ is required for writes. This is consistent
    with PipelineViewSet and RecordingViewSet.
    """

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='chain_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        self.operator = User.objects.create_user(
            username='chain_op', password='OpPass123!', role=User.Role.OPERATOR,
        )
        _login(self.client, 'chain_admin', 'AdminPass123!')

    def test_create_task_chain(self):
        resp = self.client.post(TASK_CHAIN_URL, {
            'name': 'API Chain',
            'description': 'via API',
            'dag_data': {},
            'is_enabled': True,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        unwrapped = _unwrap(resp)
        self.assertEqual(unwrapped['name'], 'API Chain')
        self.assertEqual(unwrapped['created_by'], self.admin.id)

    def test_list_task_chains(self):
        TaskChain.objects.create(name='Chain 1', created_by=self.admin)
        TaskChain.objects.create(name='Chain 2', created_by=self.admin)
        resp = self.client.get(TASK_CHAIN_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(_get_results(resp)), 2)

    def test_retrieve_task_chain(self):
        chain = TaskChain.objects.create(name='Retrieve Chain', created_by=self.admin)
        resp = self.client.get(f'{TASK_CHAIN_URL}{chain.id}/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        self.assertEqual(_unwrap(resp)['name'], 'Retrieve Chain')

    def test_update_task_chain(self):
        chain = TaskChain.objects.create(name='Update Chain', created_by=self.admin)
        resp = self.client.patch(f'{TASK_CHAIN_URL}{chain.id}/', {
            'name': 'Updated Chain',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        chain.refresh_from_db()
        self.assertEqual(chain.name, 'Updated Chain')

    def test_destroy_task_chain(self):
        chain = TaskChain.objects.create(name='Delete Chain', created_by=self.admin)
        resp = self.client.delete(f'{TASK_CHAIN_URL}{chain.id}/')
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(TaskChain.objects.filter(id=chain.id).exists())

    def test_admin_sees_all_chains(self):
        TaskChain.objects.create(name='Op Chain', created_by=self.operator)
        resp = self.client.get(TASK_CHAIN_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(_get_results(resp)), 1)

    def test_operator_only_sees_own_chains(self):
        TaskChain.objects.create(name='Op Chain', created_by=self.operator)
        TaskChain.objects.create(name='Admin Chain', created_by=self.admin)
        _login(self.client, 'chain_op', 'OpPass123!')
        resp = self.client.get(TASK_CHAIN_URL)
        results = _get_results(resp)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['name'], 'Op Chain')

    def test_viewer_can_list_task_chains(self):
        # TD-078: viewer can now read (list/retrieve) task chains, consistent
        # with PipelineViewSet and RecordingViewSet (was 403 when all actions
        # required 'execute').
        User.objects.create_user(
            username='chain_viewer', password='ViewerPass123!', role=User.Role.VIEWER,
        )
        _login(self.client, 'chain_viewer', 'ViewerPass123!')
        resp = self.client.get(TASK_CHAIN_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_viewer_cannot_create_task_chain(self):
        # TD-078: viewer still cannot write (create/update/destroy requires 'execute').
        User.objects.create_user(
            username='chain_viewer2', password='ViewerPass123!', role=User.Role.VIEWER,
        )
        _login(self.client, 'chain_viewer2', 'ViewerPass123!')
        resp = self.client.post(TASK_CHAIN_URL, {
            'name': 'Viewer Chain',
            'dag_data': {},
            'is_enabled': True,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_node_count_in_response(self):
        chain = TaskChain.objects.create(name='Count Chain', created_by=self.admin)
        task = Task.objects.create(name='Count Task')
        TaskChainNode.objects.create(chain=chain, task=task, order=1)
        TaskChainNode.objects.create(chain=chain, task=task, order=2)
        resp = self.client.get(f'{TASK_CHAIN_URL}{chain.id}/')
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        self.assertEqual(_unwrap(resp)['node_count'], 2)


class RecordingCRUDTests(TestCase):
    """Recording ViewSet CRUD + permissions."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='rec_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        self.operator = User.objects.create_user(
            username='rec_op', password='OpPass123!', role=User.Role.OPERATOR,
        )
        self.viewer = User.objects.create_user(
            username='rec_viewer', password='ViewerPass123!', role=User.Role.VIEWER,
        )
        _login(self.client, 'rec_admin', 'AdminPass123!')

    def test_create_recording(self):
        resp = self.client.post(RECORDING_URL, {
            'name': 'API Recording',
            'recording_data': {'events': []},
            'duration': 10.5,
            'screenshot_count': 5,
            'resolution': '1920x1080',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        self.assertEqual(_unwrap(resp)['name'], 'API Recording')

    def test_list_recordings(self):
        Recording.objects.create(name='Rec 1', user=self.admin)
        Recording.objects.create(name='Rec 2', user=self.admin)
        resp = self.client.get(RECORDING_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(_get_results(resp)), 2)

    def test_retrieve_recording(self):
        rec = Recording.objects.create(name='Retrieve Rec', user=self.admin)
        resp = self.client.get(f'{RECORDING_URL}{rec.id}/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        self.assertEqual(_unwrap(resp)['name'], 'Retrieve Rec')

    def test_update_recording(self):
        rec = Recording.objects.create(name='Update Rec', user=self.admin)
        resp = self.client.patch(f'{RECORDING_URL}{rec.id}/', {
            'name': 'Updated Rec',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        rec.refresh_from_db()
        self.assertEqual(rec.name, 'Updated Rec')

    def test_destroy_recording(self):
        rec = Recording.objects.create(name='Delete Rec', user=self.admin)
        resp = self.client.delete(f'{RECORDING_URL}{rec.id}/')
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Recording.objects.filter(id=rec.id).exists())

    def test_user_only_sees_own_recordings(self):
        """Recording queryset filters by current user (not admin-override)."""
        Recording.objects.create(name='Admin Rec', user=self.admin)
        Recording.objects.create(name='Op Rec', user=self.operator)
        _login(self.client, 'rec_op', 'OpPass123!')
        resp = self.client.get(RECORDING_URL)
        results = _get_results(resp)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['name'], 'Op Rec')

    def test_viewer_can_list_recordings(self):
        Recording.objects.create(name='Viewer Rec', user=self.viewer)
        _login(self.client, 'rec_viewer', 'ViewerPass123!')
        resp = self.client.get(RECORDING_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_viewer_cannot_create_recording(self):
        _login(self.client, 'rec_viewer', 'ViewerPass123!')
        resp = self.client.post(RECORDING_URL, {'name': 'Denied'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_list_uses_list_serializer(self):
        """List serializer includes event_count, omits recording_data."""
        Recording.objects.create(
            name='List Rec', user=self.admin,
            recording_data={'events': [{'event_type': 'click'}, {'event_type': 'key'}]},
        )
        resp = self.client.get(RECORDING_URL)
        results = _get_results(resp)
        self.assertEqual(len(results), 1)
        self.assertNotIn('recording_data', results[0])
        self.assertEqual(results[0]['event_count'], 2)


class RecordingScreenshotTests(TestCase):
    """Recording screenshot upload/serve (s45: real screenshot closure)."""

    def setUp(self):
        import tempfile

        from django.conf import settings
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='shot_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        self.other = User.objects.create_user(
            username='shot_other', password='OtherPass123!', role=User.Role.VIEWER,
        )
        self._media_root = settings.MEDIA_ROOT
        self._tmp_media = tempfile.mkdtemp()
        settings.MEDIA_ROOT = self._tmp_media
        self.recording = Recording.objects.create(
            name='Shot Rec', user=self.admin,
            recording_data={'events': [
                {'event_type': 'click', 'timestamp': 0.0, 'screenshot_path': 'local.png'},
                {'event_type': 'screenshot', 'timestamp': 1.0, 'screenshot_path': 'local.png'},
            ]},
        )
        self.agent = Worker.objects.create(
            agent_id='shot-agent-001', hostname='shot-agent',
            worker_token_hash=hash_token('shot-agent-token-1234'),
        )
        self.png = b'\x89PNG\r\n\x1a\n' + b'x' * 64

    def tearDown(self):
        import shutil

        from django.conf import settings
        settings.MEDIA_ROOT = self._media_root
        shutil.rmtree(self._tmp_media, ignore_errors=True)

    def _upload(self, event_index=1):
        return self.client.post(
            f'{RECORDING_URL}{self.recording.pk}/screenshots/',
            {'event_index': str(event_index), 'file': SimpleUploadedFile('shot.png', self.png)},
            format='multipart',
        )

    def test_upload_by_owner(self):
        _login(self.client, 'shot_admin', 'AdminPass123!')
        resp = self._upload()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        body = _unwrap(resp)
        self.assertIn(f'/media/screenshots/recordings/{self.recording.pk}/1.png', body['url'])
        self.recording.refresh_from_db()
        self.assertEqual(
            self.recording.recording_data['events'][1]['screenshot_url'],
            f'/media/screenshots/recordings/{self.recording.pk}/1.png',
        )

    def test_upload_by_agent_token(self):
        resp = self.client.post(
            f'{RECORDING_URL}{self.recording.pk}/screenshots/',
            {'event_index': '1', 'file': SimpleUploadedFile('shot.png', self.png)},
            format='multipart',
            HTTP_AUTHORIZATION='Token shot-agent-token-1234',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_upload_unauthorized(self):
        resp = self._upload()
        # DRF: no successful authenticator -> 401 (WWW-Authenticate challenge)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_upload_non_owner_forbidden(self):
        _login(self.client, 'shot_other', 'OtherPass123!')
        resp = self._upload()
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_upload_bad_event_index(self):
        _login(self.client, 'shot_admin', 'AdminPass123!')
        resp = self._upload(event_index=99)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_upload_missing_file(self):
        _login(self.client, 'shot_admin', 'AdminPass123!')
        resp = self.client.post(
            f'{RECORDING_URL}{self.recording.pk}/screenshots/',
            {'event_index': '1'}, format='multipart',
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_download_by_owner(self):
        _login(self.client, 'shot_admin', 'AdminPass123!')
        self._upload()
        resp = self.client.get(f'{RECORDING_URL}{self.recording.pk}/screenshots/1.png/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp['Content-Type'], 'image/png')
        body = b''.join(resp.streaming_content)
        self.assertTrue(body.startswith(b'\x89PNG'))

    def test_download_non_owner_not_found(self):
        _login(self.client, 'shot_other', 'OtherPass123!')
        _login(self.client, 'shot_admin', 'AdminPass123!')
        self._upload()
        _login(self.client, 'shot_other', 'OtherPass123!')
        resp = self.client.get(f'{RECORDING_URL}{self.recording.pk}/screenshots/1.png')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_download_missing_file(self):
        _login(self.client, 'shot_admin', 'AdminPass123!')
        resp = self.client.get(f'{RECORDING_URL}{self.recording.pk}/screenshots/9.png')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)


class RecordingConvertTests(TestCase):
    """Recording convert-to-pipeline action."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='conv_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        _login(self.client, 'conv_admin', 'AdminPass123!')

    def test_convert_with_existing_pipeline_json(self):
        """If pipeline_json already has nodes, use it directly."""
        rec = Recording.objects.create(
            name='Has Pipeline', user=self.admin,
            pipeline_json=VALID_GRAPH,
        )
        resp = self.client.post(f'{RECORDING_URL}{rec.id}/convert-to-pipeline/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        unwrapped = _unwrap(resp)
        self.assertIn('graph_data', unwrapped)
        pipe = Pipeline.objects.get(pk=unwrapped['id'])
        self.assertEqual(pipe.user, self.admin)

    def test_convert_from_recording_data(self):
        """Convert from recording_data events on the fly."""
        rec = Recording.objects.create(
            name='From Events', user=self.admin,
            recording_data={'events': [
                {'event_type': 'click', 'x': 10, 'y': 20, 'timestamp': 0},
            ]},
        )
        resp = self.client.post(f'{RECORDING_URL}{rec.id}/convert-to-pipeline/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        rec.refresh_from_db()
        # pipeline_json was cached
        self.assertTrue(rec.pipeline_json.get('nodes'))

    def test_convert_empty_recording_fails(self):
        """No pipeline_json and no events -> 400."""
        rec = Recording.objects.create(name='Empty', user=self.admin)
        resp = self.client.post(f'{RECORDING_URL}{rec.id}/convert-to-pipeline/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_convert_with_empty_events_fails(self):
        rec = Recording.objects.create(
            name='Empty Events', user=self.admin,
            recording_data={'events': []},
        )
        resp = self.client.post(f'{RECORDING_URL}{rec.id}/convert-to-pipeline/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_viewer_can_convert(self):
        """convert_to_pipeline requires 'view' permission (not in write list)."""
        viewer = User.objects.create_user(
            username='conv_viewer', password='ViewerPass123!', role=User.Role.VIEWER,
        )
        rec = Recording.objects.create(
            name='Viewer Conv', user=viewer,
            pipeline_json=VALID_GRAPH,
        )
        _login(self.client, 'conv_viewer', 'ViewerPass123!')
        resp = self.client.post(f'{RECORDING_URL}{rec.id}/convert-to-pipeline/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)


class ChainNodeTests(TestCase):
    """TaskChainNodeView: GET list, POST create, DELETE, check-circular."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='node_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        _login(self.client, 'node_admin', 'AdminPass123!')
        self.chain = TaskChain.objects.create(name='Node Chain', created_by=self.admin)
        self.task = Task.objects.create(name='Node Task')

    def test_get_chain_nodes(self):
        TaskChainNode.objects.create(chain=self.chain, task=self.task, order=1)
        TaskChainNode.objects.create(chain=self.chain, task=self.task, order=2)
        resp = self.client.get(CHAIN_NODES_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 7.3 (N192 B1): unified_response 信封后, list 在 resp.data['data'].
        nodes = _unwrap(resp)
        self.assertEqual(len(nodes), 2)

    def test_get_chain_nodes_filter_by_chain(self):
        chain2 = TaskChain.objects.create(name='Other Chain', created_by=self.admin)
        TaskChainNode.objects.create(chain=self.chain, task=self.task, order=1)
        TaskChainNode.objects.create(chain=chain2, task=self.task, order=1)
        resp = self.client.get(f'{CHAIN_NODES_URL}?chain_id={self.chain.id}')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 7.3 (N192 B1): unified_response 信封后, list 在 resp.data['data'].
        nodes = _unwrap(resp)
        self.assertEqual(len(nodes), 1)

    def test_get_chain_nodes_filter_by_task(self):
        task2 = Task.objects.create(name='Other Task')
        TaskChainNode.objects.create(chain=self.chain, task=self.task, order=1)
        TaskChainNode.objects.create(chain=self.chain, task=task2, order=2)
        resp = self.client.get(f'{CHAIN_NODES_URL}?task_id={self.task.id}')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 7.3 (N192 B1): unified_response 信封后, list 在 resp.data['data'].
        nodes = _unwrap(resp)
        self.assertEqual(len(nodes), 1)

    def test_create_chain_node(self):
        resp = self.client.post(CHAIN_NODES_URL, {
            'chain': self.chain.id,
            'task': self.task.id,
            'order': 1,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        self.assertEqual(_unwrap(resp)['order'], 1)

    def test_create_chain_node_invalid(self):
        """Missing required 'order' field -> 400."""
        resp = self.client.post(CHAIN_NODES_URL, {
            'chain': self.chain.id,
            'task': self.task.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_chain_node(self):
        node = TaskChainNode.objects.create(chain=self.chain, task=self.task, order=1)
        resp = self.client.delete(f'{CHAIN_NODES_URL}{node.id}/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(TaskChainNode.objects.filter(id=node.id).exists())

    def test_delete_nonexistent_node(self):
        resp = self.client.delete(f'{CHAIN_NODES_URL}99999/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_check_circular_no_cycle(self):
        """Linear A -> B -> C: no cycle."""
        node_a = TaskChainNode.objects.create(chain=self.chain, task=self.task, order=1)
        node_b = TaskChainNode.objects.create(
            chain=self.chain, task=self.task, parent=node_a, order=2,
        )
        TaskChainNode.objects.create(
            chain=self.chain, task=self.task, parent=node_b, order=3,
        )
        resp = self.client.post(f'{CHAIN_NODES_URL}check-circular/', {
            'chain_id': self.chain.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        self.assertFalse(_unwrap(resp)['has_cycle'])

    def test_check_circular_with_cycle(self):
        """A -> B -> A: cycle detected."""
        node_a = TaskChainNode.objects.create(chain=self.chain, task=self.task, order=1)
        node_b = TaskChainNode.objects.create(
            chain=self.chain, task=self.task, parent=node_a, order=2,
        )
        node_a.parent = node_b
        node_a.save()
        resp = self.client.post(f'{CHAIN_NODES_URL}check-circular/', {
            'chain_id': self.chain.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        self.assertTrue(_unwrap(resp)['has_cycle'])

    def test_check_circular_via_action_param(self):
        """check-circular can also be triggered via action=check_circular."""
        TaskChainNode.objects.create(chain=self.chain, task=self.task, order=1)
        resp = self.client.post(CHAIN_NODES_URL, {
            'action': 'check_circular',
            'chain_id': self.chain.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Task 4.49 followup (P0-12, 2026-07-28): 适配 unified_response 信封
        self.assertFalse(_unwrap(resp)['has_cycle'])

    def test_viewer_can_get_nodes(self):
        User.objects.create_user(
            username='node_viewer', password='ViewerPass123!', role=User.Role.VIEWER,
        )
        _login(self.client, 'node_viewer', 'ViewerPass123!')
        resp = self.client.get(CHAIN_NODES_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_viewer_cannot_create_node(self):
        User.objects.create_user(
            username='node_viewer2', password='ViewerPass123!', role=User.Role.VIEWER,
        )
        _login(self.client, 'node_viewer2', 'ViewerPass123!')
        resp = self.client.post(CHAIN_NODES_URL, {
            'chain': self.chain.id, 'task': self.task.id, 'order': 1,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
