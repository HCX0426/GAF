"""ResourcePackViewSet 的状态动作：激活、停用、校验、扫描、新建。"""

import json
from pathlib import Path

from django.conf import settings
from gaf_core.audit_constants import AuditAction, AuditResourceType
from gaf_core.mixins import audit_action
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response

from resources.import_utils import migrate_resource_pack
from resources.models import ResourcePack
from resources.serializers import ResourcePackSerializer
from resources.validators import validate_resource_pack, validate_resource_pack_structure


class PackStateMixin:
    @action(detail=True, methods=['post'], url_path='activate')
    @audit_action(AuditAction.UPDATE, AuditResourceType.RESOURCE_PACK)
    def activate(self, request, pk=None):
        """激活指定资源包，同时取消其他资源包的激活状态。"""
        resource_pack = self.get_object()
        ResourcePack.objects.filter(is_active=True).update(is_active=False)
        resource_pack.is_active = True
        resource_pack.save(update_fields=['is_active', 'updated_at'])
        return Response(
            ResourcePackSerializer(resource_pack).data,
            status=status.HTTP_200_OK,
        )


    @action(detail=True, methods=['post'], url_path='deactivate')
    @audit_action(AuditAction.UPDATE, AuditResourceType.RESOURCE_PACK)
    def deactivate(self, request, pk=None):
        """停用指定资源包。"""
        resource_pack = self.get_object()
        resource_pack.is_active = False
        resource_pack.save(update_fields=['is_active', 'updated_at'])
        return Response(
            ResourcePackSerializer(resource_pack).data,
            status=status.HTTP_200_OK,
        )


    @action(detail=True, methods=['post'], url_path='validate')
    def validate(self, request, pk=None):
        """校验资源包的结构完整性和版本兼容性。"""
        resource_pack = self.get_object()
        result = validate_resource_pack(resource_pack)
        if result["valid"]:
            return Response(result, status=status.HTTP_200_OK)
        return Response(result, status=status.HTTP_400_BAD_REQUEST)


    @action(detail=False, methods=['post'], url_path='validate-path')
    def validate_path(self, request):
        """校验指定路径的资源包目录结构（导入前预校验）。"""
        directory_path = request.data.get('directory_path', '')
        if not directory_path:
            return Response(
                {'valid': False, 'errors': ['directory_path 不能为空']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        result = validate_resource_pack_structure(directory_path)
        if result["valid"]:
            return Response(result, status=status.HTTP_200_OK)
        return Response(result, status=status.HTTP_400_BAD_REQUEST)


    @action(detail=False, methods=['post'], url_path='scan')
    @audit_action(AuditAction.IMPORT, AuditResourceType.RESOURCE_PACK, resource_id_kw="")
    def scan_packs(self, request):
        """扫描 resources/ 目录下的所有子文件夹，将未导入的资源包注册到数据库。

        每个子文件夹应有 manifest.json 描述资源包元数据。
        已存在的资源包（同名同版本）会更新，不存在的会创建。
        """
        project_root = Path(settings.BASE_DIR).parent
        resources_dir = project_root / "resources"

        if not resources_dir.is_dir():
            return Response(
                {"detail": "资源目录不存在", "path": str(resources_dir)},
                status=status.HTTP_404_NOT_FOUND,
            )

        results = []
        for subdir in sorted(resources_dir.iterdir()):
            if not subdir.is_dir():
                continue
            result = migrate_resource_pack(str(subdir), activate=False, deep_import=True)
            result["name"] = subdir.name
            results.append(result)

        ghost_packs = []
        for pack in ResourcePack.objects.all():
            if pack.directory_path and not Path(pack.directory_path).is_dir():
                ghost_packs.append({"id": pack.id, "name": pack.name, "directory": pack.directory_path})

        success_count = sum(1 for r in results if "error" not in r)
        return Response({
            "total": len(results),
            "success": success_count,
            "failed": len(results) - success_count,
            "results": results,
            "ghost_packs": ghost_packs,
        })


    @action(detail=False, methods=['post'], url_path='create')
    def create_pack(self, request):
        """新建资源包，自动生成目录结构和 manifest.json。"""
        name = request.data.get('name', '').strip()
        version = request.data.get('version', '1.0').strip()
        target_app = request.data.get('target_app', '').strip()
        description = request.data.get('description', '').strip()

        if not name:
            return Response(
                {'detail': '资源包名称不能为空'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        import re
        if not re.match(r'^[\w\-\u4e00-\u9fff]+$', name):
            return Response(
                {'detail': '名称只能包含字母、数字、中文、横线和下划线'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        project_root = Path(settings.BASE_DIR).parent
        resources_dir = project_root / "resources"
        pack_dir = resources_dir / name

        if pack_dir.exists():
            existing = ResourcePack.objects.filter(name=name, version=version).first()
            if existing:
                return Response(
                    {'detail': f'同名同版本资源包已存在: {name} v{version}'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        templates_dir = pack_dir / "templates"
        templates_dir.mkdir(parents=True, exist_ok=True)

        from django.utils import timezone
        manifest = {
            'name': name,
            'version': version,
            'description': description,
            'target_app': target_app if target_app else None,
            'author': request.user.username if request.user.is_authenticated else 'unknown',
            'created_at': timezone.now().isoformat(),
            'updated_at': timezone.now().isoformat(),
            'template_count': 0,
        }
        manifest_path = pack_dir / "manifest.json"
        with open(manifest_path, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)

        resource_pack = ResourcePack.objects.create(
            name=name,
            version=version,
            description=description,
            target_app=target_app if target_app else '',
            author=manifest['author'],
            directory_path=str(pack_dir),
            is_active=False,
        )
        # @audit_action cannot capture the new pack ID (detail=False URL has
        # no pk); log manually so resource_id is the actual new pack PK.
        if self.audit_log_create:
            self._log_audit(AuditAction.CREATE, resource_pack)

        return Response(
            ResourcePackSerializer(resource_pack).data,
            status=status.HTTP_201_CREATED,
        )
