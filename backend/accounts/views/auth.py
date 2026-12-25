"""认证域视图:登录/刷新/登出、httpOnly refresh cookie、worker 令牌、
TOTP 双因子、口令重置与修改。"""

import logging
import secrets
import time

import pyotp
from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import OpenApiTypes, extend_schema
from gaf_core.audit_constants import filter_sensitive_fields, get_client_ip
from gaf_core.mixins import AuditAction, AuditResourceType
from rest_framework import generics, status, viewsets
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenBlacklistView, TokenObtainPairView, TokenRefreshView
from workers.services import create_worker_token, list_worker_tokens, revoke_worker_token

from accounts.models import User, UserSession
from accounts.permissions import RoleBasedPermission
from accounts.serializers import (
    ChangePasswordSerializer,
    CustomTokenObtainPairSerializer,
    CustomTokenRefreshSerializer,
    Login2FASerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    TOTPDisableSerializer,
    TOTPSetupSerializer,
    TOTPVerifySetupSerializer,
    UserSerializer,
    WorkerTokenCreateSerializer,
    WorkerTokenListSerializer,
    WorkerTokenResponseSerializer,
)

logger = logging.getLogger(__name__)


# ── httpOnly Refresh Cookie (安全评审 2026-09-05, S6 延伸) ─────────────────────
# 将「活跃账户」的 refresh token 写入 httpOnly Cookie, 而非仅存于前端 JS 可读存储,
# 以抵御 XSS 窃取 refresh token。多账户切换时目标账户令牌仍走 sessionStorage
# (gaf_saved_accounts, 仅浏览器会话内存活) 经 body 提交 —— 这是本架构下「无缝多账户
# 切换」与「XSS 防护」之间的权衡: 活跃会话的 refresh token 不再以 JS 可读形式存在
# (httpOnly Cookie 不可被 JS 读取), parked 的次级账户令牌保留在 sessionStorage
# (仅多账户用户、随浏览器会话销毁)。OAuth 重定向流程因 dev 下 Set-Cookie 无法到达
# 前端同源域, 仍走 legacy body / sessionStorage 机制 (已知 residual)。


REFRESH_COOKIE_NAME = "gaf_refresh"


def _refresh_cookie_max_age(remember_me: bool) -> int | None:
    if not remember_me:
        return None  # 会话级 Cookie, 关闭浏览器即失效
    return int(getattr(settings, "GAF_REMEMBER_ME_DAYS", 30)) * 24 * 3600


def set_refresh_cookie(request, response, refresh_token: str, remember_me: bool = False) -> None:
    """在响应上写入 httpOnly refresh Cookie。"""
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        refresh_token,
        httponly=True,
        secure=request.is_secure(),
        samesite="Lax",
        path="/",
        max_age=_refresh_cookie_max_age(remember_me),
    )


def clear_refresh_cookie(response) -> None:
    response.delete_cookie(REFRESH_COOKIE_NAME, path="/")


def get_refresh_cookie(request) -> str | None:
    return request.COOKIES.get(REFRESH_COOKIE_NAME)


class CustomTokenObtainPairView(TokenObtainPairView):
    """
    自定义登录视图，使用 CustomTokenObtainPairSerializer 以支持 remember_me 参数。

    POST /api/v2/auth/login/
    入参: { "username": "...", "password": "...", "remember_me": true/false }
    返回: { "access": "...", "refresh": "..." }
    """

    serializer_class = CustomTokenObtainPairSerializer
    # H8 fix: stricter scoped throttle on login to mitigate brute-force /
    # credential stuffing. Combined with the global anon/user throttles
    # configured in settings/base.py, this limits a single IP to 5 login
    # attempts per minute.
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request, *args, **kwargs):
        """Issue JWT tokens and write an audit LOGIN row on success."""
        response = super().post(request, *args, **kwargs)
        if response.status_code == status.HTTP_200_OK and not response.data.get("requires_2fa"):
            # Successful password login (2FA users get a temp_token instead —
            # audited separately in Login2FAView).
            username = request.data.get("username", "")
            user = User.objects.filter(username=username).first()
            if user is not None:
                from accounts.audit import log_audit

                log_audit(
                    user=user,
                    action=AuditAction.LOGIN,
                    resource_type=AuditResourceType.USER,
                    resource_id=str(user.id),
                    details=filter_sensitive_fields(
                        {
                            "method": "password",
                            "remember_me": bool(request.data.get("remember_me", False)),
                        }
                    ),
                    ip_address=get_client_ip(request),
                )
        # S6 延伸: 将 refresh token 写入 httpOnly Cookie (XSS 防护)
        if response.status_code == status.HTTP_200_OK:
            refresh = response.data.get("refresh")
            if refresh:
                remember_me = bool(request.data.get("remember_me", False))
                set_refresh_cookie(request, response, refresh, remember_me)
        return response


