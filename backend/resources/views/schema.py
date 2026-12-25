"""ResourcePackViewSet 的 drf-spectacular schema 与 ROI 路径参数声明（TD-268）。"""

from drf_spectacular.openapi import AutoSchema
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes

# TD-268: path params used by roi_task/roi_delete actions are not
# ResourcePack model fields — declare them per action so spectacular does
# not default to "string" with a warning.
_ROI_TASK_PARAMETERS = [
    OpenApiParameter(
        name='task_name',
        type=OpenApiTypes.STR,
        location=OpenApiParameter.PATH,
        description='Task name (or "public" for the public group)',
        required=True,
    ),
]

_ROI_DELETE_PARAMETERS = [
    OpenApiParameter(
        name='task_name',
        type=OpenApiTypes.STR,
        location=OpenApiParameter.PATH,
        description='Task name (or "public" for the public group)',
        required=True,
    ),
    OpenApiParameter(
        name='roi_name',
        type=OpenApiTypes.STR,
        location=OpenApiParameter.PATH,
        description='ROI name to delete',
        required=True,
    ),
]


class ResourcePackSchema(AutoSchema):
    """Custom schema for ResourcePackViewSet.

    Generates per-HTTP-method operation_ids for the rois / roi_task /
    roi_delete actions so spectacular does not emit operationId collision
    warnings (TD-268).

    Background: ``@extend_schema(operation_id=...)`` sets the same operation_id
    for ALL HTTP methods of an action, so a multi-method action (e.g.
    ``methods=['get', 'put']``) would collide with itself on the same URL.
    Overriding ``get_operation_id`` here lets us differentiate by method.
    """

    _ROI_OP_IDS = {
        ('rois', 'get'): 'resources_resource_packs_rois_retrieve',
        ('rois', 'put'): 'resources_resource_packs_rois_replace',
        ('roi_task', 'get'): 'resources_resource_packs_roi_task_retrieve',
        ('roi_task', 'put'): 'resources_resource_packs_roi_task_replace',
        ('roi_task', 'post'): 'resources_resource_packs_roi_task_add',
        ('roi_delete', 'delete'): 'resources_resource_packs_roi_delete',
    }

    def get_operation_id(self) -> str:
        action = getattr(self.view, 'action', '')
        method = (self.method or '').lower()
        op_id = self._ROI_OP_IDS.get((action, method))
        if op_id:
            return op_id
        return super().get_operation_id()
