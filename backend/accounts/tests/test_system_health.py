"""System health endpoint checks."""

from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.integration

HEALTH_URL = "/api/v2/accounts/init/health/"


@pytest.mark.django_db
def test_eager_mode_reports_pass_without_inspecting_workers(user):
    client = APIClient()
    client.force_authenticate(user=user)

    with patch("celery.app.control.Control.inspect") as inspect_workers:
        response = client.get(HEALTH_URL)

    assert response.status_code == 200
    assert response.json()["celery"] == "pass"
    assert response.json()["celery_message"] == "进程内 eager 模式（无需独立 Worker）"
    inspect_workers.assert_not_called()
