"""模板与资源包的函数视图：批量导入、引用检查、模板列表、校验汇总、版本历史。"""

import os
import shutil
import tempfile
import zipfile

from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from resources.models import ResourcePack, TemplateEffectiveness
from resources.views._shared import logger


@extend_schema(
    tags=['resources'],
    summary='Batch import templates from ZIP into a resource pack',
    request=OpenApiTypes.OBJECT,
    responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT, 500: OpenApiTypes.OBJECT},
)
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def template_batch_import_view(request):
    """
    Batch import templates from a ZIP file into a resource pack.

    POST /api/resources/templates/batch-import/
    Body: multipart/form-data { zip_file, pack_id }
    Extracts image files from ZIP and saves them to the target pack's templates directory.
    """
    # @api_view allowed: file upload + ZIP extraction into filesystem, not model CRUD
    zip_file = request.FILES.get('zip_file')
    pack_id = request.data.get('pack_id')

    if not zip_file:
        return Response(
            {'detail': '请提供 zip_file'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not pack_id:
        return Response(
            {'detail': '请提供 pack_id'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        resource_pack = ResourcePack.objects.get(id=pack_id)
    except ResourcePack.DoesNotExist:
        return Response(
            {'detail': f'资源包不存在: id={pack_id}'},
            status=status.HTTP_404_NOT_FOUND,
        )

    templates_dir = os.path.join(resource_pack.directory_path, 'templates')
    os.makedirs(templates_dir, exist_ok=True)

    temp_dir = tempfile.mkdtemp(prefix='gaf_batch_import_')
    imported_count = 0
    skipped_count = 0
    errors = []

    try:
        with zipfile.ZipFile(zip_file, 'r') as zf:
            file_list = zf.namelist()
            image_extensions = {'.png', '.jpg', '.jpeg', '.bmp', '.webp'}

            for fname in file_list:
                basename = os.path.basename(fname)
                if not basename:
                    continue

                ext = os.path.splitext(basename)[1].lower()
                if ext not in image_extensions:
                    skipped_count += 1
                    continue

                try:
                    data = zf.read(fname)
                    dest_path = os.path.join(templates_dir, basename)
                    with open(dest_path, 'wb') as df:
                        df.write(data)
                    imported_count += 1
                except Exception as e:
                    logger.warning("import_templates: failed to import %s: %s", fname, e)
                    errors.append(f'{fname}: {str(e)}')

        return Response({
            'imported': imported_count,
            'skipped': skipped_count,
            'errors': errors[:10],
            'pack_name': resource_pack.name,
        }, status=status.HTTP_200_OK)

    except zipfile.BadZipFile:
        return Response(
            {'detail': '无效的 ZIP 文件'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@extend_schema(
    tags=['resources'],
    summary='Check template references before disable/delete',
    responses={200: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT},
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def template_references_view(request):
    """
    Check template references before disable/delete.

    GET /api/resources/templates/{id}/references/
    Returns counts of dependent records (annotations, effectiveness, etc.)
    """
    # @api_view allowed: cross-model reference aggregation (Template + Annotation + TemplateEffectiveness)
    from resources.models import Template

    template_id = request.query_params.get('id')
    if not template_id:
        return Response(
            {'detail': 'Missing id parameter'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        template = Template.objects.get(id=template_id)
    except Template.DoesNotExist:
        return Response(
            {'detail': f'Template not found: id={template_id}'},
            status=status.HTTP_404_NOT_FOUND,
        )

    references = {
        'annotations': template.annotations.count(),
        'template_name': template.name,
        'pack_name': template.resource_pack.name,
    }

    try:
        references['effectiveness_records'] = TemplateEffectiveness.objects.filter(
            template=template
        ).count()
    except Exception:
        logger.warning("check_template_references: TemplateEffectiveness query failed", exc_info=True)
        references['effectiveness_records'] = 0

    has_references = any(
        v > 0 for k, v in references.items() if k not in ('template_name', 'pack_name')
    )

    return Response({
        'template_id': int(template_id),
        'has_references': has_references,
        'references': references,
    }, status=status.HTTP_200_OK)


@extend_schema(
    tags=['resources'],
    summary='List templates from resource pack filesystem',
    responses={200: OpenApiTypes.OBJECT},
    parameters=[
        OpenApiParameter(
            name='pack_id',
            type=OpenApiTypes.INT,
            location=OpenApiParameter.QUERY,
            description='Filter templates by resource pack id',
        ),
    ],
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def resource_templates_view(request):
    """
    资源包模板列表 API。

    GET /api/resources/templates/?pack_id=N
    从 ResourcePack 的文件系统中读取模板列表，可按 pack_id 过滤。
    """
    # @api_view allowed: walks resource pack filesystem to list template image files, not model CRUD
    pack_id = request.query_params.get('pack_id')
    packs = ResourcePack.objects.all()
    if pack_id:
        packs = packs.filter(id=pack_id)

    templates = []
    for rp in packs:
        templates_dir = os.path.join(rp.directory_path, 'templates') if rp.directory_path else ''
        if templates_dir and os.path.isdir(templates_dir):
            for root, _dirs, files in os.walk(templates_dir):
                for f in files:
                    if f.lower().endswith(('.png', '.jpg', '.jpeg', '.bmp')):
                        rel_path = os.path.relpath(os.path.join(root, f), templates_dir)
                        fpath = os.path.join(root, f)
                        # TD-004 (Option A): serve template image directly from resources/
                        image_url = f'/api/v2/resources/templates/files/{rp.id}/{rel_path.replace(chr(92), "/")}'
                        templates.append({
                            'id': len(templates) + 1,
                            'pack_id': rp.id,
                            'pack_name': rp.name,
                            'name': rel_path.replace('\\', '/'),
                            'thumbnail_url': image_url,
                            'image_url': image_url,
                            'match_threshold': 0.85,
                            'region_info': '[0, 0, 1080, 1920]',
                            'is_valid': rp.is_active and os.path.getsize(fpath) > 0,
                            'tag_ids': [],
                            'updated_at': rp.updated_at.isoformat() if rp.updated_at else None,
                        })

    return Response({'results': templates, 'total': len(templates)})


@extend_schema(
    tags=['resources'],
    summary='Resource pack validation status aggregation',
    responses={200: OpenApiTypes.OBJECT},
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def resource_validation_view(request):
    """
    资源包验证状态 API。

    GET /api/resources/validation/
    从 ResourcePack 表查询各资源包的模板文件数量和有效性状态。
    """
    # @api_view allowed: aggregates template file validity across resource packs (custom report)
    from django.utils import timezone

    packs = ResourcePack.objects.all()
    results = []
    for rp in packs:
        templates_dir = os.path.join(rp.directory_path, 'templates') if rp.directory_path else ''
        template_count = 0
        valid_count = 0
        if templates_dir and os.path.isdir(templates_dir):
            for root, _dirs, files in os.walk(templates_dir):
                for f in files:
                    if f.lower().endswith(('.png', '.jpg', '.jpeg', '.bmp')):
                        template_count += 1
                        fpath = os.path.join(root, f)
                        if os.path.getsize(fpath) > 0:
                            valid_count += 1

        invalid_count = template_count - valid_count
        if template_count == 0:
            status_label = 'stale'
        elif invalid_count == 0:
            status_label = 'ok'
        elif invalid_count >= template_count * 0.5:
            status_label = 'stale'
        else:
            status_label = 'partial'

        results.append({
            'pack_id': rp.id,
            'pack_name': rp.name,
            'total_count': template_count,
            'valid_count': valid_count,
            'invalid_count': invalid_count,
            'status': status_label,
            'last_validated_at': rp.updated_at.isoformat() if rp.updated_at else None,
        })

    return Response({
        'results': results,
        'total': len(results),
        'last_validated': timezone.now().isoformat(),
    })


@extend_schema(
    tags=['resources'],
    summary='Resource pack version history and change log',
    responses={200: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT},
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def resource_pack_version_history_view(request, pk=None):
    """
    Resource pack version history and change log API.

    GET /api/resources/resource-packs/{id}/version-history/
    Returns version information and recent update history for a specific resource pack.
    """
    # @api_view allowed: custom version history report (model + filesystem aggregation)
    from resources.models import ResourcePack

    if not pk:
        return Response(
            {'detail': 'Missing resource pack ID'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        pack = ResourcePack.objects.get(pk=pk)
    except ResourcePack.DoesNotExist:
        return Response(
            {'detail': f'Resource pack {pk} not found'},
            status=status.HTTP_404_NOT_FOUND,
        )

    version_info = {
        'pack_id': pack.id,
        'pack_name': pack.name,
        'current_version': pack.version or '1.0.0',
        'description': pack.description,
        'created_at': pack.created_at.isoformat() if pack.created_at else None,
        'updated_at': pack.updated_at.isoformat() if pack.updated_at else None,
        'template_count': 0,
        'is_active': pack.is_active,
    }

    templates_dir = os.path.join(pack.directory_path, 'templates') if pack.directory_path else ''
    if templates_dir and os.path.isdir(templates_dir):
        version_info['template_count'] = sum(
            1 for f in os.listdir(templates_dir)
            if f.lower().endswith(('.png', '.jpg', '.jpeg', '.bmp'))
        )

    return Response(version_info)
