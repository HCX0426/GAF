"""TemplateAnnotation 标注视图集：按包过滤与批量删除。"""

from gaf_core.audit_constants import AuditAction, AuditResourceType
from gaf_core.mixins import AuditMixin, audit_action, build_diff_details
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.permissions import RoleBasedPermission
from resources.models import TemplateAnnotation
from resources.serializers import TemplateAnnotationSerializer


class TemplateAnnotationViewSet(AuditMixin, viewsets.ModelViewSet):
    """Viewset for TemplateAnnotation model (R37-P1).

    Exposes CRUD at /api/v2/resources/annotations/. Supports `?template=<id>`
    filter for listing annotations of a single template (used by
    TemplateAnnotationPage Tab 2). Also exposes a batch-delete action at
    /api/v2/resources/annotations/batch-delete/ for clearing all annotations
    of a template before re-import.
    """

    queryset = TemplateAnnotation.objects.all()
    serializer_class = TemplateAnnotationSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = 'view'
    filterset_fields = ['template', 'annotation_type']
    search_fields = ['label']
    audit_resource_type = AuditResourceType.TEMPLATE_ANNOTATION

    def get_permissions(self):
        """Write operations require manage permission."""
        if self.action in (
            'create', 'update', 'partial_update', 'destroy', 'batch_delete',
        ):
            self.required_permission = 'manage'
        else:
            self.required_permission = 'view'
        return super().get_permissions()

    def get_queryset(self):
        """Allow filtering by ?template=<id> in addition to filterset_fields."""
        qs = super().get_queryset().select_related('template')
        template_id = self.request.query_params.get('template')
        if template_id:
            qs = qs.filter(template_id=template_id)
        return qs

    def _build_audit_details(self, action, instance, *, old_instance=None):
        """Build audit details for TemplateAnnotation writes."""
        snapshot_keys = ("template_id", "annotation_type", "label")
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

    @action(detail=False, methods=['post'], url_path='batch-delete')
    @audit_action(AuditAction.DELETE, AuditResourceType.TEMPLATE_ANNOTATION, resource_id_kw="")
    def batch_delete(self, request):
        """Delete all annotations matching the given template_id.

        POST /api/v2/resources/annotations/batch-delete/
        Body: {"template_id": <int>}
        Returns: {"deleted": <int>}
        """
        template_id = request.data.get('template_id')
        if not template_id:
            return Response(
                {'detail': 'template_id is required'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        deleted_count, _ = TemplateAnnotation.objects.filter(
            template_id=template_id
        ).delete()
        return Response({'deleted': deleted_count}, status=status.HTTP_200_OK)
