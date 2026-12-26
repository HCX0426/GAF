"""Local Worker bootstrap and device heartbeat runtime.

Worker process supervision belongs to the external owner: ``gaf_daemon`` in
development and Electron in the packaged app. This module only provides the
local Worker identity required for loopback auth and the backend-owned device
heartbeat thread.
"""

import logging
import math
import os
import threading

logger = logging.getLogger(__name__)

_LOCAL_WORKER_AGENT_ID = "agent-local"
_heartbeat_thread = None
_heartbeat_stop_event = threading.Event()


def _read_non_negative_seconds(name, default):
    """Read a timeout from the environment without letting typos break startup."""
    raw = os.getenv(name, str(default))
    try:
        value = float(raw)
        if not math.isfinite(value) or value < 0:
            raise ValueError
        return value
    except ValueError:
        logger.warning(
            "Invalid %s=%r; falling back to %.1fs",
            name,
            raw,
            default,
        )
        return default


def ensure_local_worker_record() -> None:
    """Create the single-machine Worker identity used by localhost bypass.

    A fresh packaged install has no ``seed_data`` run, so without this row the
    WebSocket middleware rejects the packaged Worker even though both sides
    are on loopback. Existing local rows are left untouched.
    """
    try:
        import platform
        import socket

        from django.db import DatabaseError, IntegrityError

        from workers.models import Worker

        if Worker.objects.filter(is_local=True).exists():
            return

        hostname = socket.gethostname() or "localhost"
        try:
            Worker.objects.create(
                agent_id=_LOCAL_WORKER_AGENT_ID,
                hostname=hostname,
                os_info=f"{platform.system()} {platform.release()}".strip(),
                status=Worker.Status.OFFLINE,
                is_local=True,
            )
            logger.info(
                "Created local Worker record: agent_id=%s",
                _LOCAL_WORKER_AGENT_ID,
            )
        except IntegrityError:
            if not Worker.objects.filter(is_local=True).exists():
                raise
            logger.info("Local Worker record was created concurrently; reusing it")
    except DatabaseError as exc:
        logger.warning("Unable to ensure local Worker record: %s", exc)
    except Exception as exc:
        logger.warning("Unable to ensure local Worker record: %s", exc)


def _device_heartbeat_loop():
    """Background thread: check device status periodically and update DB silently.

    Interval is controlled by settings.GAF_HEARTBEAT_INTERVAL (default 30s).
    """
    from django.conf import settings as django_settings

    initial_delay = _read_non_negative_seconds("GAF_HEARTBEAT_INITIAL_DELAY", 5.0)
    interval = getattr(django_settings, "GAF_HEARTBEAT_INTERVAL", 30)
    logger.info(
        "Device heartbeat loop: starting in %.1fs (interval=%ds)",
        initial_delay,
        interval,
    )
    if initial_delay and _heartbeat_stop_event.wait(initial_delay):
        return

    from django.db import connection

    from workers.models import Device
    from workers.services.device_service import DeviceService

    try:
        health_service = DeviceService()
        logger.info("Device heartbeat loop: DeviceService created")
    except Exception as exc:
        logger.error("Device heartbeat loop: failed to create DeviceService: %s", exc)
        return

    while not _heartbeat_stop_event.is_set():
        try:
            if connection.connection is not None:
                connection.close_if_unusable_or_obsolete()

            for device in Device.objects.all():
                if _heartbeat_stop_event.is_set():
                    break
                try:
                    health_service.check_single_device_health(device)
                except Exception as exc:
                    logger.debug("Heartbeat error for device %s: %s", device.id, exc)
        except Exception as exc:
            logger.warning("Heartbeat loop error: %s", exc, exc_info=True)

        if _heartbeat_stop_event.wait(interval):
            break

    logger.info("Device heartbeat thread stopped")


def start_heartbeat_loop() -> None:
    """Start the device heartbeat background thread (idempotent)."""
    global _heartbeat_thread, _heartbeat_stop_event
    if _heartbeat_thread is None or not _heartbeat_thread.is_alive():
        _heartbeat_stop_event.clear()
        _heartbeat_thread = threading.Thread(target=_device_heartbeat_loop, daemon=True)
        _heartbeat_thread.start()
        logger.info("Device heartbeat background thread started")


def is_heartbeat_alive() -> bool:
    """Return True if the device heartbeat thread exists and is alive."""
    return _heartbeat_thread is not None and _heartbeat_thread.is_alive()


def is_heartbeat_started() -> bool:
    """Return True if the device heartbeat thread has been started."""
    return _heartbeat_thread is not None
