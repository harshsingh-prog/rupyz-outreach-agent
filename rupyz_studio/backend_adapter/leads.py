"""
backend_adapter.leads
=====================
Read/write access to the backend's lead database and outreach machinery.

Every function here calls an existing backend entry point:

* ``agents.engagement_agent.get_db_connection`` / ``get_lead`` / ``update_lead``
  / ``run_sequence`` / ``classify_reply``
* ``agents.handoff_agent.check_and_handoff`` / ``scan_and_handoff_all``
* ``agents.personalization_agent.personalize_messages``
* ``pipeline._insert_lead`` — reused verbatim so the UI writes leads with the
  exact same columns, dedupe rule and message blob as a CLI run.

The queries below are plain reads against the schema the engagement agent
already creates; they add no business rules.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from typing import Any, Callable, Sequence

from backend_adapter import loader
from utils.errors import RunCancelledError, summarise

logger = logging.getLogger("rupyz_studio.adapter.leads")


# --------------------------------------------------------------------------- #
# Reads
# --------------------------------------------------------------------------- #


def _rows_to_dicts(rows: Sequence[sqlite3.Row]) -> list[dict[str, Any]]:
    """Convert ``sqlite3.Row`` records into plain dicts."""
    return [dict(row) for row in rows]


def fetch_leads(
    *,
    limit: int = 500,
    offset: int = 0,
    search: str = "",
    min_score: int = 0,
    qualified_only: bool = False,
    replied_only: bool = False,
    order_by: str = "total_score",
    descending: bool = True,
) -> list[dict[str, Any]]:
    """
    Read leads from the backend database with optional filters.

    Parameters
    ----------
    limit, offset : int
        Pagination window.
    search : str
        Case-insensitive match against company name, city, category or email.
    min_score : int
        Minimum ``total_score``.
    qualified_only, replied_only : bool
        Restrict to qualified and/or replied leads.
    order_by : str
        Sort column; validated against a whitelist.
    descending : bool
        Sort direction.

    Returns
    -------
    list[dict[str, Any]]
    """
    allowed_sorts = {
        "total_score", "company_name", "created_at", "updated_at",
        "current_step", "fit_score", "pain_score", "reachability_score", "timing_score",
    }
    column = order_by if order_by in allowed_sorts else "total_score"
    direction = "DESC" if descending else "ASC"

    clauses: list[str] = ["1=1"]
    params: list[Any] = []
    if search.strip():
        needle = f"%{search.strip().lower()}%"
        clauses.append(
            "(LOWER(company_name) LIKE ? OR LOWER(IFNULL(hq_city,'')) LIKE ? "
            "OR LOWER(IFNULL(category,'')) LIKE ? OR LOWER(IFNULL(contact_email,'')) LIKE ?)"
        )
        params.extend([needle] * 4)
    if min_score > 0:
        clauses.append("total_score >= ?")
        params.append(int(min_score))
    if qualified_only:
        clauses.append("is_qualified = 1")
    if replied_only:
        clauses.append("reply_received = 1")

    sql = (
        f"SELECT * FROM leads WHERE {' AND '.join(clauses)} "  # noqa: S608 - whitelisted
        f"ORDER BY {column} {direction} LIMIT ? OFFSET ?"
    )
    params.extend([int(limit), int(offset)])

    get_db_connection = loader.attr("agents.engagement_agent", "get_db_connection")
    with get_db_connection() as conn:
        return _rows_to_dicts(conn.execute(sql, params).fetchall())


def count_leads(**filters: Any) -> int:
    """Return the number of leads matching the same filters as :func:`fetch_leads`."""
    rows = fetch_leads(limit=1_000_000, offset=0, **filters)
    return len(rows)


def lead_statistics() -> dict[str, Any]:
    """
    Aggregate counters for the Dashboard, computed in one pass.

    Returns
    -------
    dict[str, Any]
        Totals, qualification/reply counts, score averages and step spread.
    """
    get_db_connection = loader.attr("agents.engagement_agent", "get_db_connection")
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*)                                        AS total,
                SUM(CASE WHEN is_qualified = 1 THEN 1 ELSE 0 END)   AS qualified,
                SUM(CASE WHEN reply_received = 1 THEN 1 ELSE 0 END) AS replied,
                SUM(CASE WHEN current_step > 0 THEN 1 ELSE 0 END)   AS contacted,
                AVG(total_score)                                AS avg_score,
                MAX(total_score)                                AS max_score
            FROM leads
            """
        ).fetchone()
        steps = conn.execute(
            "SELECT current_step, COUNT(*) AS n FROM leads GROUP BY current_step "
            "ORDER BY current_step"
        ).fetchall()
        categories = conn.execute(
            "SELECT IFNULL(NULLIF(category,''),'Unknown') AS category, COUNT(*) AS n "
            "FROM leads GROUP BY category ORDER BY n DESC LIMIT 12"
        ).fetchall()

    stats = dict(row) if row else {}
    return {
        "total": int(stats.get("total") or 0),
        "qualified": int(stats.get("qualified") or 0),
        "replied": int(stats.get("replied") or 0),
        "contacted": int(stats.get("contacted") or 0),
        "avg_score": round(float(stats.get("avg_score") or 0.0), 1),
        "max_score": int(stats.get("max_score") or 0),
        "by_step": {int(r["current_step"]): int(r["n"]) for r in steps},
        "by_category": {str(r["category"]): int(r["n"]) for r in categories},
    }


