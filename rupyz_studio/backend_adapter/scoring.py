"""
backend_adapter.scoring
=======================
Read-only view onto the backend's scoring schema.

The About page shows operators exactly how a 0-100 score is composed, and the
results grid explains individual scores.  Both read from
``scoring/lead_scoring_schema.json`` through the backend's own
``ScoringEngine`` — the schema is never re-interpreted here.
"""

from __future__ import annotations

import logging
from typing import Any

from backend_adapter import loader
from utils.errors import BackendUnavailableError

logger = logging.getLogger("rupyz_studio.adapter.scoring")


def get_engine() -> Any:
    """Return the backend's cached :class:`ScoringEngine` instance."""
    return loader.attr("scoring.scoring_engine", "get_engine")()


def schema_overview() -> dict[str, Any]:
    """
    Summarise the active scoring schema for display.

    Returns
    -------
    dict[str, Any]
        ``{"available", "dimensions", "signal_counts", "source"}``. Never raises.
    """
    try:
        engine = get_engine()
    except (BackendUnavailableError, Exception) as exc:  # noqa: BLE001
        logger.debug("Scoring schema unavailable: %s", exc)
        return {"available": False, "dimensions": [], "signal_counts": {}, "source": ""}

    dimensions: list[dict[str, Any]] = []
    for attribute in ("dimensions", "_dimensions"):
        raw = getattr(engine, attribute, None)
        if not raw:
            continue
        items = raw.values() if isinstance(raw, dict) else raw
        for dimension in items:
            dimensions.append(
                {
                    "key": getattr(dimension, "key", str(dimension)),
                    "label": getattr(dimension, "label", "")
                             or getattr(dimension, "name", "")
                             or str(getattr(dimension, "key", "")),
                    "max_points": getattr(dimension, "max_points", None)
                                  or getattr(dimension, "max", None),
                }
            )
        break

    signal_counts: dict[str, int] = {}
    try:
        signal_counts = {k: len(v) for k, v in (engine.signal_ids() or {}).items()}
    except Exception:  # noqa: BLE001
        pass

    return {
        "available": True,
        "dimensions": dimensions,
        "signal_counts": signal_counts,
        "source": str(getattr(engine, "source", "") or "lead_scoring_schema.json"),
    }


def explain(company: dict[str, Any]) -> str:
    """
    Return the backend's own human-readable explanation for a scored company.

    ``enrich_company`` stores ``score_breakdown`` (the ``ScoreResult.to_dict()``
    payload) on every enriched record, so no re-scoring is needed.
    """
    breakdown = company.get("score_breakdown")
    if not isinstance(breakdown, dict):
        return ""
    lines: list[str] = []
    for key, value in breakdown.items():
        if key.startswith("_"):
            continue
        if isinstance(value, dict):
            points = value.get("value", value.get("score"))
            matched = value.get("matched_keywords") or value.get("matched") or []
            detail = f" — {', '.join(map(str, matched[:4]))}" if matched else ""
            lines.append(f"{key.replace('_', ' ').title()}: {points}{detail}")
        elif isinstance(value, (int, float, str)):
            lines.append(f"{key.replace('_', ' ').title()}: {value}")
    return "\n".join(lines)


def thresholds() -> dict[str, int]:
    """Return the configured scoring thresholds (delegates to config_loader)."""
    from backend_adapter.config_bridge import get_scoring_thresholds

    return get_scoring_thresholds()
