"""Tag 的增删改查视图集。"""

from gaf_core.audit_constants import AuditAction, AuditResourceType
from gaf_core.mixins import AuditMixin, build_diff_details
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from accounts.permissions import RoleBasedPermission
from resources.models import Tag
from resources.serializers import TagSerializer


class TagViewSet(AuditMixin, viewsets.ModelViewSet):
    """Viewset for Tag model with search support."""

    queryset = Tag.objects.all().prefetch_related('templates')
    serializer_class = TagSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = 'manage'
    search_fields = ['name']
    audit_resource_type = AuditResourceType.TAG

    def _build_audit_details(self, action, instance, *, old_instance=None):
        """Build audit details for Tag writes."""
        snapshot_keys = ("name",)
        if action == AuditAction.CREATE:
            return {"after": {k: getattr(instance, k) for k in snapshot_keys}}
        if action == AuditAction.UPDATE and old_instance is not None:
            return build_diff_details(
                before={k: getattr(old_instance, k) for k in snapshot_keys},
                after={k: getattr(instance, k) for k in snapshot_keys},
            )
        if action == AuditAction.DELETE:
            return {"before": {k: getattr(instance, k) for k in snapshot_keys}}
        return {}
