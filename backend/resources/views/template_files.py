"""模板文件服务：按 MIME 把包内模板文件发出去。"""

from pathlib import Path

from django.http import FileResponse, Http404
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated

from resources.models import ResourcePack


@extend_schema(
    tags=['resources'],
    summary='Serve a template image file from resources/',
    responses={
        (200, 'image/png'): OpenApiTypes.BINARY,
        (200, 'image/jpeg'): OpenApiTypes.BINARY,
        (200, 'image/webp'): OpenApiTypes.BINARY,
        404: OpenApiTypes.OBJECT,
    },
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def template_file_view(request, pack_id, file_path):
    """Serve a template image file from the canonical resources/ directory.

    TD-004 (Option A): Template images are served directly from
    `resources/<pack_name>/templates/<file_path>`. The database only stores
    metadata; no MEDIA_ROOT copy is required.

    Args:
        request: HTTP request.
        pack_id: ResourcePack primary key.
        file_path: Relative path inside the pack's templates/ directory.

    Returns:
        FileResponse for the image file.
    """
    try:
        pack = ResourcePack.objects.get(pk=pack_id)
    except ResourcePack.DoesNotExist:
        raise Http404("Resource pack not found") from None

    if not pack.directory_path:
        raise Http404("Resource pack has no directory_path")

    # Resolve the requested file under pack.directory_path/templates/.
    base_dir = Path(pack.directory_path).resolve()
    templates_dir = (base_dir / "templates").resolve()
    requested_path = (templates_dir / file_path).resolve()

    # Traversal protection: requested_path must be inside templates_dir.
    try:
        requested_path.relative_to(templates_dir)
    except ValueError as exc:
        raise Http404("Invalid file path") from exc

    if not requested_path.is_file():
        raise Http404("Template file not found")

    content_type = _guess_image_content_type(requested_path.suffix)
    return FileResponse(
        open(requested_path, 'rb'),
        content_type=content_type,
    )


def _guess_image_content_type(ext):
    """Return a MIME type for common image extensions."""
    mapping = {
        '.png': 'image/png',
        '.jpg': 'image/jpeg',
        '.jpeg': 'image/jpeg',
        '.bmp': 'image/bmp',
        '.webp': 'image/webp',
    }
    return mapping.get(ext.lower(), 'application/octet-stream')
