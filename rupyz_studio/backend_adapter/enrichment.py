"""
backend_adapter.enrichment
==========================
Wrapper over ``agents.enrichment_agent.enrich_company`` and the pipeline's own
async fan-out.

Two execution shapes are offered, matching the "Run in Parallel" checkbox:

* **Sequential** — calls ``enrich_company`` once per company so progress can be
  reported per record and a cancel takes effect immediately.
* **Parallel** — delegates to ``pipeline._enrich_async``, the backend's own
  semaphore-bounded fan-out, so concurrency behaviour is identical to a CLI run.

Neither path re-implements enrichment or scoring; both call the same agent.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Callable, Sequence

from backend_adapter import loader
from utils.errors import RunCancelledError, summarise

logger = logging.getLogger("rupyz_studio.adapter.enrichment")

ProgressCallback = Callable[[int, int, str], None]


def enrich_sequential(
    companies: Sequence[dict[str, Any]],
    *,
    serp_api_key: str | None = None,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[dict[str, Any]]:
    """
    Enrich companies one at a time using the backend agent.

    A company whose enrichment fails is kept in its unenriched form — the same
    fallback ``pipeline._enrich_async`` applies — so one bad website never
    costs the whole run.

    Parameters
    ----------
    companies : Sequence[dict[str, Any]]
        Discovery output.
    serp_api_key : str | None
        Forwarded to the agent.
    on_progress : ProgressCallback | None
        Called as ``(done, total, company_name)``.
    cancel_event : threading.Event | None
        Checked between companies.

    Returns
    -------
    list[dict[str, Any]]
        Enriched company dicts, in input order.
    """
    enrich_company = loader.attr("agents.enrichment_agent", "enrich_company")
    total = len(companies)
    results: list[dict[str, Any]] = []

    for index, company in enumerate(companies, start=1):
        if cancel_event is not None and cancel_event.is_set():
            logger.warning("Enrichment cancelled after %d/%d companies", index - 1, total)
            raise RunCancelledError("Enrichment cancelled")

        name = str(company.get("company_name") or "Unknown")
        try:
            results.append(enrich_company(company, serp_api_key))
        except Exception as exc:  # noqa: BLE001 - mirrors the backend's own tolerance
            logger.warning("Enrichment failed for %s: %s", name, summarise(exc))
            results.append(dict(company))

        if on_progress is not None:
            try:
                on_progress(index, total, name)
            except Exception:  # noqa: BLE001
                pass

    return results


def enrich_parallel(
    companies: Sequence[dict[str, Any]],
    *,
    serp_api_key: str | None = None,
    concurrency: int = 5,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[dict[str, Any]]:
    """
    Enrich companies concurrently via the pipeline's own ``_enrich_async``.

    The coroutine is executed on a dedicated thread with its own event loop,
    because Streamlit's script thread may already own one.

    Parameters
    ----------
    companies : Sequence[dict[str, Any]]
        Discovery output.
    serp_api_key : str | None
        Forwarded to the backend fan-out.
    concurrency : int
        Maximum simultaneous enrichment workers.
    on_progress : ProgressCallback | None
        Called as ``(done, total, detail)``; driven by the agent's log lines.
    cancel_event : threading.Event | None
        Polled while waiting; a set flag raises :class:`RunCancelledError`.

    Returns
    -------
    list[dict[str, Any]]
        Enriched company dicts.
    """
    enrich_async = loader.attr("pipeline", "_enrich_async")
    total = len(companies)
    box: dict[str, Any] = {}
    counter = {"done": 0}

    class _Tap(logging.Handler):
        """Count the agent's per-company completion lines."""

        def emit(self, record: logging.LogRecord) -> None:  # noqa: D102
            if not record.name.endswith("enrichment_agent"):
                return
            message = record.getMessage()
            if "scored →" not in message and "Enriching:" not in message:
                return
            if "scored →" in message:
                counter["done"] = min(total, counter["done"] + 1)
                if on_progress is not None:
                    try:
                        on_progress(counter["done"], total, message.split(" scored")[0])
                    except Exception:  # noqa: BLE001
                        pass

    tap = _Tap(level=logging.INFO)
    logging.getLogger().addHandler(tap)

    def _worker() -> None:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            box["result"] = loop.run_until_complete(
                enrich_async(list(companies), serp_api_key or "", concurrency=concurrency)
            )
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc
        finally:
            try:
                loop.close()
            except Exception:  # noqa: BLE001
                pass

    thread = threading.Thread(target=_worker, name="rupyz-enrichment", daemon=True)
    thread.start()
    try:
        while thread.is_alive():
            thread.join(timeout=0.4)
            if cancel_event is not None and cancel_event.is_set():
                logger.warning("Enrichment cancelled by operator")
                raise RunCancelledError("Enrichment cancelled")
    finally:
        logging.getLogger().removeHandler(tap)

    if "error" in box:
        raise box["error"]
    return list(box.get("result") or [])


def enrich(
    companies: Sequence[dict[str, Any]],
    *,
    parallel: bool = True,
    serp_api_key: str | None = None,
    concurrency: int = 5,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[dict[str, Any]]:
    """Dispatch to :func:`enrich_parallel` or :func:`enrich_sequential`."""
    if parallel and len(companies) > 1:
        return enrich_parallel(
            companies, serp_api_key=serp_api_key, concurrency=concurrency,
            on_progress=on_progress, cancel_event=cancel_event,
        )
    return enrich_sequential(
        companies, serp_api_key=serp_api_key,
        on_progress=on_progress, cancel_event=cancel_event,
    )


def sort_by_score(companies: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rank companies by ``total_score`` descending, as the pipeline does."""
    return sorted(companies, key=lambda c: int(c.get("total_score") or 0), reverse=True)