class CustomTokenRefreshView(TokenRefreshView):
    """
    自定义 Token 刷新视图，使用 CustomTokenRefreshSerializer 以支持 remember_me Token 续期。

    POST /api/v2/auth/refresh/
    入参: { "refresh": "..." } 或 httpOnly Cookie (gaf_refresh)
    返回: { "access": "...", "refresh": "..." } 并刷新 gaf_refresh Cookie
    """

    serializer_class = CustomTokenRefreshSerializer

    def get_serializer(self, *args, **kwargs):
        # S6 延伸: 若 body 未带 refresh, 退回 httpOnly Cookie (XSS 防护)
        if "data" in kwargs and not kwargs["data"].get("refresh"):
            cookie = get_refresh_cookie(self.request)
            if cookie:
                kwargs = {**kwargs, "data": {**kwargs["data"], "refresh": cookie}}
        return super().get_serializer(*args, **kwargs)

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        # 旋转后的 refresh 写回 httpOnly Cookie
        if response.status_code == status.HTTP_200_OK:
            refresh = response.data.get("refresh")
            if refresh:
                try:
                    from rest_framework_simplejwt.tokens import RefreshToken as _SimpleJWTRefreshToken

                    remember_me = bool(_SimpleJWTRefreshToken(refresh).payload.get("remember_me", False))
                except Exception:
                    # N183: 不静默吞错 —— 解析失败按会话级 Cookie 处理并记录
                    logger.debug("S6 Cookie: 解析旋转后 remember_me 失败, 按会话级处理")
                    remember_me = False
                set_refresh_cookie(request, response, refresh, remember_me)
        return response


class CustomTokenBlacklistView(TokenBlacklistView):
    """登出视图: 拉黑 refresh token 并清除 httpOnly Cookie。"""

    def get_serializer(self, *args, **kwargs):
        # body 未带 refresh 时, 从 httpOnly Cookie 读取
        if "data" in kwargs and not kwargs["data"].get("refresh"):
            cookie = get_refresh_cookie(self.request)
            if cookie:
                kwargs = {**kwargs, "data": {**kwargs["data"], "refresh": cookie}}
        return super().get_serializer(*args, **kwargs)

    def post(self, request, *args, **kwargs):
        # 登出前先解析 refresh 的 jti, 以便把对应 UserSession 置为非活跃 ——
        # 否则会话列表里已登出的设备仍然显示为在线, 只能等它自然过期。
        jti = self._current_refresh_jti(request)
        response = super().post(request, *args, **kwargs)
        clear_refresh_cookie(response)
        if jti and response.status_code < status.HTTP_400_BAD_REQUEST:
            UserSession.objects.filter(refresh_token_jti=jti, is_active=True).update(is_active=False)
        return response

    @staticmethod
    def _current_refresh_jti(request):
        """从 body 或 httpOnly Cookie 取 refresh token 的 jti; 解析失败返回 None。"""
        refresh_str = None
        try:
            refresh_str = request.data.get("refresh")
        except Exception:  # noqa: BLE001 — 非 JSON/form body 时退回 Cookie
            logger.debug("登出: 读取 body 中的 refresh 失败, 改用 Cookie")
        if not refresh_str:
            refresh_str = get_refresh_cookie(request)
        if not refresh_str:
            return None
        try:
            return str(RefreshToken(refresh_str).payload.get("jti", "")) or None
        except Exception:  # noqa: BLE001 — token 非法/已过期不应阻断登出
            logger.warning("登出: 解析 refresh token 失败, 跳过 UserSession 状态同步", exc_info=True)
            return None


