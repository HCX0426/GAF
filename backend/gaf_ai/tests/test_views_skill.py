"""CustomSkill CRUD、权限与序列化。

从 ``test_views.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from gaf_ai.models import CustomSkill
from gaf_ai.tests.views_test_helpers import _make_skill


class CustomSkillCRUDTest(TestCase):
    """CRUD operations on /api/v2/ai/custom-skills/."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='skill_user',
            password='TestPass123!',
            role=User.Role.ADMIN,
        )
        self.other_user = User.objects.create_user(
            username='other_skill_user',
            password='TestPass123!',
            role=User.Role.ADMIN,
        )
        self.client.force_authenticate(user=self.user)

    # ── Create ─────────────────────────────────────────────────
    def test_create_skill(self):
        """POST creates a skill owned by the authenticated user."""
        resp = self.client.post('/api/v2/ai/custom-skills/', {
            'id': 'new-skill',
            'name': 'New Skill',
            'description': 'desc',
            'category': 'recognition',
            'yaml_content': 'version: "1"',
            'is_active': True,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(d['name'], 'New Skill')
        self.assertEqual(d['created_by'], self.user.id)
        # DB should reflect creation
        skill = CustomSkill.objects.get(id='new-skill')
        self.assertEqual(skill.created_by, self.user)
        self.assertEqual(skill.category, 'recognition')

    def test_create_skill_sets_created_by_automatically(self):
        """perform_create sets created_by from request.user, not request body."""
        resp = self.client.post('/api/v2/ai/custom-skills/', {
            'id': 'auto-owner',
            'name': 'Auto Owner',
            'yaml_content': 'version: "1"',
            'created_by': self.other_user.id,  # attempt to spoof
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        # created_by is read_only, so it's ignored and set from request.user
        self.assertEqual(resp.data['data']['created_by'], self.user.id)

    def test_create_skill_missing_required_fields(self):
        """POST without required fields → 400."""
        resp = self.client.post('/api/v2/ai/custom-skills/', {
            'description': 'missing name and id',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    # ── Read (list) ────────────────────────────────────────────
    def test_list_skills(self):
        """GET list returns only the authenticated user's skills."""
        _make_skill(self.user, id='my-skill-1')
        _make_skill(self.user, id='my-skill-2', name='Second Skill')
        _make_skill(self.other_user, id='other-skill', name='Other Skill')

        resp = self.client.get('/api/v2/ai/custom-skills/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        inner = resp.data['data']
        # Could be paginated or plain list
        results = inner.get('results', inner)
        self.assertEqual(len(results), 2)
        skill_ids = [r['id'] for r in results]
        self.assertIn('my-skill-1', skill_ids)
        self.assertIn('my-skill-2', skill_ids)
        self.assertNotIn('other-skill', skill_ids)

    def test_list_skills_empty_for_new_user(self):
        """GET list returns empty for user with no skills."""
        resp = self.client.get('/api/v2/ai/custom-skills/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        inner = resp.data['data']
        results = inner.get('results', inner)
        self.assertEqual(len(results), 0)

    def test_list_filter_by_category(self):
        """GET ?category=recognition filters by category."""
        _make_skill(self.user, id='s1', category='analysis')
        _make_skill(self.user, id='s2', category='recognition')
        _make_skill(self.user, id='s3', category='recognition')

        resp = self.client.get('/api/v2/ai/custom-skills/?category=recognition')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        inner = resp.data['data']
        results = inner.get('results', inner)
        self.assertEqual(len(results), 2)
        for r in results:
            self.assertEqual(r['category'], 'recognition')

    def test_list_filter_by_is_active(self):
        """GET ?is_active=true filters by active state."""
        _make_skill(self.user, id='active1', is_active=True)
        _make_skill(self.user, id='inactive1', is_active=False)

        resp = self.client.get('/api/v2/ai/custom-skills/?is_active=true')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        inner = resp.data['data']
        results = inner.get('results', inner)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['is_active'])

    # ── Read (retrieve) ────────────────────────────────────────
    def test_retrieve_skill(self):
        """GET /<id>/ returns skill detail."""
        _make_skill(self.user, id='detail-skill', name='Detail Skill')

        resp = self.client.get('/api/v2/ai/custom-skills/detail-skill/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(d['id'], 'detail-skill')
        self.assertEqual(d['name'], 'Detail Skill')
        self.assertIn('yaml_content', d)
        self.assertIn('created_by_name', d)

    def test_retrieve_other_users_skill_404(self):
        """GET /<id>/ for another user's skill → 404 (queryset filtered)."""
        _make_skill(self.other_user, id='private-skill')

        resp = self.client.get('/api/v2/ai/custom-skills/private-skill/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_retrieve_nonexistent_skill_404(self):
        """GET /<nonexistent-id>/ → 404."""
        resp = self.client.get('/api/v2/ai/custom-skills/does-not-exist/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    # ── Update ─────────────────────────────────────────────────
    def test_update_skill_full_put(self):
        """PUT replaces all fields."""
        _make_skill(self.user, id='put-skill', name='Original')

        resp = self.client.put('/api/v2/ai/custom-skills/put-skill/', {
            'id': 'put-skill',
            'name': 'Updated Name',
            'description': 'updated desc',
            'category': 'recognition',
            'yaml_content': 'version: "2"',
            'is_active': False,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(d['name'], 'Updated Name')
        self.assertFalse(d['is_active'])
        # Verify DB
        skill = CustomSkill.objects.get(id='put-skill')
        self.assertEqual(skill.name, 'Updated Name')
        self.assertFalse(skill.is_active)

    def test_update_skill_partial_patch(self):
        """PATCH updates only the fields provided."""
        _make_skill(self.user, id='patch-skill', name='Original', is_active=True)

        resp = self.client.patch('/api/v2/ai/custom-skills/patch-skill/', {
            'is_active': False,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertFalse(d['is_active'])
        # Other fields unchanged
        self.assertEqual(d['name'], 'Original')

    def test_update_default_partial_true(self):
        """PUT also uses partial=True (frontend sends only changed fields)."""
        _make_skill(self.user, id='put-partial', name='Original', is_active=True)

        # Even PUT with only one field should work (custom update() forces partial)
        resp = self.client.put('/api/v2/ai/custom-skills/put-partial/', {
            'name': 'Only Name Changed',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(d['name'], 'Only Name Changed')
        # is_active unchanged
        self.assertTrue(d['is_active'])

    def test_update_other_users_skill_404(self):
        """PUT/PATCH on another user's skill → 404."""
        _make_skill(self.other_user, id='others-skill')

        resp = self.client.put('/api/v2/ai/custom-skills/others-skill/', {
            'name': 'Hacked',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    # ── Delete ─────────────────────────────────────────────────
    def test_delete_skill(self):
        """DELETE removes the skill."""
        _make_skill(self.user, id='delete-skill')

        resp = self.client.delete('/api/v2/ai/custom-skills/delete-skill/')
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(CustomSkill.objects.filter(id='delete-skill').exists())

    def test_delete_other_users_skill_404(self):
        """DELETE on another user's skill → 404."""
        _make_skill(self.other_user, id='protected-skill')

        resp = self.client.delete('/api/v2/ai/custom-skills/protected-skill/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        # Skill still exists
        self.assertTrue(CustomSkill.objects.filter(id='protected-skill').exists())

    def test_delete_nonexistent_404(self):
        """DELETE on nonexistent id → 404."""
        resp = self.client.delete('/api/v2/ai/custom-skills/ghost/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)


class CustomSkillPermissionTest(TestCase):
    """Authentication and authorization checks."""

    def test_unauthenticated_list_denied(self):
        """Anonymous GET → 401."""
        client = APIClient()
        resp = client.get('/api/v2/ai/custom-skills/')
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_unauthenticated_create_denied(self):
        """Anonymous POST → 401."""
        client = APIClient()
        resp = client.post('/api/v2/ai/custom-skills/', {
            'id': 'anon', 'name': 'Anon', 'yaml_content': 'x',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_two_users_isolated(self):
        """User A cannot see/edit User B's skills."""
        client_a = APIClient()
        client_b = APIClient()
        user_a = User.objects.create_user(
            username='user_a', password='Pass123!', role=User.Role.ADMIN,
        )
        user_b = User.objects.create_user(
            username='user_b', password='Pass123!', role=User.Role.ADMIN,
        )
        client_a.force_authenticate(user=user_a)
        client_b.force_authenticate(user=user_b)

        # A creates a skill
        resp = client_a.post('/api/v2/ai/custom-skills/', {
            'id': 'a-skill', 'name': 'A Skill', 'yaml_content': 'x',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

        # B's list should be empty
        resp = client_b.get('/api/v2/ai/custom-skills/')
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        inner = resp.data['data']
        results = inner.get('results', inner)
        self.assertEqual(len(results), 0)

        # B cannot retrieve A's skill
        resp = client_b.get('/api/v2/ai/custom-skills/a-skill/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

        # B cannot delete A's skill
        resp = client_b.delete('/api/v2/ai/custom-skills/a-skill/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertTrue(CustomSkill.objects.filter(id='a-skill').exists())


class CustomSkillSerializerTest(TestCase):
    """Serializer-level behavior (validated via API)."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='serializer_user',
            password='TestPass123!',
            role=User.Role.ADMIN,
        )
        self.client.force_authenticate(user=self.user)

    def test_created_by_name_in_response(self):
        """Response includes created_by_name (username string)."""
        resp = self.client.post('/api/v2/ai/custom-skills/', {
            'id': 'named-skill',
            'name': 'Named Skill',
            'yaml_content': 'x',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        self.assertEqual(resp.data['data']['created_by_name'], 'serializer_user')

    def test_created_by_is_read_only(self):
        """created_by is read_only — cannot be set via POST body."""
        other = User.objects.create_user(
            username='other_user', password='Pass123!', role=User.Role.ADMIN,
        )
        resp = self.client.post('/api/v2/ai/custom-skills/', {
            'id': 'owner-test',
            'name': 'Owner Test',
            'yaml_content': 'x',
            'created_by': other.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        # Should be set to self.user, not other
        self.assertEqual(resp.data['data']['created_by'], self.user.id)

    def test_timestamps_are_read_only(self):
        """created_at and updated_at are read_only."""
        _make_skill(self.user, id='ts-skill')

        resp = self.client.patch('/api/v2/ai/custom-skills/ts-skill/', {
            'name': 'Updated',
            'created_at': '2020-01-01T00:00:00Z',
            'updated_at': '2020-01-01T00:00:00Z',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        # Timestamps should not be 2020-01-01
        self.assertNotIn('2020-01-01', resp.data['data']['created_at'])
