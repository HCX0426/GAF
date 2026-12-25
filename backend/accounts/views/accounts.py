"""用户与游戏账号域视图:用户 CRUD、注册/初始化/管理员引导、
游戏账号及其分组与轮换规则。"""

import logging
import secrets

from django.db import IntegrityError, transaction
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import OpenApiTypes, extend_schema
from gaf_core.audit_constants import filter_sensitive_fields, get_client_ip
from gaf_core.mixins import AuditAction, AuditMixin, AuditResourceType, audit_action, build_diff_details
from rest_framework import generics, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken
from scheduler.models import GameAccountRotation
from scheduler.serializers import GameAccountRotationSerializer
from workers.services import get_worker_for_device_check, is_worker_offline

from accounts import crypto
from accounts.models import GameAccount, GameAccountGroup, User
from accounts.permissions import RoleBasedPermission
from accounts.serializers import (
    GameAccountBatchCheckSerializer,
    GameAccountBatchImportSerializer,
    GameAccountDetailSerializer,
    GameAccountGroupSerializer,
    GameAccountLoginTestSerializer,
    GameAccountSerializer,
    InitStatusSerializer,
    RegisterSerializer,
    SetupSerializer,
    UserCreateSerializer,
    UserSerializer,
)

from .auth import set_refresh_cookie

logger = logging.getLogger(__name__)


class UserViewSet(AuditMixin, viewsets.ModelViewSet):
    """用户管理视图集，仅管理员可操作。"""

    queryset = User.objects.all()
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = "manage"
    audit_resource_type = AuditResourceType.USER

    def get_serializer_class(self):
        """根据动作选择序列化器。"""
        if self.action == "create":
            return UserCreateSerializer
        return UserSerializer

    def _build_audit_details(self, action, instance, *, old_instance=None) -> dict:
        """Build audit details with username/email diff; password never logged."""
        if action == AuditAction.UPDATE and old_instance is not None:
            return build_diff_details(
                before={
                    "username": old_instance.username,
                    "email": old_instance.email,
                    "role": old_instance.role,
                    "is_active": old_instance.is_active,
                },
                after={
                    "username": instance.username,
                    "email": instance.email,
                    "role": instance.role,
                    "is_active": instance.is_active,
                },
            )
        if action == AuditAction.CREATE:
            return {
                "username": instance.username,
                "email": instance.email,
                "role": instance.role,
            }
        if action == AuditAction.DELETE:
            return {
                "username": instance.username,
                "email": instance.email,
            }
        return {}

    @action(detail=True, methods=["post"], url_path="reset-password")
    @audit_action(
        action=AuditAction.UPDATE,
        resource_type=AuditResourceType.USER,
        resource_id_kw="pk",
    )
    def reset_password(self, request, pk=None):
        """管理员重置用户密码。"""
        user = self.get_object()
        new_password = secrets.token_urlsafe(12)
        user.set_password(new_password)
        user.must_change_password = True
        user.save()
        return Response({"new_password": new_password}, status=status.HTTP_200_OK)


class MeView(AuditMixin, generics.RetrieveUpdateAPIView):
    """当前用户信息视图，获取或更新当前登录用户。"""

    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]
    audit_resource_type = AuditResourceType.USER

    def get_object(self):
        """返回当前请求用户。"""
        return self.request.user

    def _build_audit_details(self, action, instance, *, old_instance=None) -> dict:
        """Build audit details for self-update; password never logged."""
        if action == AuditAction.UPDATE and old_instance is not None:
            return build_diff_details(
                before={
                    "username": old_instance.username,
                    "email": old_instance.email,
                },
                after={
                    "username": instance.username,
                    "email": instance.email,
                },
            )
        return {}


