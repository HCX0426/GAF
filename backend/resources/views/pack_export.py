"""ResourcePackViewSet 的只读动作：导出 ZIP、模板列表、配置读取。"""

import json
import os
from pathlib import Path

from django.http import FileResponse
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response

from resources.import_utils import create_pack_zip, read_manifest


class PackExportMixin:
    @action(detail=True, methods=['get'], url_path='export')
    def export(self, request, pk=None):
        """Export a resource pack as a .gafpack ZIP file.

        The zip is created on-demand from the canonical `resources/`
        directory (single source of truth) and stored under
        `MEDIA_ROOT/resource_pack_zips/` as a transient download artifact.
        """
        resource_pack = self.get_object()
        pack_dir = resource_pack.directory_path
        if not os.path.isdir(pack_dir):
            return Response(
                {'detail': '资源包目录不存在'},
                status=status.HTTP_404_NOT_FOUND,
            )

        manifest = read_manifest(Path(pack_dir))
        if manifest is None:
            return Response(
                {'detail': 'manifest.json 不存在或解析失败'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        zip_path = create_pack_zip(Path(pack_dir), manifest)
        if not zip_path or not os.path.isfile(zip_path):
            return Response(
                {'detail': '生成资源包 ZIP 失败'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        pack_filename = os.path.basename(zip_path)
        return FileResponse(
            open(zip_path, 'rb'),
            as_attachment=True,
            filename=pack_filename,
            content_type='application/zip',
        )


    @action(detail=True, methods=['get'], url_path='templates')
    def templates(self, request, pk=None):
        """获取资源包中的模板文件列表，按子目录分组。"""
        resource_pack = self.get_object()
        templates_dir = os.path.join(resource_pack.directory_path, 'templates')
        template_groups = {}
        if os.path.isdir(templates_dir):
            for root, _dirs, files in os.walk(templates_dir):
                rel_dir = os.path.relpath(root, templates_dir).replace('\\', '/')
                if rel_dir == '.':
                    rel_dir = 'root'
                group_files = [
                    f for f in files
                    if f.lower().endswith(('.png', '.jpg', '.jpeg', '.bmp'))
                ]
                if group_files:
                    template_groups[rel_dir] = sorted(group_files)
        return Response({'templates': template_groups}, status=status.HTTP_200_OK)


    @action(detail=True, methods=['get'], url_path='config')
    def config(self, request, pk=None):
        """获取资源包的配置文件内容（settings.json 和 rois.json）。"""
        resource_pack = self.get_object()
        config_dir = os.path.join(resource_pack.directory_path, 'config')
        config_data = {}

        settings_path = os.path.join(config_dir, 'settings.json')
        if os.path.isfile(settings_path):
            with open(settings_path, encoding='utf-8') as f:
                config_data['settings'] = json.load(f)

        rois_path = os.path.join(config_dir, 'rois.json')
        if os.path.isfile(rois_path):
            with open(rois_path, encoding='utf-8') as f:
                config_data['rois'] = json.load(f)

        legacy_path = os.path.join(resource_pack.directory_path, 'config.json')
        if os.path.isfile(legacy_path):
            with open(legacy_path, encoding='utf-8') as f:
                config_data['legacy'] = json.load(f)

        return Response({'config': config_data}, status=status.HTTP_200_OK)
