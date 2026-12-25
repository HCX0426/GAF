"""ResourcePackViewSet 的导入动作：ZIP 与目录两条入口，外加写权限判定。"""

import os
import shutil
import tempfile
import zipfile
from pathlib import Path

from django.conf import settings
from gaf_core.audit_constants import AuditAction
from gaf_core.mixins import build_diff_details
from rest_framework import status
from rest_framework.response import Response

from resources.import_utils import create_or_update_pack, get_destination_dir, get_resources_root, read_manifest
from resources.serializers import ResourcePackSerializer
from resources.validators import validate_resource_pack_structure
from resources.views._shared import _find_pack_root, _safe_extract_zip


class PackImportMixin:
    def get_permissions(self):
        """写操作需要 manage 权限。"""
        if self.action in (
            'create', 'update', 'partial_update', 'destroy',
            'activate', 'deactivate', 'import_pack',
        ):
            self.required_permission = 'manage'
        elif self.action in ('rois', 'roi_task', 'roi_delete') and self.request.method in ('PUT', 'POST', 'DELETE'):
            # R37-P2 C3: ROI write ops require manage; GET stays at view.
            self.required_permission = 'manage'
        else:
            self.required_permission = 'view'
        return super().get_permissions()


    def create(self, request, *args, **kwargs):
        """上传/导入资源包，支持 ZIP 文件或目录路径。"""
        directory_path = request.data.get('directory_path', '')
        zip_file = request.FILES.get('zip_file')

        if not directory_path and not zip_file:
            return Response(
                {'detail': '请提供 directory_path 或 zip_file'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if zip_file:
            return self._import_from_zip(request, zip_file)

        return self._import_from_directory(request, directory_path)


    def _build_audit_details(self, action, instance, *, old_instance=None):
        """Build audit details for ResourcePack writes.

        ``config_data`` is excluded — it can carry arbitrary user config and
        is not auditable field-by-field. ``directory_path`` is included for
        traceability (where the pack was imported from).
        """
        snapshot_keys = ("name", "version", "is_active", "target_app", "directory_path")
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


    def _import_from_zip(self, request, zip_file):
        """Import a resource pack from an uploaded ZIP file.

        TD-004 (Option A): The extracted files are placed directly under the
        project `resources/<pack_name>/` directory. No copy is made under
        `MEDIA_ROOT/resource_packs/`. The database record points to the
        canonical `resources/` location.

        Args:
            request: HTTP request object.
            zip_file: Uploaded ZIP file object.

        Returns:
            Response with the created/updated ResourcePack.
        """
        temp_dir = tempfile.mkdtemp(prefix='gaf_import_')
        try:
            with zipfile.ZipFile(zip_file, 'r') as zf:
                _safe_extract_zip(zf, temp_dir)

            pack_dir = _find_pack_root(temp_dir)
            validation = validate_resource_pack_structure(pack_dir)
            if not validation["valid"]:
                return Response(
                    {'detail': '资源包校验失败', 'errors': validation["errors"]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            manifest = read_manifest(pack_dir)
            dest_dir = get_destination_dir(manifest)
            if dest_dir.exists():
                shutil.rmtree(str(dest_dir), ignore_errors=True)
            shutil.copytree(pack_dir, str(dest_dir))

            resource_pack = create_or_update_pack(manifest, str(dest_dir), activate=False)
            # AuditMixin's perform_create is bypassed because this view
            # overrides ``create()`` to handle ZIP imports directly; log
            # the IMPORT action manually after the pack row is committed.
            if self.audit_log_create:
                self._log_audit(AuditAction.IMPORT, resource_pack)
            return Response(
                ResourcePackSerializer(resource_pack).data,
                status=status.HTTP_201_CREATED,
            )
        except zipfile.BadZipFile:
            return Response(
                {'detail': '无效的 ZIP 文件'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


    def _import_from_directory(self, request, directory_path):
        """Import a resource pack from a directory path.

        TD-004 (Option A): If the provided directory is already under the
        project `resources/` tree, it is used in-place (the database record
        points to it). Otherwise the pack is copied into the canonical
        `resources/<pack_name>/` location so that `resources/` remains the
        single source of truth.

        Args:
            request: HTTP request object.
            directory_path: Resource pack directory path.

        Returns:
            Response with the created/updated ResourcePack.
        """
        if not os.path.isdir(directory_path):
            return Response(
                {'detail': f'目录不存在: {directory_path}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # S3/P1-2: restrict imports to the project tree (or explicit allowlist
        # via GAF_RESOURCE_IMPORT_ROOTS, os.pathsep-separated). Without this, a
        # manage-permission user could copy arbitrary server-local directories
        # (e.g. ~/.ssh) into the downloadable resources tree.
        resolved_source = Path(directory_path).resolve()
        allowed_roots = [Path(settings.BASE_DIR).resolve().parent]
        extra_roots = os.getenv("GAF_RESOURCE_IMPORT_ROOTS", "")
        for raw in extra_roots.split(os.pathsep):
            if raw.strip():
                allowed_roots.append(Path(raw.strip()).resolve())
        if not any(
            resolved_source == root or root in resolved_source.parents
            for root in allowed_roots
        ):
            return Response(
                {
                    'detail': '目录不在允许的导入范围内（项目根目录或 GAF_RESOURCE_IMPORT_ROOTS 白名单）',
                    'directory': str(resolved_source),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        validation = validate_resource_pack_structure(directory_path)
        if not validation["valid"]:
            return Response(
                {'detail': '资源包校验失败', 'errors': validation["errors"]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        manifest = read_manifest(directory_path)
        dest_dir = get_destination_dir(manifest)
        source_path = Path(directory_path)
        resources_root = get_resources_root()

        # If the source is outside resources/, copy it to the canonical location.
        try:
            source_path.relative_to(resources_root)
            in_resources = True
        except ValueError:
            in_resources = False

        if not in_resources:
            if dest_dir.exists():
                shutil.rmtree(str(dest_dir), ignore_errors=True)
            shutil.copytree(str(source_path), str(dest_dir))
            target_dir = str(dest_dir)
        else:
            target_dir = directory_path

        resource_pack = create_or_update_pack(manifest, target_dir, activate=False)
        # See _import_from_zip: log IMPORT manually (create() is overridden).
        if self.audit_log_create:
            self._log_audit(AuditAction.IMPORT, resource_pack)
        return Response(
            ResourcePackSerializer(resource_pack).data,
            status=status.HTTP_201_CREATED,
        )