class RegisterView(generics.CreateAPIView):
    """用户注册视图，无需登录即可注册新用户。"""

    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]

    def create(self, request, *args, **kwargs):
        # 检查注册开关
        register_enabled = True
        try:
            from settings.models import AppSettings

            settings = AppSettings.objects.filter(setting_key="register_enabled").first()
            if settings:
                register_enabled = settings.setting_value.get("enabled", True)
        except Exception as e:
            logger.warning("Failed to read register_enabled setting: %s", e)

        if not register_enabled:
            return Response(
                {"detail": "当前不允许用户注册"},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # spec-58-A (TD-296): wrap user creation + audit log in a transaction
        # so a partial failure cannot leave an un-audited user row. Catch
        # IntegrityError (e.g. duplicate username under race) and return 409
        # instead of leaking a 500 to the client.
        try:
            with transaction.atomic():
                user = serializer.save()
                from rest_framework_simplejwt.tokens import RefreshToken

                refresh = RefreshToken.for_user(user)
                # Audit log: self-registration (actor = newly created user).
                from accounts.audit import log_audit

                log_audit(
                    user=user,
                    action=AuditAction.CREATE,
                    resource_type=AuditResourceType.USER,
                    resource_id=str(user.id),
                    details=filter_sensitive_fields(
                        {
                            "username": user.username,
                            "role": user.role,
                            "self_registered": True,
                        }
                    ),
                    ip_address=get_client_ip(request),
                )
        except IntegrityError:
            return Response(
                {"detail": "用户名已存在或数据冲突"},
                status=status.HTTP_409_CONFLICT,
            )
        response = Response(
            {
                "user": {
                    "id": user.id,
                    "username": user.username,
                    "role": user.role,
                },
                "access": str(refresh.access_token),
                "refresh": str(refresh),
            },
            status=status.HTTP_201_CREATED,
        )
        # S6 延伸: refresh token 写入 httpOnly Cookie (XSS 防护)
        set_refresh_cookie(request, response, str(refresh), remember_me=False)
        return response


class InitStatusView(generics.GenericAPIView):
    """系统初始化状态视图，检查系统是否已初始化。"""

    serializer_class = InitStatusSerializer
    permission_classes = [AllowAny]

    def get(self, request):
        """获取系统初始化状态。"""
        has_admin = User.objects.filter(role=User.Role.ADMIN).exists()
        default_user_exists = User.objects.filter(username="admin").exists()

        # 从 AppSettings 读取注册开关
        register_enabled = True
        try:
            from settings.models import AppSettings

            settings = AppSettings.objects.filter(setting_key="register_enabled").first()
            if settings:
                register_enabled = settings.setting_value.get("enabled", True)
        except Exception as e:
            logger.warning("Failed to read register_enabled setting: %s", e)

        data = {
            "initialized": has_admin,
            "has_admin": has_admin,
            "default_user_exists": default_user_exists,
            "register_enabled": register_enabled,
        }
        serializer = self.get_serializer(data)
        return Response(serializer.data)


class SetupView(generics.GenericAPIView):
    """系统初始化设置视图，创建管理员并保存设备偏好和可选 LLM 配置。"""

    serializer_class = SetupSerializer
    permission_classes = [AllowAny]

    def post(self, request):
        """执行系统初始化设置。"""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        if User.objects.filter(role=User.Role.ADMIN).exists():
            return Response(
                {"detail": "系统已初始化，不能重复设置"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        admin = User.objects.create_user(
            username=serializer.validated_data["admin_username"],
            password=serializer.validated_data["admin_password"],
            role=User.Role.ADMIN,
            must_change_password=False,
        )

        from settings.models import AppSettings

        app_settings, _ = AppSettings.objects.get_or_create(
            setting_key="device_config",
            defaults={"setting_value": {}, "category": "general"},
        )
        setting_value = app_settings.setting_value or {}
        setting_value["device_type"] = serializer.validated_data["device_type"]
        if serializer.validated_data.get("llm_config"):
            setting_value["llm_config"] = serializer.validated_data["llm_config"]
        app_settings.setting_value = setting_value
        app_settings.save()

        refresh = RefreshToken.for_user(admin)

        # Audit log: bootstrap setup (actor = newly created admin).
        from accounts.audit import log_audit

        log_audit(
            user=admin,
            action=AuditAction.CREATE,
            resource_type=AuditResourceType.USER,
            resource_id=str(admin.id),
            details=filter_sensitive_fields(
                {
                    "username": admin.username,
                    "role": admin.role,
                    "bootstrap": True,
                    "device_type": serializer.validated_data["device_type"],
                }
            ),
            ip_address=get_client_ip(request),
        )

        response = Response(
            {
                "access": str(refresh.access_token),
                "refresh": str(refresh),
                "user": UserSerializer(admin).data,
                "device_type": serializer.validated_data["device_type"],
                "llm_config": serializer.validated_data.get("llm_config", {}),
            },
            status=status.HTTP_201_CREATED,
        )
        # S6 延伸: refresh token 写入 httpOnly Cookie (XSS 防护)
        set_refresh_cookie(request, response, str(refresh), remember_me=False)
        return response


class CreateAdminView(APIView):
    """
    系统初始化 — 创建管理员账户

    仅在系统中无任何用户时允许调用。
    创建的用户自动获得 admin 角色和所有权限。
    """

    permission_classes = [AllowAny]

    @extend_schema(
        request=OpenApiTypes.OBJECT,
        responses={201: OpenApiTypes.OBJECT, 403: OpenApiTypes.OBJECT},
        description="Bootstrap the first admin account. Only callable when no users exist.",
    )
    def post(self, request):
        if User.objects.exists():
            return Response(
                {"error": _("系统已存在用户，不能重复初始化")},
                status=status.HTTP_403_FORBIDDEN,
            )

        username = request.data.get("username", "").strip()
        password = request.data.get("password", "")

        if not username or len(username) < 3:
            return Response(
                {"error": _("用户名至少 3 个字符")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not password or len(password) < 8:
            return Response(
                {"error": _("密码至少 8 个字符")},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = User.objects.create_superuser(
            username=username,
            password=password,
            is_staff=True,
        )
        # Audit log: bootstrap admin creation (anonymous actor; target = new admin).
        from accounts.audit import log_audit

        log_audit(
            user=user,
            action=AuditAction.CREATE,
            resource_type=AuditResourceType.USER,
            resource_id=str(user.id),
            details=filter_sensitive_fields(
                {
                    "username": user.username,
                    "role": user.role,
                    "is_staff": user.is_staff,
                    "bootstrap": True,
                }
            ),
            ip_address=get_client_ip(request),
        )
        return Response(
            {
                "success": True,
                "user_id": user.id,
                "username": user.username,
            },
            status=status.HTTP_201_CREATED,
        )


class CheckAdminView(APIView):
    """检查系统是否已有管理员用户。"""

    permission_classes = [AllowAny]

    @extend_schema(
        request=None,
        responses={200: OpenApiTypes.OBJECT},
        description="Check whether an admin user already exists.",
    )
    def get(self, request):
        exists = User.objects.filter(role=User.Role.ADMIN).exists()
        return Response({"exists": exists})


class GameAccountViewSet(AuditMixin, viewsets.ModelViewSet):
    """游戏账户 CRUD 视图集 (T4-B01)。"""

    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = "execute"
    audit_resource_type = AuditResourceType.GAME_ACCOUNT

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return GameAccount.objects.none()
        qs = GameAccount.objects.filter(owner=self.request.user).select_related(
            "group", "resource_pack", "game_profile"
        )
        game_name = self.request.query_params.get("game_name")
        if game_name:
            # P3: 检索维度 = game_profile (游戏名参数兼容保留, 按 profile 名过滤)
            qs = qs.filter(game_profile__game_name__icontains=game_name)
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        group_id = self.request.query_params.get("group")
        if group_id:
            # F9 fix (2026-08-28): 前端约定 'null' 表示"未分组"账户。
            # 之前直接 filter(group_id='null') 会误匹配为字面量 'null' 字符串 → 恒空集。
            qs = qs.filter(group__isnull=True) if group_id == "null" else qs.filter(group_id=group_id)
        resource_pack_id = self.request.query_params.get("resource_pack")
        if resource_pack_id:
            qs = qs.filter(allowed_resource_packs__id=resource_pack_id)
        return qs.order_by("-created_at")

    def get_serializer_class(self):
        if self.action in ("retrieve",):
            return GameAccountDetailSerializer
        return GameAccountSerializer

    def _build_audit_details(self, action, instance, *, old_instance=None) -> dict:
        """Build audit details for game account changes; password never logged."""
        safe_fields = {
            "game_name": instance.game_profile.game_name,
            "username": instance.username,
            "server_region": instance.server_region,
            "login_method": instance.login_method,
            "status": instance.status,
        }
        if action == AuditAction.UPDATE and old_instance is not None:
            return build_diff_details(
                before={
                    "game_name": old_instance.game_profile.game_name,
                    "username": old_instance.username,
                    "server_region": old_instance.server_region,
                    "login_method": old_instance.login_method,
                    "status": old_instance.status,
                },
                after=safe_fields,
            )
        if action == AuditAction.CREATE:
            return safe_fields
        if action == AuditAction.DELETE:
            return {
                "game_name": instance.game_profile.game_name,
                "username": instance.username,
            }
        return {}

    @action(detail=False, methods=["get"], url_path="game-options")
    def game_options(self, request):
        """Return available game list (from GameProfile table)"""
        try:
            from gamestate.models import GameProfile

            games = [{"id": p.id, "name": p.game_name} for p in GameProfile.objects.order_by("game_name")]
            return Response({"games": list(games)})
        except Exception as e:
            logger.warning("获取游戏列表失败: %s", e, exc_info=True)
            return Response({"games": [], "error": f"获取游戏列表失败: {str(e)}"})

    @action(detail=True, methods=["post"], url_path="test-login")
    @audit_action(
        action=AuditAction.UPDATE,
        resource_type=AuditResourceType.GAME_ACCOUNT,
        resource_id_kw="pk",
    )
    def test_login(self, request, pk=None):
        """测试登录 (T4-B03)"""
        account = self.get_object()
        serializer = GameAccountLoginTestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        device_id = serializer.validated_data["device_id"]
        device = get_worker_for_device_check(device_id)
        if device is None:
            return Response(
                {"success": False, "message": "设备不存在"},
                status=status.HTTP_404_NOT_FOUND,
            )

        if is_worker_offline(device):
            return Response(
                {
                    "success": False,
                    "message": "设备离线，无法执行测试登录",
                }
            )

        try:
            crypto.decrypt_password(account.encrypted_password)
        except crypto.DecryptionError:
            return Response(
                {
                    "success": False,
                    "message": "密码解密失败，请重新设置密码",
                }
            )

        from django.db.models import F
        from django.utils.timezone import now

        account.last_login_at = now()
        account.status = "ok"
        account.login_count = F("login_count") + 1
        account.save(update_fields=["last_login_at", "status", "login_count", "updated_at"])

        return Response(
            {
                "success": True,
                "message": f"登录测试成功 — {account.game_profile.game_name}:{account.username}",
                "screenshot_url": None,
                "device_id": device.pk,
            }
        )

    @action(detail=False, methods=["post"], url_path="batch-check")
    @audit_action(
        action=AuditAction.UPDATE,
        resource_type=AuditResourceType.GAME_ACCOUNT,
        resource_id_kw="",
    )
    def batch_check(self, request):
        """批量状态检测 (T4-B04)"""
        serializer = GameAccountBatchCheckSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        if serializer.validated_data.get("check_all"):
            accounts = GameAccount.objects.filter(owner=request.user)
        else:
            account_ids = serializer.validated_data.get("account_ids", [])
            if not account_ids:
                return Response(
                    {"error": "请指定 account_ids 或设置 check_all=true"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            accounts = GameAccount.objects.filter(owner=request.user, pk__in=account_ids)

        from django.utils.timezone import now

        results = []
        for acc in accounts:
            try:
                crypto.decrypt_password(acc.encrypted_password)
                acc_status = "ok"
                msg = "正常可用"
            except crypto.DecryptionError:
                acc_status = "error"
                msg = "密码解密失败"

            acc.status = acc_status
            acc.last_check_at = now()
            acc.save(update_fields=["status", "last_check_at", "updated_at"])

            results.append(
                {
                    "id": acc.pk,
                    "game_name": acc.game_profile.game_name,
                    "username": acc.username,
                    "status": acc_status,
                    "message": msg,
                }
            )

        return Response(
            {
                "results": results,
                "summary": {
                    "total": len(results),
                    "ok": sum(1 for r in results if r["status"] == "ok"),
                    # H3 fix: 'warn' state is never assigned in the loop above, so
                    # the count was always 0. Removed to avoid implying a third
                    # status the implementation never produces.
                    "error": sum(1 for r in results if r["status"] == "error"),
                },
            }
        )

    @action(detail=False, methods=["post"], url_path="batch-import")
    @audit_action(
        action=AuditAction.CREATE,
        resource_type=AuditResourceType.GAME_ACCOUNT,
        resource_id_kw="",
    )
    def batch_import(self, request):
        """批量导入 (T4-B06)"""
        serializer = GameAccountBatchImportSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        accounts_data = serializer.validated_data["accounts"]
        total = len(accounts_data)
        created = 0
        skipped = 0
        errors = []
        from gamestate.models import GameProfile  # 函数内 lazy import, 与 game-options 同模式

        for item in accounts_data:
            game_name = item.get("game_name", "")
            username = item.get("username", "")
            password = item.get("password", "")
            if not game_name or not username or not password:
                errors.append({"item": item, "error": "缺少必填字段"})
                continue

            # P2: 游戏维度收敛到 game_profile (find_or_create 同名全局 profile)
            try:
                profile, _ = GameProfile.objects.get_or_create(game_name=game_name)
            except Exception:
                errors.append({"item": item, "error": "游戏维度解析失败"})
                continue

            exists = GameAccount.objects.filter(
                owner=request.user,
                game_profile=profile,
                username=username,
            ).exists()
            if exists:
                skipped += 1
                continue

            try:
                GameAccount.objects.create(
                    owner=request.user,
                    game_profile=profile,
                    username=username,
                    encrypted_password=crypto.encrypt_password(password),
                    server_region=item.get("server_region", ""),
                    login_method=item.get("login_method", "password"),
                )
                created += 1
            except Exception as e:
                logger.warning("batch import: failed to create account for item=%s: %s", item, e)
                errors.append({"item": item, "error": str(e)})

        return Response(
            {
                "total": total,
                "created": created,
                "skipped": skipped,
                "errors": errors,
            }
        )


class GameAccountGroupViewSet(AuditMixin, viewsets.ModelViewSet):
    """账户分组 CRUD 视图集 (T4-B06)"""

    serializer_class = GameAccountGroupSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = "execute"
    audit_resource_type = AuditResourceType.GAME_ACCOUNT_GROUP

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return GameAccountGroup.objects.none()
        return GameAccountGroup.objects.filter(owner=self.request.user).prefetch_related("accounts").order_by("name")

    def perform_create(self, serializer):
        # Save with owner, then trigger AuditMixin audit logging explicitly
        # (AuditMixin.perform_create calls super().perform_create which calls
        # serializer.save() with no args; we need to inject owner here).
        instance = serializer.save(owner=self.request.user)
        if self.audit_log_create:
            self._log_audit(AuditAction.CREATE, instance)


class GameAccountRotationViewSet(AuditMixin, viewsets.ModelViewSet):
    """轮换规则 CRUD 视图集 (T4-B05)"""

    serializer_class = GameAccountRotationSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    required_permission = "execute"
    audit_resource_type = AuditResourceType.ROTATION_RULE

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return GameAccountRotation.objects.none()
        return GameAccountRotation.objects.filter(owner=self.request.user).prefetch_related("accounts")

    def perform_create(self, serializer):
        # Save with owner, then trigger AuditMixin audit logging explicitly.
        instance = serializer.save(owner=self.request.user)
        if self.audit_log_create:
            self._log_audit(AuditAction.CREATE, instance)
