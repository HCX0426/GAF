"""resources 应用的 HTTP 入口（对外仍是 ``resources.views`` 这一个模块名）。

``ResourcePackViewSet`` 原来是一个 700 行的类，按动作族拆成五个 mixin；MRO 顺序即
组合顺序，方法体与拆分前逐字节一致，只是换了落点：

===================  ==========================  ===============================
文件                 提供                        管什么
===================  ==========================  ===============================
``_shared``          日志器、zip-slip 防护         —（纯函数，不碰请求）
``schema``           ``ResourcePackSchema``       drf-spectacular 的 operationId
``pack_import``      导入动作                     ZIP / 目录两条入口、写权限
``pack_state``       状态动作                     激活、停用、校验、扫描、新建
``pack_export``      只读动作                     导出 ZIP、模板列表、配置
``pack_rois``        ROI 动作                     整包读写、单任务增删改、审计
``pack_test``        ``test`` 动作                包内模板在目标图上试跑
``template_versions`` 版本视图集                  建版本落快照、restore 覆盖
``tags`` / ``annotations`` / ``effectiveness``  三个小视图集  各自模型
``template_ops``     函数视图                     批量导入、引用、校验、版本历史
``template_files``   函数视图                     按 MIME 发包内模板文件
``match_preview``    函数视图                     cv2.matchTemplate 实跑预览
===================  ==========================  ===============================

``urls.py`` 只从本模块导入，子模块的位置属实现细节，可以再拆而不动路由。
"""

from gaf_core.audit_constants import AuditResourceType
from gaf_core.mixins import AuditMixin
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from accounts.permissions import RoleBasedPermission
from resources.models import ResourcePack
from resources.serializers import ResourcePackSerializer
from resources.views._shared import _safe_extract_zip, logger  # noqa: F401
from resources.views.annotations import TemplateAnnotationViewSet
from resources.views.effectiveness import TemplateEffectivenessViewSet
from resources.views.match_preview import template_match_preview_view
from resources.views.pack_export import PackExportMixin
from resources.views.pack_import import PackImportMixin
from resources.views.pack_rois import PackRoisMixin
from resources.views.pack_state import PackStateMixin
from resources.views.pack_test import PackTestMixin
from resources.views.schema import ResourcePackSchema
from resources.views.tags import TagViewSet
from resources.views.template_files import template_file_view
from resources.views.template_ops import (
    resource_pack_version_history_view,
    resource_templates_view,
    resource_validation_view,
    template_batch_import_view,
    template_references_view,
)
from resources.views.template_versions import TemplateVersionViewSet


class ResourcePackViewSet(
    PackImportMixin,
    PackStateMixin,
    PackExportMixin,
    PackRoisMixin,
    PackTestMixin,
    AuditMixin,
    viewsets.ModelViewSet,
):
    """资源包管理视图集：导入/导出/校验/激活/模板列表/ROI 读写。

    动作方法分散在 ``pack_*`` 五个 mixin 里，类属性留在这里 —— 它们被所有动作共用。
    """

    queryset = (
        ResourcePack.objects.all()
        .select_related('game_profile')
        .prefetch_related('custom_tasks', 'scheduled_tasks', 'templates')
    )
    serializer_class = ResourcePackSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = 'view'
    filterset_fields = ['is_active', 'target_app']
    search_fields = ['name', 'author']
    audit_resource_type = AuditResourceType.RESOURCE_PACK
    # TD-268: per-method operation_ids for rois / roi_task / roi_delete
    # actions (see ResourcePackSchema._ROI_OP_IDS).
    schema = ResourcePackSchema()


__all__ = [
    "ResourcePackViewSet",
    "TemplateVersionViewSet",
    "TagViewSet",
    "TemplateAnnotationViewSet",
    "TemplateEffectivenessViewSet",
    "resource_pack_version_history_view",
    "resource_templates_view",
    "resource_validation_view",
    "template_batch_import_view",
    "template_file_view",
    "template_match_preview_view",
    "template_references_view",
]
