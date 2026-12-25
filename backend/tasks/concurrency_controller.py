"""Per-agent concurrency limiter for task dispatch.

✅ Status: wired into ``dispatch_task`` (acquire on dispatch) and
``WorkerConsumer`` (release on task.completed / task.failed) plus the
force-terminate paths in ``tasks/services.py`` (cancel / execution /
heartbeat timeouts). Per-agent and global concurrency caps are now
enforced end-to-end.

Design
------
The controller tracks in-flight tasks per agent in process memory: a
thread-safe ``dict`` ``{ agent_id: { task_id, ... } }`` guarded by a
single ``threading.Lock``. GAF runs as a single-machine process, so no
external shared store is needed.

Two caps are enforced:
- ``max_tasks_per_agent`` (default 3): per-agent concurrent task limit.
- ``max_total_tasks`` (default 20): global concurrency cap across all
  agents.

``can_assign(agent_id)`` returns True only when BOTH caps have room.
``assign`` / ``release`` update the underlying backend atomically.

Usage
-----
::

    from tasks.concurrency_controller import get_default_controller

    controller = get_default_controller()
    if controller.can_assign(agent.agent_id):
        controller.assign(agent.agent_id, str(execution.id))
        try:
            ...  # dispatch + run task
        finally:
            controller.release(agent.agent_id, str(execution.id))
    else:
        # Agent at capacity — retry later or pick another agent.
        ...
"""

from __future__ import annotations

import threading


class ConcurrencyController:
    """Thread-safe per-agent + global concurrency limiter.

    Args:
        max_tasks_per_agent: Maximum concurrent in-flight tasks per agent.
            Default 3 (matches ``concurrency-design.md`` §2.3).
        max_total_tasks: Global cap across all agents. Default 20.
            Set to a very large value (e.g. ``float('inf')``) to disable
            the global cap and only enforce the per-agent cap.
    """

    def __init__(
        self,
        max_tasks_per_agent: int = 3,
        max_total_tasks: int = 20,
    ):
        if max_tasks_per_agent < 0:
            raise ValueError(
                f"max_tasks_per_agent must be >= 0, got {max_tasks_per_agent}",
            )
        if isinstance(max_total_tasks, int) and max_total_tasks < 0:
            raise ValueError(
                f"max_total_tasks must be >= 0, got {max_total_tasks}",
            )
        self._max_per_agent = int(max_tasks_per_agent)
        self._max_total = max_total_tasks
        self._agent_tasks: dict[str, set[str]] = {}
        self._lock = threading.Lock()

    # ── Public properties ──────────────────────────────────────
    @property
    def max_tasks_per_agent(self) -> int:
        """Per-agent concurrency cap."""
        return self._max_per_agent

    @property
    def max_total_tasks(self) -> int:
        """Global concurrency cap (int or float('inf'))."""
        return self._max_total

    @property
    def total_in_flight(self) -> int:
        """Current total in-flight task count (across all agents)."""
        with self._lock:
            return sum(len(tasks) for tasks in self._agent_tasks.values())

    # ── Public API ─────────────────────────────────────────────
    def can_assign(self, agent_id: str) -> bool:
        """Check whether a new task can be assigned to ``agent_id``.

        Returns True only when:
        - The global in-flight count is below ``max_total_tasks``.
        - The per-agent in-flight count is below ``max_tasks_per_agent``.

        Args:
            agent_id: Agent identifier (typically ``Agent.agent_id``).

        Returns:
            True if a task can be assigned without exceeding either cap.
        """
        if not agent_id:
            return False
        with self._lock:
            total = sum(len(tasks) for tasks in self._agent_tasks.values())
            if total >= self._max_total:
                return False
            agent_count = len(self._agent_tasks.get(agent_id, ()))
            return not agent_count >= self._max_per_agent

    def assign(self, agent_id: str, task_id: str) -> None:
        """Record that ``task_id`` has been assigned to ``agent_id``.

        Does NOT re-check the caps — callers should ``can_assign`` first.
        Idempotent: assigning the same (agent_id, task_id) pair twice is
        a no-op (the task_id set deduplicates).

        Args:
            agent_id: Agent identifier.
            task_id: Task execution identifier (typically str(execution.id)).
        """
        if not agent_id or not task_id:
            return
        with self._lock:
            tasks = self._agent_tasks.setdefault(agent_id, set())
            tasks.add(task_id)

    def release(self, agent_id: str, task_id: str) -> None:
        """Record that ``task_id`` on ``agent_id`` has completed.

        Safe to call even if the (agent_id, task_id) pair was never
        ``assign``-ed — discards silently.

        Args:
            agent_id: Agent identifier.
            task_id: Task execution identifier.
        """
        if not agent_id or not task_id:
            return
        with self._lock:
            tasks = self._agent_tasks.get(agent_id)
            if not tasks:
                return
            tasks.discard(task_id)
            # Clean up empty sets so total_in_flight stays accurate and
            # the dict doesn't grow unboundedly across agent churn.
            if not tasks:
                del self._agent_tasks[agent_id]

    def get_agent_load(self, agent_id: str) -> int:
        """Return the current in-flight task count for ``agent_id``.

        Args:
            agent_id: Agent identifier.

        Returns:
            Number of tasks currently assigned to this agent (0 if none).
        """
        if not agent_id:
            return 0
        with self._lock:
            return len(self._agent_tasks.get(agent_id, ()))

    def reset(self) -> None:
        """Clear all in-flight tracking (mainly for tests).

        Production code should NOT call this — it loses track of
        in-flight tasks and could cause cap overruns.
        """
        with self._lock:
            self._agent_tasks.clear()


# ── Module-level singleton ─────────────────────────────────────────
_default_controller: ConcurrencyController | None = None


def get_default_controller() -> ConcurrencyController:
    """Return the process-local default :class:`ConcurrencyController`.

    Lazily instantiated on first call. Tests that need a clean slate should call
    ``controller.reset()`` in ``setUp`` rather than replacing the
    singleton (so production code paths see the same instance).

    Returns:
        The process-local :class:`ConcurrencyController`.
    """
    global _default_controller
    if _default_controller is None:
        _default_controller = ConcurrencyController()
    return _default_controller


def configure_default_controller(controller: ConcurrencyController | None) -> None:
    """Replace the singleton (mainly for tests / startup wiring).

    Args:
        controller: The new controller, or ``None`` to force lazy
            re-initialization on the next ``get_default_controller`` call.
    """
    global _default_controller
    _default_controller = controller
