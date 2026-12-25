import logging
import math
import os
import sys
import threading
import time

from django.apps import AppConfig

logger = logging.getLogger(__name__)

DEFAULT_RAG_WARMUP_DELAY_SECONDS = 10.0


def resolve_rag_warmup_delay() -> float:
    """Resolve the pre-warm delay without letting bad env input break startup."""
    raw = os.environ.get(
        "GAF_RAG_WARMUP_DELAY", str(DEFAULT_RAG_WARMUP_DELAY_SECONDS)
    )
    try:
        delay = float(raw)
        if not math.isfinite(delay) or delay < 0:
            raise ValueError
        return delay
    except ValueError:
        logger.warning(
            "Invalid GAF_RAG_WARMUP_DELAY=%r; falling back to %.0fs",
            raw,
            DEFAULT_RAG_WARMUP_DELAY_SECONDS,
        )
        return DEFAULT_RAG_WARMUP_DELAY_SECONDS


def should_skip_rag_warmup() -> bool:
    configured = os.environ.get("GAF_DISABLE_RAG_WARMUP")
    if configured is not None:
        return configured == "1"
    return "pytest" in sys.modules or any("pytest" in arg for arg in sys.argv)


class GafAiConfig(AppConfig):
    """AI app — LLM Router + RAG + LangGraph Agent.

    Renamed from ``ai`` to ``gaf_ai`` (TD-116) to eliminate the top-level
    package name collision with ``worker/src/ai/``. The ``db_table`` of each
    model is preserved with its original ``ai_*`` prefix so no DB schema
    migration is needed — only the ``app_label`` changes.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "gaf_ai"
    label = "gaf_ai"
    verbose_name = "GAF AI"

    def ready(self) -> None:
        """Startup-time background warmup of the RAG embedding model (TD-396).

        fastembed's first ONNX model load holds the GIL for tens of seconds.
        If a request or the first Beat ``auto_index_rag`` tick triggers it
        synchronously inside the daphne process, the whole event loop and
        every thread freeze (agent WebSocket drops, HTTP connections are
        refused). Loading it on a daemon thread right after startup — before
        the first tick (5 min) or any RAG-touching request — makes every
        later call hit the cached singleton. The shared lock in
        ``gaf_ai.rag.get_rag_retriever`` serializes an in-flight warmup with
        any early caller.

        Skipped in pytest processes (or when ``GAF_DISABLE_RAG_WARMUP=1``):
        every xdist worker would otherwise load its own copy of the ONNX model
        and contend for the GIL. RAG users still get the retriever lazily
        through ``get_rag_retriever()``.
        """
        if should_skip_rag_warmup():
            logger.debug("RAG warmup disabled in the current test/skip context")
            return

        delay = resolve_rag_warmup_delay()

        def _warmup() -> None:
            # ready() runs before Daphne starts listening. Give the event loop and
            # first screens a quiet window so loading the ONNX model does not hold
            # the GIL during startup; RAG still warms in the background for normal
            # use. The thread is a daemon, so a quick exit never waits for this sleep.
            if delay:
                logger.info("RAG warmup delayed for %.1fs", delay)
                time.sleep(delay)
            try:
                from gaf_ai.rag import warmup_rag_retriever
                warmup_rag_retriever()
                logger.info("RAG retriever warmed up (embedding model loaded)")
            except Exception:  # noqa: BLE001 — warmup must never break startup
                logger.warning("RAG warmup thread failed (will retry lazily)", exc_info=True)

        threading.Thread(target=_warmup, name="rag-warmup", daemon=True).start()