class WorkerTokenViewSet(viewsets.ViewSet):
    """Worker Token 管理视图集，提供 Token 的创建、列表和吊销功能。"""

    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = "manage"

    @extend_schema(
        request=WorkerTokenCreateSerializer,
        responses={201: WorkerTokenResponseSerializer},
        description="Generate a new Worker Token and create the Worker record.",
    )
    def create(self, request):
        """生成新的 Worker Token，创建 Worker 记录并返回完整 Token。

        POST /api/auth/agent-tokens/
        入参: { "name": "my-agent", "permissions": ["task.execute", ...] }
        返回: { "token": "...", "agent_id": "...", "name": "..." }
        """
        serializer = WorkerTokenCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        name = serializer.validated_data["name"]
        permissions = serializer.validated_data.get("permissions", [])

        # spec-58-A (TD-296): wrap token issuance + audit log in a
        # transaction so an audit-log failure cannot leave a Worker row
        # without an audit trail. IntegrityError (e.g. token hash collision
        # under race) returns 409 instead of leaking a 500.
        try:
            with transaction.atomic():
                # Service handles token generation, hash + preview storage, and Worker creation.
                agent, token = create_worker_token(name, permissions)

                # Audit log: agent token issuance — never log the raw token.
                from accounts.audit import log_audit

                log_audit(
                    user=request.user,
                    action=AuditAction.CREATE,
                    resource_type=AuditResourceType.AGENT_TOKEN,
                    resource_id=str(agent.id),
                    details=filter_sensitive_fields(
                        {
                            "agent_id": agent.agent_id,
                            "name": agent.hostname,
                            "permissions": permissions,
                        }
                    ),
                    ip_address=get_client_ip(request),
                )
        except IntegrityError:
            return Response(
                {"detail": "Worker Token 生成失败，名称或数据冲突"},
                status=status.HTTP_409_CONFLICT,
            )

        response_serializer = WorkerTokenResponseSerializer(
            {
                "token": token,
                "agent_id": agent.agent_id,
                "name": agent.hostname,
                "id": agent.id,
                "status": agent.status,
                "created_at": agent.created_at,
            }
        )
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=None,
        responses={200: WorkerTokenListSerializer(many=True)},
        description="List all Worker Tokens (token value masked).",
    )
    def list(self, request):
        """列出当前所有 Worker Token（隐藏完整 Token 值）。

        GET /api/auth/agent-tokens/
        返回 Token 列表，token 字段仅显示前后各 4 位预览。
        """
        # Service returns list of dicts with token preview (no raw token values).
        results = list_worker_tokens()

        list_serializer = WorkerTokenListSerializer(results, many=True)
        return Response(list_serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        request=None,
        responses={200: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT},
        description="Revoke (delete) a Worker Token by id.",
    )
    def destroy(self, request, pk=None):
        """吊销指定 Worker Token，删除 Worker 记录。

        DELETE /api/auth/agent-tokens/{id}/
        """
        agent = revoke_worker_token(pk)
        if agent is None:
            return Response(
                {"detail": "Worker Token 不存在"},
                status=status.HTTP_404_NOT_FOUND,
            )

        agent_id = agent.agent_id
        # Audit log: worker token revocation.
        from accounts.audit import log_audit

        log_audit(
            user=request.user,
            action=AuditAction.DELETE,
            resource_type=AuditResourceType.AGENT_TOKEN,
            resource_id=str(pk),
            details=filter_sensitive_fields(
                {
                    "agent_id": agent_id,
                }
            ),
            ip_address=get_client_ip(request),
        )
        return Response(
            {"detail": f"Token {agent_id} 已吊销"},
            status=status.HTTP_200_OK,
        )


