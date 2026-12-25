"""accounts 视图包:按域拆成 auth / accounts / ops / audit,此处统一重导出。

对外公开名与拆分前的 `accounts.views` 完全一致,`urls.py` 等导入方无需改动。
"""

from .accounts import (
    CheckAdminView,
    CreateAdminView,
    GameAccountGroupViewSet,
    GameAccountRotationViewSet,
    GameAccountViewSet,
    InitStatusView,
    MeView,
    RegisterView,
    SetupView,
    UserViewSet,
)
from .audit import (
    AuditLogViewSet,
    LoginHistoryViewSet,
    UserSessionViewSet,
)
from .auth import (
    REFRESH_COOKIE_NAME,
    ChangePasswordView,
    CustomTokenBlacklistView,
    CustomTokenObtainPairView,
    CustomTokenRefreshView,
    Login2FAView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    TOTPDisableView,
    TOTPSetupView,
    TOTPVerifySetupView,
    WorkerTokenViewSet,
    _refresh_cookie_max_age,
    clear_refresh_cookie,
    get_refresh_cookie,
    set_refresh_cookie,
)
from .ops import (
    DeviceScanView,
    EnvCheckView,
    ExamplePacksView,
    ImportExamplePacksView,
    SystemHealthView,
)

__all__ = [
    "AuditLogViewSet",
    "ChangePasswordView",
    "CheckAdminView",
    "CreateAdminView",
    "CustomTokenBlacklistView",
    "CustomTokenObtainPairView",
    "CustomTokenRefreshView",
    "DeviceScanView",
    "EnvCheckView",
    "ExamplePacksView",
    "GameAccountGroupViewSet",
    "GameAccountRotationViewSet",
    "GameAccountViewSet",
    "ImportExamplePacksView",
    "InitStatusView",
    "Login2FAView",
    "LoginHistoryViewSet",
    "MeView",
    "PasswordResetConfirmView",
    "PasswordResetRequestView",
    "REFRESH_COOKIE_NAME",
    "RegisterView",
    "SetupView",
    "SystemHealthView",
    "TOTPDisableView",
    "TOTPSetupView",
    "TOTPVerifySetupView",
    "UserSessionViewSet",
    "UserViewSet",
    "WorkerTokenViewSet",
    "_refresh_cookie_max_age",
    "clear_refresh_cookie",
    "get_refresh_cookie",
    "set_refresh_cookie",
]
