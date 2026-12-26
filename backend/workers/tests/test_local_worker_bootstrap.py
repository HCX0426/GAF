"""Local single-machine Worker bootstrap tests."""

import sys

import pytest
from django.test import TestCase

from workers import worker_runtime
from workers.apps import WorkersConfig
from workers.models import Worker

pytestmark = pytest.mark.integration


class TestEnsureLocalWorkerRecord(TestCase):
    def test_creates_one_local_worker_and_is_idempotent(self):
        assert Worker.objects.filter(is_local=True).count() == 0

        worker_runtime.ensure_local_worker_record()
        worker_runtime.ensure_local_worker_record()

        workers = list(Worker.objects.filter(is_local=True))
        assert len(workers) == 1
        assert workers[0].agent_id == 'agent-local'
        assert workers[0].hostname
        assert workers[0].status == Worker.Status.OFFLINE

    def test_keeps_existing_local_worker(self):
        existing = Worker.objects.create(
            agent_id='agent-existing',
            hostname='existing-host',
            status=Worker.Status.ONLINE,
            is_local=True,
        )

        worker_runtime.ensure_local_worker_record()

        existing.refresh_from_db()
        assert existing.status == Worker.Status.ONLINE
        assert Worker.objects.filter(is_local=True).count() == 1


def test_daphne_ready_bootstraps_before_heartbeat(monkeypatch):
    events = []
    monkeypatch.setattr(sys, 'argv', ['daphne', 'config.asgi:application'])
    monkeypatch.setattr(
        worker_runtime,
        'ensure_local_worker_record',
        lambda: events.append('local-worker'),
    )
    monkeypatch.setattr(
        worker_runtime,
        'start_heartbeat_loop',
        lambda: events.append('heartbeat'),
    )

    WorkersConfig.ready(None)

    assert events == ['local-worker', 'heartbeat']