def fetch_lead(lead_id: str) -> dict[str, Any] | None:
    """Fetch a single lead via the backend's own accessor."""
    return loader.attr("agents.engagement_agent", "get_lead")(lead_id)


def fetch_sequence_log(lead_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """Return the outreach history rows the engagement agent wrote for a lead."""
    get_db_connection = loader.attr("agents.engagement_agent", "get_db_connection")
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM sequence_log WHERE lead_id = ? ORDER BY sent_at DESC LIMIT ?",
            (lead_id, int(limit)),
        ).fetchall()
    return _rows_to_dicts(rows)


def recent_activity(limit: int = 60) -> list[dict[str, Any]]:
    """Return the newest sequence-log rows joined to company names."""
    get_db_connection = loader.attr("agents.engagement_agent", "get_db_connection")
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT s.sent_at, s.step, s.channel, s.status, s.notes,
                   l.company_name, l.lead_id
            FROM sequence_log s
            LEFT JOIN leads l ON l.lead_id = s.lead_id
            ORDER BY s.sent_at DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
    return _rows_to_dicts(rows)


def parse_messages(lead: dict[str, Any]) -> dict[str, Any]:
    """Decode the ``messages_json`` blob the pipeline stores on each lead."""
    raw = lead.get("messages_json")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


# --------------------------------------------------------------------------- #
# Writes — all delegated to backend functions
# --------------------------------------------------------------------------- #


def insert_lead(company: dict[str, Any], messages: dict[str, Any], persona: str) -> str:
    """
    Insert one enriched company using the pipeline's own ``_insert_lead``.

    Reusing the private helper is deliberate: it owns the dedupe rule, the
    column mapping and the message blob format, none of which should be
    duplicated in the UI layer.
    """
    return loader.attr("pipeline", "_insert_lead")(company, messages, persona)


def personalize(company: dict[str, Any], persona: str) -> dict[str, Any]:
    """Generate outreach copy via ``agents.personalization_agent``."""
    return loader.attr("agents.personalization_agent", "personalize_messages")(company, persona)


