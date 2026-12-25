"""审计域视图:登录历史、用户会话、审计日志查询。"""

import logging

from django.utils.translation import gettext_lazy as _
from gaf_core.audit_constants import filter_sensitive_fields, get_client_ip
from gaf_core.mixins import AuditAction, AuditMixin, AuditResourceType, audit_action
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.models import AuditLog, LoginHistory, UserSession
from accounts.permissions import RoleBasedPermission
from accounts.serializers import AuditLogSerializer, LoginHistorySerializer, UserSessionSerializer

logger = logging.getLogger(__name__)


class UserSessionViewSet(AuditMixin, viewsets.GenericViewSet):
    """用户会话管理视图集，支持列出活跃会话、踢下线指定会话、批量踢下线。

    GET    /api/v2/accounts/auth/sessions/                  列出当前用户所有活跃会话
    DELETE /api/v2/accounts/auth/sessions/<id>/              踢下线指定会话
    POST   /api/v2/accounts/auth/sessions/logout_all_others/ 踢下线除当前外所有会话
    """

    serializer_class = UserSessionSerializer
    permission_classes = [IsAuthenticated]
    audit_resource_type = AuditResourceType.USER_SESSION
    # GenericViewSet has no Create/Update model mixins, so the default
    # perform_create/update/destroy hooks never fire. We disable them
    # to make the dead-code intent explicit; actual audit logging
    # happens via explicit log_audit calls in destroy() and via
    # @audit_action on logout_all_others().
    audit_log_create = False
    audit_log_update = False
    audit_log_destroy = False

    def get_queryset(self):
        """返回当前用户的活跃会话，按创建时间倒序。"""
        if getattr(self, "swagger_fake_view", False):
            return UserSession.objects.none()
        return UserSession.objects.filter(user=self.request.user, is_active=True)

    def _get_current_jti(self, request):
        """从请求的 access token 中提取 session_jti 自定义 claim，用于标记当前会话。

        CustomTokenObtainPairSerializer 在签发 access token 时注入了 `session_jti` claim
        (值为对应 refresh token 的 jti)，因此可通过 access token 识别当前会话。
        """
        from rest_framework_simplejwt.tokens import AccessToken, TokenError

        auth_header = request.META.get("HTTP_AUTHORIZATION", "")
        if not auth_header.startswith("Bearer "):
            return None

        token_str = auth_header[7:]
        try:
            access = AccessToken(token_str)
            return str(access.payload.get("session_jti", ""))
        except TokenError:
            return None

    def list(self, request):
        """列出当前用户所有活跃会话，标记当前会话。"""
        current_jti = self._get_current_jti(request)
        sessions = self.get_queryset()
        serializer = self.get_serializer(
            sessions,
            many=True,
            context={"current_jti": current_jti},
        )
        return Response(serializer.data, status=status.HTTP_200_OK)

    def destroy(self, request, pk=None):
        """踢下线指定会话：拉黑其 refresh token + 标记 is_active=False。"""
        from rest_framework_simplejwt.token_blacklist.models import (
            BlacklistedToken,
            OutstandingToken,
        )

        try:
            session = self.get_queryset().get(pk=pk)
        except UserSession.DoesNotExist:
            return Response(
                {"detail": "会话不存在或已下线"},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Prevent user from kicking their own current session via this endpoint
        current_jti = self._get_current_jti(request)
        if current_jti and session.refresh_token_jti == current_jti:
            return Response(
                {"detail": "不能踢下线当前会话，请使用登出功能"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Blacklist the refresh token via simplejwt's OutstandingToken
        try:
            outstanding = OutstandingToken.objects.get(
                user=request.user,
                jti=session.refresh_token_jti,
            )
            BlacklistedToken.objects.get_or_create(token=outstanding)
        except OutstandingToken.DoesNotExist:
            # Token may have already expired or been rotated; just mark session inactive
            logger.debug("会话踢出: refresh token 已过期或已轮换, 仅置会话失效")

        session.is_active = False
        session.save(update_fields=["is_active", "last_activity"])

        # Audit log: session kick (semantically a DELETE — session is revoked).
        from accounts.audit import log_audit

        log_audit(
            user=request.user,
            action=AuditAction.DELETE,
            resource_type=AuditResourceType.USER_SESSION,
            resource_id=str(session.id),
            details=filter_sensitive_fields(
                {
                    "device_name": session.device_name,
                    "refresh_token_jti": session.refresh_token_jti,
                }
            ),
            ip_address=get_client_ip(request),
        )

        return Response({"detail": _("会话已下线")}, status=status.HTTP_200_OK)

    @action(detail=False, methods=["post"], url_path="logout-all-others")
    @audit_action(
        action=AuditAction.DELETE,
        resource_type=AuditResourceType.USER_SESSION,
        resource_id_kw="",
    )
    def logout_all_others(self, request):
        """踢下线除当前会话外的所有活跃会话。"""
        from rest_framework_simplejwt.token_blacklist.models import (
            BlacklistedToken,
            OutstandingToken,
        )

        current_jti = self._get_current_jti(request)
        sessions = self.get_queryset().exclude(refresh_token_jti=current_jti) if current_jti else self.get_queryset()

        kicked_count = 0
        for session in sessions:
            try:
                outstanding = OutstandingToken.objects.get(
                    user=request.user,
                    jti=session.refresh_token_jti,
                )
                BlacklistedToken.objects.get_or_create(token=outstanding)
            except OutstandingToken.DoesNotExist:
                logger.debug("批量踢出: refresh token 已过期或已轮换, 仅置会话失效")
            session.is_active = False
            session.save(update_fields=["is_active", "last_activity"])
            kicked_count += 1

        return Response(
            {"detail": f"已踢下线 {kicked_count} 个其他会话"},
            status=status.HTTP_200_OK,
        )


class LoginHistoryViewSet(viewsets.ReadOnlyModelViewSet):
    """登录历史视图集 (M4)。

    GET /api/v2/accounts/login-history/           当前用户登录历史
    GET /api/v2/accounts/login-history/?user=<id> 管理员查看指定用户登录历史
    GET /api/v2/accounts/login-history/all/       管理员查看所有用户登录历史

    记录在 CustomTokenObtainPairSerializer._create_user_session 中自动创建。
    """

    serializer_class = LoginHistorySerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """返回登录历史记录。

        - 普通用户: 只能查看自己的登录历史
        - 管理员: 可通过 ?user=<id> 查看指定用户, 或 /all/ 查看全部
        """
        if getattr(self, "swagger_fake_view", False):
            return LoginHistory.objects.none()
        queryset = LoginHistory.objects.select_related("user").all()

        # Admin can filter by user_id
        user_id = self.request.query_params.get("user")
        if user_id:
            # Only admins can view other users' history
            if self.request.user.role != "admin":
                return queryset.filter(user=self.request.user)
            try:
                user_id_int = int(user_id)
                return queryset.filter(user_id=user_id_int)
            except (ValueError, TypeError):
                return queryset.none()

        # Non-admins can only see their own history
        if self.request.user.role != "admin":
            return queryset.filter(user=self.request.user)

        return queryset

    @action(detail=False, methods=["get"], url_path="all")
    def all_history(self, request):
        """管理员查看所有用户登录历史 (分页)。"""
        if request.user.role != "admin":
            return Response(
                {"detail": _("仅管理员可查看所有用户登录历史")},
                status=status.HTTP_403_FORBIDDEN,
            )
        queryset = LoginHistory.objects.select_related("user").all()
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """审计日志 API（只读） — R37-P3 从 tasks app 迁入 accounts (TD-039)。"""

    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = "view"
    serializer_class = AuditLogSerializer
    queryset = AuditLog.objects.all().select_related("user")
    filterset_fields = ["action", "resource_type"]
    # 关键字搜索：前端 ?search= 之前没有任何后端消费者（SearchFilter 生效但
    # 无 search_fields 时直接忽略参数），页面于是把搜索词塞进 resource_type,
    # 结果只能是「资源类型恰好等于关键字」的日志。这里显式声明可搜索字段。
    search_fields = ["user__username", "action", "resource_type", "resource_id", "ip_address"]
