"""
backend_adapter.discovery
=========================
Thin wrapper over ``agents.discovery_agent.discover_lookalikes``.

The agent is synchronous and returns only when every SERP query has run, so it
cannot report progress or observe a cancel flag on its own.  Rather than
change it, this wrapper runs it on a worker thread and lets the caller watch
the *agent's own log records* for progress — the agent already logs
``"[i/n] Searching: …"`` for every query, which is a perfectly good progress
signal.

No query construction, scoring or deduplication happens here.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import Any, Callable

from backend_adapter import loader
from backend_adapter.config_bridge import get_discovery_settings
from utils.errors import RunCancelledError

logger = logging.getLogger("rupyz_studio.adapter.discovery")

#: Matches the agent's own progress line, e.g. "[3/25] Searching: site:linkedin…"
_PROGRESS_PATTERN = re.compile(r"\[(\d+)/(\d+)\]\s*Searching:\s*(.*)")

ProgressCallback = Callable[[float, str], None]


class _ProgressTap(logging.Handler):
    """Translate the discovery agent's log lines into progress callbacks."""

    def __init__(self, on_progress: ProgressCallback):
        super().__init__(level=logging.INFO)
        self._on_progress = on_progress

    def emit(self, record: logging.LogRecord) -> None:  # noqa: D102
        if not record.name.endswith("discovery_agent"):
            return
        match = _PROGRESS_PATTERN.search(record.getMessage())
        if not match:
            return
        done, total = int(match.group(1)), max(1, int(match.group(2)))
        try:
            self._on_progress(done / total, f"Query {done} of {total}")
        except Exception:  # noqa: BLE001 - never let UI code break a run
            pass


def discover(
    icp_profile: dict[str, Any],
    *,
    max_results: int,
    serp_api_key: str | None = None,
    serp_results_per_query: int | None = None,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[dict[str, Any]]:
    """
    Run the backend discovery agent and return its company dicts unchanged.

    Parameters
    ----------
    icp_profile : dict[str, Any]
        ICP profile from :mod:`backend_adapter.icp`.
    max_results : int
        Passed straight through to the agent.
    serp_api_key : str | None
        Explicit key; the agent falls back to ``SERP_API_KEY`` when omitted.
    serp_results_per_query : int | None
        Defaults to the backend's own ``discovery.serp_results_per_query``.
    on_progress : ProgressCallback | None
        Called with ``(fraction, detail)`` as the agent works through queries.
    cancel_event : threading.Event | None
        When set, the wrapper stops waiting and raises
        :class:`~utils.errors.RunCancelledError`.

    Returns
    -------
    list[dict[str, Any]]
        Company dicts produced by the agent.

    Raises
    ------
    RunCancelledError
        If *cancel_event* is set before the agent finishes.
    """
    discover_lookalikes = loader.attr("agents.discovery_agent", "discover_lookalikes")
    per_query = serp_results_per_query or get_discovery_settings().get(
        "serp_results_per_query", 10
    )

    tap: _ProgressTap | None = None
    if on_progress is not None:
        tap = _ProgressTap(on_progress)
        logging.getLogger().addHandler(tap)

    box: dict[str, Any] = {}

    def _worker() -> None:
        try:
            box["result"] = discover_lookalikes(
                icp_profile,
                max_results=max_results,
                serp_api_key=serp_api_key,
                serp_results_per_query=per_query,
            )
        except BaseException as exc:  # noqa: BLE001 - re-raised on the caller thread
            box["error"] = exc

    thread = threading.Thread(target=_worker, name="rupyz-discovery", daemon=True)
    thread.start()
    try:
        while thread.is_alive():
            thread.join(timeout=0.4)
            if cancel_event is not None and cancel_event.is_set():
                logger.warning("Discovery cancelled by operator; abandoning worker thread")
                raise RunCancelledError("Discovery cancelled")
    finally:
        if tap is not None:
            logging.getLogger().removeHandler(tap)

    if "error" in box:
        raise box["error"]

    companies: list[dict[str, Any]] = box.get("result") or []
    logger.info("Discovery returned %d companies", len(companies))
    return companies


def estimate_query_count(icp_profile: dict[str, Any]) -> int:
    """
    Ask the agent's own query builder how many SERP calls a run will make.

    Used to warn about credit consumption *before* starting. Falls back to a
    conservative estimate when the private helper is unavailable.
    """
    try:
        build = loader.attr("agents.discovery_agent", "_build_queries")
        return len(build(icp_profile))
    except Exception:  # noqa: BLE001
        categories = len((icp_profile or {}).get("top_categories") or []) or 1
        pains = len((icp_profile or {}).get("common_pain_signals") or [])
        return min(categories, 5) * 5 + min(pains, 3)
