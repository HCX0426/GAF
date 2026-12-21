from django.urls import include, path
from rest_framework.routers import DefaultRouter

from debug.views import CrashReportViewSet, DebugLogArchiveViewSet, LLMAnalysisResultViewSet

router = DefaultRouter()
router.register(r'crash-reports', CrashReportViewSet, basename='crash-report')
router.register(r'debug-logs', DebugLogArchiveViewSet, basename='debug-log')
router.register(r'analysis-results', LLMAnalysisResultViewSet, basename='analysis-result')

urlpatterns = [
    path('', include(router.urls)),
]
