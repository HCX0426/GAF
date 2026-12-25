"""ResourcePackViewSet 的 ROI 动作：整包读写、单任务增删改与审计。"""

import json
import os

from drf_spectacular.utils import extend_schema
from gaf_core.audit_constants import AuditAction, AuditResourceType, get_client_ip
from gaf_core.mixins import audit_action
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response

from resources.serializers import RoiFullSerializer, RoiSerializer, RoiTaskSerializer
from resources.views.schema import _ROI_DELETE_PARAMETERS, _ROI_TASK_PARAMETERS


class PackRoisMixin:
    def _rois_path(self, resource_pack) -> str:
        """Return the absolute path to the pack's rois.json."""
        return os.path.join(resource_pack.directory_path, 'config', 'rois.json')


    def _read_rois(self, resource_pack) -> dict:
        """Read rois.json from the pack's config dir.

        Returns an empty structure ``{'public': {}, 'tasks': {}}`` when the
        file is missing or malformed so callers can safely mutate the result.
        """
        rois_path = self._rois_path(resource_pack)
        if not os.path.isfile(rois_path):
            return {'public': {}, 'tasks': {}}
        try:
            with open(rois_path, encoding='utf-8') as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return {'public': {}, 'tasks': {}}
        # Normalise: ensure both keys exist
        if not isinstance(data, dict):
            return {'public': {}, 'tasks': {}}
        data.setdefault('public', {})
        data.setdefault('tasks', {})
        return data


    def _write_rois(self, resource_pack, data: dict) -> None:
        """Write rois.json atomically (write-then-replace)."""
        rois_path = self._rois_path(resource_pack)
        os.makedirs(os.path.dirname(rois_path), exist_ok=True)
        # Write to a temp file then move, so a partial write does not
        # corrupt the existing rois.json if the process is interrupted.
        tmp_path = rois_path + '.tmp'
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, rois_path)


    def _get_task_rois(self, data: dict, task_name: str) -> dict:
        """Return the ROI map for a single task.

        ``task_name='public'`` returns the public group; any other value is
        looked up under ``data['tasks'][task_name]``. Returns an empty dict
        when the task does not exist.
        """
        if task_name == 'public':
            return data.get('public', {})
        return data.get('tasks', {}).get(task_name, {})


    def _set_task_rois(self, data: dict, task_name: str, rois: dict) -> None:
        """Write the ROI map for a single task back into the full structure."""
        if task_name == 'public':
            data['public'] = rois
        else:
            data.setdefault('tasks', {})[task_name] = rois


    @extend_schema(
        description='Get or replace the full rois.json for a resource pack.',
    )
    @action(detail=True, methods=['get', 'put'], url_path='rois')
    def rois(self, request, pk=None):
        """GET/PUT the full rois.json for a resource pack.

        GET /api/v2/resources/resource-packs/{pk}/rois/
            Returns ``{public: {name: [x,y,w,h]}, tasks: {task_name: {...}}}``.

        PUT /api/v2/resources/resource-packs/{pk}/rois/
            Replaces the entire rois.json with the request body. Write
            requires ``manage`` permission (enforced by get_permissions).
        """
        resource_pack = self.get_object()

        if request.method == 'GET':
            data = self._read_rois(resource_pack)
            return Response(data, status=status.HTTP_200_OK)

        # PUT — full replace
        serializer = RoiFullSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data
        # Normalise keys so the file always has both 'public' and 'tasks'
        normalized = {
            'public': validated.get('public', {}),
            'tasks': validated.get('tasks', {}),
        }
        self._write_rois(resource_pack, normalized)
        # Manual audit log (mixed GET/PUT endpoint — @audit_action would
        # also fire on GET). resource_type is RESOURCE_PACK since ROIs are
        # a child resource of the pack (no separate i18n key).
        self._log_roi_audit(request, AuditAction.UPDATE, str(resource_pack.pk), {
            'op': 'rois_replace',
            'task_name': '*',
        })
        return Response(normalized, status=status.HTTP_200_OK)


    @extend_schema(
        parameters=_ROI_TASK_PARAMETERS,
        description='Get/replace/add ROIs for a single task.',
    )
    @action(detail=True, methods=['get', 'put', 'post'], url_path=r'rois/(?P<task_name>[^/.]+)')
    def roi_task(self, request, pk=None, task_name=None):
        """GET/PUT/POST ROIs for a single task.

        GET /api/v2/resources/resource-packs/{pk}/rois/{task_name}/
            Returns ``{task_name: str, rois: {name: [x,y,w,h]}}``.

        PUT /api/v2/resources/resource-packs/{pk}/rois/{task_name}/
            Replaces all ROIs for the given task with the request body
            (a map of ``{name: [x,y,w,h]}``).

        POST /api/v2/resources/resource-packs/{pk}/rois/{task_name}/
            Adds a single ROI. Body: ``{name: str, coords: [x,y,w,h]}``.
            If a ROI with the same name exists it is overwritten.
        """
        resource_pack = self.get_object()
        data = self._read_rois(resource_pack)

        if request.method == 'GET':
            rois = self._get_task_rois(data, task_name)
            return Response(
                {'task_name': task_name, 'rois': rois},
                status=status.HTTP_200_OK,
            )

        if request.method == 'PUT':
            # Body is a map of {roi_name: [x,y,w,h]}
            serializer = RoiTaskSerializer(data={
                'task_name': task_name,
                'rois': request.data if isinstance(request.data, dict) else {},
            })
            serializer.is_valid(raise_exception=True)
            self._set_task_rois(data, task_name, serializer.validated_data['rois'])
            self._write_rois(resource_pack, data)
            self._log_roi_audit(request, AuditAction.UPDATE, str(resource_pack.pk), {
                'op': 'roi_task_replace',
                'task_name': task_name,
            })
            return Response(
                {'task_name': task_name, 'rois': serializer.validated_data['rois']},
                status=status.HTTP_200_OK,
            )

        # POST — add a single ROI
        serializer = RoiSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data['name']
        coords = serializer.validated_data['coords']

        task_rois = dict(self._get_task_rois(data, task_name))
        task_rois[name] = coords
        self._set_task_rois(data, task_name, task_rois)
        self._write_rois(resource_pack, data)
        self._log_roi_audit(request, AuditAction.CREATE, str(resource_pack.pk), {
            'op': 'roi_add',
            'task_name': task_name,
            'roi_name': name,
        })
        return Response(
            {'task_name': task_name, 'name': name, 'coords': coords},
            status=status.HTTP_201_CREATED,
        )


    @extend_schema(
        parameters=_ROI_DELETE_PARAMETERS,
        description='Delete a single ROI from a task.',
    )
    @action(
        detail=True,
        methods=['delete'],
        url_path=r'rois/(?P<task_name>[^/.]+)/(?P<roi_name>[^/.]+)',
    )
    @audit_action(AuditAction.DELETE, AuditResourceType.RESOURCE_PACK)
    def roi_delete(self, request, pk=None, task_name=None, roi_name=None):
        """DELETE a single ROI from a task.

        DELETE /api/v2/resources/resource-packs/{pk}/rois/{task_name}/{roi_name}/
            Removes the named ROI from the given task. Returns 404 if the
            ROI does not exist.
        """
        resource_pack = self.get_object()
        data = self._read_rois(resource_pack)
        task_rois = self._get_task_rois(data, task_name)

        if roi_name not in task_rois:
            return Response(
                {'detail': f'ROI {roi_name!r} not found in task {task_name!r}'},
                status=status.HTTP_404_NOT_FOUND,
            )

        del task_rois[roi_name]
        # _get_task_rois returned a reference into `data` for the tasks dict;
        # for the 'public' group it's data['public'] (same reference). So the
        # del above already mutated `data`. Write it back.
        self._write_rois(resource_pack, data)
        return Response(
            {'deleted': roi_name, 'task_name': task_name},
            status=status.HTTP_200_OK,
        )


    def _log_roi_audit(self, request, action, resource_id, details):
        """Write an audit log row for ROI write operations.

        ROI writes are file-based (``rois.json`` under the pack directory),
        so they bypass ``AuditMixin.perform_*``. We log directly via
        ``accounts.audit.log_audit`` with ``resource_type=RESOURCE_PACK``
        (ROIs are a child resource of the pack; no separate i18n key).
        ``details`` carries the operation kind so auditors can distinguish
        replace / add / delete at a glance.
        """
        from accounts.audit import log_audit

        log_audit(
            user=getattr(request, 'user', None),
            action=action,
            resource_type=AuditResourceType.RESOURCE_PACK,
            resource_id=resource_id,
            details=details,
            ip_address=get_client_ip(request),
        )
