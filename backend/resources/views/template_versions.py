"""TemplateVersion 版本视图集：建版本落快照，restore 用快照覆盖包内文件。"""

from gaf_core.audit_constants import AuditAction, AuditResourceType
from gaf_core.mixins import AuditMixin, audit_action, build_diff_details
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.permissions import RoleBasedPermission
from resources.models import TemplateVersion
from resources.serializers import TemplateVersionSerializer


class TemplateVersionViewSet(AuditMixin, viewsets.ModelViewSet):
    """Viewset for TemplateVersion model with create and restore actions."""

    queryset = TemplateVersion.objects.all().select_related('created_by', 'template')
    serializer_class = TemplateVersionSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = 'execute'
    audit_resource_type = AuditResourceType.TEMPLATE_VERSION

    def create(self, request, *args, **kwargs):
        """Create a new version snapshot of a template.

        Auto-increments version_number for the template and saves current
        template state as snapshot_data.
        """
        template_id = request.data.get('template')
        if not template_id:
            return Response(
                {'detail': 'template ID is required'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            from resources.models import Template
            template = Template.objects.get(id=template_id)
        except Template.DoesNotExist:
            return Response(
                {'detail': f'Template not found: id={template_id}'},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Auto-increment version number
        last_version = TemplateVersion.objects.filter(
            template=template
        ).order_by('-version_number').first()
        new_version_number = (last_version.version_number + 1) if last_version else 1

        # Build snapshot data from current template state
        snapshot_data = {
            'name': template.name,
            'image_path': template.image_path,
            'template_type': template.template_type,
            'match_threshold': template.match_threshold,
            'is_active': template.is_active,
            'tags': list(template.tags.values_list('id', flat=True)),
        }

        version = TemplateVersion.objects.create(
            template=template,
            version_number=new_version_number,
            snapshot_data=snapshot_data,
            comment=request.data.get('comment', ''),
            created_by=request.user,
        )
        # Custom create() bypasses AuditMixin.perform_create — log manually
        # so the snapshot row is auditable (IMPORT = snapshot taken from
        # the live template).
        if self.audit_log_create:
            self._log_audit(AuditAction.IMPORT, version)

        serializer = self.get_serializer(version)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def _build_audit_details(self, action, instance, *, old_instance=None):
        """Build audit details for TemplateVersion writes."""
        snapshot_keys = ("version_number", "comment", "template_id", "created_by_id")
        if action == AuditAction.CREATE or action == AuditAction.IMPORT:
            return {"after": {k: getattr(instance, k) for k in snapshot_keys}}
        if action == AuditAction.UPDATE and old_instance is not None:
            return build_diff_details(
                before={k: getattr(old_instance, k) for k in snapshot_keys},
                after={k: getattr(instance, k) for k in snapshot_keys},
            )
        if action == AuditAction.DELETE:
            return {"before": {k: getattr(instance, k) for k in snapshot_keys}}
        return {}

    @action(detail=True, methods=['post'], url_path='restore')
    @audit_action(AuditAction.UPDATE, AuditResourceType.TEMPLATE_VERSION)
    def restore(self, request, pk=None):
        """Restore a template from this version snapshot.

        Applies the snapshot_data back to the template.
        """
        version = self.get_object()
        template = version.template
        snapshot = version.snapshot_data

        # Restore template fields from snapshot
        if 'name' in snapshot:
            template.name = snapshot['name']
        if 'image_path' in snapshot:
            template.image_path = snapshot['image_path']
        if 'template_type' in snapshot:
            template.template_type = snapshot['template_type']
        if 'match_threshold' in snapshot:
            template.match_threshold = snapshot['match_threshold']
        if 'is_active' in snapshot:
            template.is_active = snapshot['is_active']

        template.save()

        # Restore tags if present in snapshot
        if 'tags' in snapshot:
            template.tags.set(snapshot['tags'])

        return Response({
            'detail': f'Template restored to version {version.version_number}',
            'version': TemplateVersionSerializer(version).data,
        }, status=status.HTTP_200_OK)