def push_to_outreach(
    companies: Sequence[dict[str, Any]],
    *,
    persona: str = "founder",
    generate_messages: bool = True,
    min_total_score: int | None = None,
    start_sequence: bool = False,
    on_progress: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """
    Persist enriched companies as leads, optionally personalising and starting
    their sequence — the same six steps ``pipeline.run_full`` performs.

    Parameters
    ----------
    companies : Sequence[dict[str, Any]]
        Enriched company dicts.
    persona : str
        Persona passed to the personalisation agent.
    generate_messages : bool
        When False, leads are stored without AI copy (no OpenAI spend).
    min_total_score : int | None
        Threshold; defaults to the backend's ``scoring_thresholds.min_total_score``.
    start_sequence : bool
        Call ``run_sequence`` so step 1 fires immediately.
    on_progress : Callable | None
        ``(done, total, company_name)``.
    cancel_event : threading.Event | None
        Cooperative cancellation between companies.

    Returns
    -------
    dict[str, Any]
        ``{"inserted", "skipped_score", "failed", "lead_ids", "errors"}``.
    """
    from backend_adapter.config_bridge import get_scoring_thresholds

    threshold = (
        min_total_score if min_total_score is not None
        else get_scoring_thresholds().get("min_total_score", 30)
    )
    run_sequence = loader.attr("agents.engagement_agent", "run_sequence")

    summary: dict[str, Any] = {
        "inserted": 0, "skipped_score": 0, "failed": 0,
        "lead_ids": [], "errors": [],
    }
    total = len(companies)

    for index, company in enumerate(companies, start=1):
        if cancel_event is not None and cancel_event.is_set():
            raise RunCancelledError("Push to outreach cancelled")

        name = str(company.get("company_name") or "Unknown")
        if int(company.get("total_score") or 0) < threshold:
            summary["skipped_score"] += 1
        else:
            messages: dict[str, Any] = {}
            if generate_messages:
                try:
                    messages = personalize(company, persona)
                except Exception as exc:  # noqa: BLE001 - matches pipeline behaviour
                    logger.error("Personalisation failed for %s: %s", name, summarise(exc))
                    summary["errors"].append(f"{name}: personalisation failed")
            try:
                lead_id = insert_lead(company, messages, persona)
                summary["lead_ids"].append(lead_id)
                summary["inserted"] += 1
                if start_sequence:
                    try:
                        run_sequence(lead_id)
                    except Exception as exc:  # noqa: BLE001
                        logger.error("Sequence start failed for %s: %s", name, summarise(exc))
                        summary["errors"].append(f"{name}: sequence start failed")
            except Exception as exc:  # noqa: BLE001
                logger.error("Insert failed for %s: %s", name, summarise(exc))
                summary["failed"] += 1
                summary["errors"].append(f"{name}: could not be saved")

        if on_progress is not None:
            try:
                on_progress(index, total, name)
            except Exception:  # noqa: BLE001
                pass

    logger.info(
        "Push complete: %d inserted, %d below score %d, %d failed",
        summary["inserted"], summary["skipped_score"], threshold, summary["failed"],
    )
    return summary


def advance_sequence(lead_id: str) -> None:
    """Advance one lead's outreach sequence (``engagement_agent.run_sequence``)."""
    loader.attr("agents.engagement_agent", "run_sequence")(lead_id)


def advance_all(
    *,
    daily_limit: int | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, int]:
    """
    Run the daily outreach tick over active leads.

    Mirrors ``pipeline.run_outreach``'s selection rule (``current_step < 6``
    and not qualified, highest score first) while adding progress and cancel.
    """
    from backend_adapter.config_bridge import get_config

    limit = daily_limit or int(get_config().get("daily_outreach_limit", 100) or 100)
    get_db_connection = loader.attr("agents.engagement_agent", "get_db_connection")
    run_sequence = loader.attr("agents.engagement_agent", "run_sequence")

    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT lead_id, company_name FROM leads
            WHERE current_step < 6 AND is_qualified = 0
            ORDER BY total_score DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()

    total = len(rows)
    processed = failed = 0
    for index, row in enumerate(rows, start=1):
        if cancel_event is not None and cancel_event.is_set():
            raise RunCancelledError("Outreach tick cancelled")
        try:
            run_sequence(row["lead_id"])
            processed += 1
        except Exception as exc:  # noqa: BLE001
            logger.error("run_sequence failed for %s: %s", row["lead_id"], summarise(exc))
            failed += 1
        if on_progress is not None:
            try:
                on_progress(index, total, str(row["company_name"]))
            except Exception:  # noqa: BLE001
                pass

    return {"selected": total, "processed": processed, "failed": failed, "limit": limit}


def run_handoff_scan() -> dict[str, int]:
    """Run ``agents.handoff_agent.scan_and_handoff_all`` and return its counters."""
    result = loader.attr("agents.handoff_agent", "scan_and_handoff_all")()
    return dict(result or {})


def handoff_lead(lead_id: str) -> Any:
    """Evaluate and hand off a single lead via ``handoff_agent.check_and_handoff``."""
    return loader.attr("agents.handoff_agent", "check_and_handoff")(lead_id)


def classify_reply(reply_text: str) -> str:
    """Classify a reply's sentiment using the backend's OpenAI-backed classifier."""
    return str(loader.attr("agents.engagement_agent", "classify_reply")(reply_text))


def record_reply(lead_id: str, reply_text: str, *, classify: bool = True) -> str:
    """
    Store an inbound reply on a lead, optionally classifying its sentiment.

    Uses ``engagement_agent.update_lead`` so column validation stays the
    backend's responsibility.
    """
    sentiment = classify_reply(reply_text) if classify else ""
    loader.attr("agents.engagement_agent", "update_lead")(
        lead_id,
        reply_received=1,
        reply_text=reply_text,
        **({"reply_sentiment": sentiment} if sentiment else {}),
    )
    return sentiment
