"""TemplateEffectiveness 视图集：模板有效性读写。"""

from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from accounts.permissions import RoleBasedPermission
from resources.models import TemplateEffectiveness
from resources.serializers import TemplateEffectivenessSerializer


class TemplateEffectivenessViewSet(viewsets.ReadOnlyModelViewSet):
    """模板有效性视图集，提供模板匹配成功率统计。

    R37-P3 Stage 7 Task 20a: migrated from tasks app. ReadOnly — effectiveness
    records are populated by the execution engine, not by direct API writes.
    """

    queryset = TemplateEffectiveness.objects.all().select_related('template')
    serializer_class = TemplateEffectivenessSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = 'view'
    filterset_fields = ['is_suspected_invalid', 'consecutive_failures']
    search_fields = ['template_name']