class TOTPSetupView(generics.GenericAPIView):
    """
    2FA 设置初始化视图。

    POST /api/v2/auth/2fa/setup/
    生成 TOTP secret 和 otpauth URI，返回给前端渲染二维码。
    """

    serializer_class = TOTPSetupSerializer
    permission_classes = [IsAuthenticated]

    def post(self, request):
        """生成 TOTP 密钥，返回 secret 和 QR Code URI。"""
        user = request.user
        if user.totp_enabled:
            return Response(
                {"detail": "2FA 已启用，请先禁用以重新设置"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        secret = pyotp.random_base32()
        app_name = getattr(settings, "GAF_APP_NAME", "GAF")
        issuer = app_name
        otp_uri = pyotp.totp.TOTP(secret).provisioning_uri(
            name=user.username,
            issuer_name=issuer,
        )

        user.totp_secret = secret
        user.save(update_fields=["totp_secret"])

        # Audit log: 2FA setup initiated (secret never logged).
        from accounts.audit import log_audit

        log_audit(
            user=user,
            action=AuditAction.UPDATE,
            resource_type=AuditResourceType.USER,
            resource_id=str(user.id),
            details=filter_sensitive_fields(
                {
                    "totp": "setup_initiated",
                }
            ),
            ip_address=get_client_ip(request),
        )

        return Response(
            {
                "secret": secret,
                "otp_uri": otp_uri,
            },
            status=status.HTTP_200_OK,
        )


class TOTPVerifySetupView(generics.GenericAPIView):
    """
    2FA 验证设置视图。

    POST /api/v2/auth/2fa/verify-setup/
    验证 TOTP 码，成功后启用 2FA。
    """

    serializer_class = TOTPVerifySetupSerializer
    permission_classes = [IsAuthenticated]

    def post(self, request):
        """验证 TOTP 码并启用 2FA。"""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = request.user
        totp_code = serializer.validated_data["totp_code"]

        if not user.totp_secret:
            return Response(
                {"detail": "请先初始化 2FA 设置"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        totp = pyotp.TOTP(user.totp_secret)
        if not totp.verify(totp_code):
            return Response(
                {"detail": "验证码无效"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user.totp_enabled = True
        user.save(update_fields=["totp_enabled"])

        # Audit log: 2FA successfully enabled.
        from accounts.audit import log_audit

        log_audit(
            user=user,
            action=AuditAction.UPDATE,
            resource_type=AuditResourceType.USER,
            resource_id=str(user.id),
            details=filter_sensitive_fields(
                {
                    "totp": "enabled",
                }
            ),
            ip_address=get_client_ip(request),
        )

        return Response({"detail": _("2FA 已启用")}, status=status.HTTP_200_OK)


class TOTPDisableView(generics.GenericAPIView):
    """
    2FA 禁用视图。

    POST /api/v2/auth/2fa/disable/
    验证密码后禁用 2FA。
    """

    serializer_class = TOTPDisableSerializer
    permission_classes = [IsAuthenticated]

    def post(self, request):
        """验证用户密码并禁用 2FA。"""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = request.user
        password = serializer.validated_data["password"]

        if not user.check_password(password):
            return Response(
                {"detail": "密码错误"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not user.totp_enabled:
            return Response(
                {"detail": "2FA 未启用"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user.totp_enabled = False
        user.totp_secret = None
        user.save(update_fields=["totp_enabled", "totp_secret"])

        # Audit log: 2FA disabled.
        from accounts.audit import log_audit

        log_audit(
            user=user,
            action=AuditAction.UPDATE,
            resource_type=AuditResourceType.USER,
            resource_id=str(user.id),
            details=filter_sensitive_fields(
                {
                    "totp": "disabled",
                }
            ),
            ip_address=get_client_ip(request),
        )

        return Response({"detail": _("2FA 已禁用")}, status=status.HTTP_200_OK)


class Login2FAView(generics.GenericAPIView):
    """
    登录第二步 2FA 验证视图。

    POST /api/v2/auth/login-2fa/
    用临时 Token 和 TOTP 码换取完整的 JWT Token。
    """

    serializer_class = Login2FASerializer
    permission_classes = [AllowAny]

    def post(self, request):
        """验证 temp_token 和 TOTP 码，签发完整 JWT。"""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        temp_token_str = serializer.validated_data["temp_token"]
        totp_code = serializer.validated_data["totp_code"]
        remember_me = serializer.validated_data.get("remember_me", False)

        from rest_framework_simplejwt.tokens import AccessToken

        try:
            temp_token = AccessToken(temp_token_str)
        except Exception:
            logger.warning("Login2FA: invalid temp token received", exc_info=True)
            return Response(
                {"detail": "临时 Token 无效"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if not temp_token.payload.get("is_2fa_temp"):
            return Response(
                {"detail": "临时 Token 类型不正确"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        user_id = temp_token.payload.get("user_id")
        if not user_id:
            return Response(
                {"detail": "临时 Token 缺少用户信息"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        try:
            user = User.objects.get(id=user_id, is_active=True)
        except User.DoesNotExist:
            return Response(
                {"detail": "用户不存在或已禁用"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if not user.totp_enabled or not user.totp_secret:
            return Response(
                {"detail": "2FA 未启用"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        totp = pyotp.TOTP(user.totp_secret)
        if not totp.verify(totp_code):
            return Response(
                {"detail": "验证码无效"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        refresh = RefreshToken.for_user(user)

        if remember_me:
            remember_days = getattr(settings, "GAF_REMEMBER_ME_DAYS", 30)
            refresh["remember_me"] = True
            refresh["exp"] = int(time.time()) + remember_days * 86400

        # Inject session_jti claim into access token (A5 — same as CustomTokenObtainPairSerializer)
        refresh_jti = str(refresh.payload.get("jti", ""))
        access_token = refresh.access_token
        if refresh_jti:
            access_token["session_jti"] = refresh_jti

        # Create UserSession record for device management (A5)
        self._create_user_session(request, user, refresh_jti, remember_me)

        # Audit log: 2FA login success.
        from accounts.audit import log_audit

        log_audit(
            user=user,
            action=AuditAction.LOGIN,
            resource_type=AuditResourceType.USER,
            resource_id=str(user.id),
            details=filter_sensitive_fields(
                {
                    "method": "2fa",
                    "remember_me": bool(remember_me),
                }
            ),
            ip_address=get_client_ip(request),
        )

        response = Response(
            {
                "access": str(access_token),
                "refresh": str(refresh),
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )
        # S6 延伸: refresh token 写入 httpOnly Cookie (XSS 防护)
        set_refresh_cookie(request, response, str(refresh), remember_me)
        return response

    @staticmethod
    def _create_user_session(request, user, refresh_jti, remember_me):
        """Create a UserSession record after 2FA login (mirrors CustomTokenObtainPairSerializer)."""
        if not refresh_jti:
            return

        from datetime import timedelta

        from django.utils.timezone import now

        from accounts.models import UserSession

        # Extract IP and User-Agent
        x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
        ip_address = x_forwarded_for.split(",")[0].strip() if x_forwarded_for else request.META.get("REMOTE_ADDR")

        user_agent = request.META.get("HTTP_USER_AGENT", "")
        device_name, device_type = CustomTokenObtainPairSerializer._parse_user_agent(user_agent)

        # Compute expiry
        if remember_me:
            remember_days = getattr(settings, "GAF_REMEMBER_ME_DAYS", 30)
            expires_at = now() + timedelta(days=remember_days)
        else:
            from rest_framework_simplejwt.settings import api_settings as jwt_settings

            expires_at = now() + jwt_settings.REFRESH_TOKEN_LIFETIME

        UserSession.objects.create(
            user=user,
            refresh_token_jti=refresh_jti,
            device_name=device_name,
            device_type=device_type,
            ip_address=ip_address,
            user_agent=user_agent,
            expires_at=expires_at,
        )


class PasswordResetRequestView(APIView):
    """
    密码重置请求视图。

    POST /api/v2/accounts/auth/password-reset/
    入参: { "email": "user@example.com" }
    生成重置 Token（有效 1 小时），开发模式下直接返回 Token。
    """

    permission_classes = [AllowAny]

    @extend_schema(
        request=PasswordResetRequestSerializer,
        responses={200: OpenApiTypes.OBJECT},
        description="Send a password-reset link to the given email (always returns 200).",
    )
    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data["email"]
        user = User.objects.filter(email=email).first()

        token = secrets.token_urlsafe(32)
        # Only cache the reset token when the email matches a real user;
        # otherwise still return 200 to avoid disclosing which emails exist.
        if user is not None:
            cache.set(f"pwd_reset_{token}", user.id, timeout=3600)
            # Audit log: password reset request — email is PII, omit from details.
            from accounts.audit import log_audit

            log_audit(
                user=user,
                action=AuditAction.UPDATE,
                resource_type=AuditResourceType.USER,
                resource_id=str(user.id),
                details=filter_sensitive_fields(
                    {
                        "action": "password_reset_request",
                        "matched": True,
                    },
                    extra_sensitive={"email"},
                ),
                ip_address=get_client_ip(request),
            )
            if settings.DEBUG:
                return Response(
                    {
                        "detail": "重置链接已发送到您的邮箱",
                        "reset_token": token,
                        "reset_url": f"/reset-password?token={token}",
                    },
                    status=status.HTTP_200_OK,
                )

        if settings.DEBUG:
            return Response(
                {
                    "detail": "重置链接已发送到您的邮箱",
                },
                status=status.HTTP_200_OK,
            )

        return Response({"detail": _("重置链接已发送到您的邮箱")}, status=status.HTTP_200_OK)


class PasswordResetConfirmView(APIView):
    """
    密码重置确认视图。

    POST /api/v2/accounts/auth/password-reset/confirm/
    入参: { "token": "...", "new_password": "...", "confirm_password": "..." }
    验证 Token 并更新密码。
    """

    permission_classes = [AllowAny]

    @extend_schema(
        request=PasswordResetConfirmSerializer,
        responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT},
        description="Verify reset token and set the new password.",
    )
    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        token = serializer.validated_data["token"]
        user_id = cache.get(f"pwd_reset_{token}")

        if not user_id:
            return Response(
                {"detail": "重置链接已失效，请重新请求"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return Response(
                {"detail": "用户不存在"},
                status=status.HTTP_404_NOT_FOUND,
            )

        user.set_password(serializer.validated_data["new_password"])
        user.must_change_password = False
        user.save(update_fields=["password", "must_change_password"])

        cache.delete(f"pwd_reset_{token}")

        # Audit log: password reset confirm — never log new_password.
        from accounts.audit import log_audit

        log_audit(
            user=user,
            action=AuditAction.UPDATE,
            resource_type=AuditResourceType.USER,
            resource_id=str(user.id),
            details=filter_sensitive_fields(
                {
                    "action": "password_reset_confirm",
                    "must_change_password": user.must_change_password,
                }
            ),
            ip_address=get_client_ip(request),
        )

        return Response({"detail": _("密码重置成功")}, status=status.HTTP_200_OK)


class ChangePasswordView(generics.UpdateAPIView):
    """修改密码视图，验证旧密码后设置新密码。"""

    serializer_class = ChangePasswordSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        """返回当前请求用户。"""
        return self.request.user

    def update(self, request, *args, **kwargs):
        """验证并更新用户密码。"""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        # spec-58-A (TD-296): wrap password update + audit log in a
        # transaction so an audit-log failure cannot leave a password
        # change without an audit trail.
        with transaction.atomic():
            user.set_password(serializer.validated_data["new_password"])
            user.must_change_password = False
            user.save()
            # Audit log: password change — never log raw password values.
            from accounts.audit import log_audit

            log_audit(
                user=user,
                action=AuditAction.UPDATE,
                resource_type=AuditResourceType.USER,
                resource_id=str(user.id),
                details=filter_sensitive_fields(
                    {
                        "field": "password",
                        "must_change_password": user.must_change_password,
                    }
                ),
                ip_address=get_client_ip(request),
            )
        return Response({"detail": _("密码修改成功")}, status=status.HTTP_200_OK)
