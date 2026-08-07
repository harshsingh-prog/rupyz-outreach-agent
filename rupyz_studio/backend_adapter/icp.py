"""
backend_adapter.icp
===================
Two ways to obtain the ICP profile that ``discover_lookalikes`` requires.

1. :func:`extract_icp_from_csv` — a *pass-through* to
   ``agents.icp_agent.extract_icp``.  The prompt, the model call and the
   post-processing are the backend's; this wrapper only forwards arguments.

2. :func:`synthesize_icp` — builds the same dictionary *shape* directly from
   the search form, with no model call.  This is the adapter promised in the
   brief: it lets the requested Industry / Category / State / City form drive
   the existing discovery agent without altering a line of it.

The synthesised profile deliberately emits only the keys the discovery agent
actually reads — ``top_categories``, ``geo_concentrations``,
``common_pain_signals`` — plus ``icp_summary`` for display.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Sequence

from backend_adapter import loader
from backend_adapter.models import SearchParams
from config.constants import (
    CATEGORIES_BY_INDUSTRY,
    DEFAULT_PAIN_SIGNALS,
    SEARCH_MODE_ICP,
)
from utils.formatting import dedupe_preserve_order

logger = logging.getLogger("rupyz_studio.adapter.icp")

#: Keys the discovery agent reads off an ICP profile.
REQUIRED_ICP_KEYS: tuple[str, ...] = (
    "top_categories", "geo_concentrations", "common_pain_signals",
)


def extract_icp_from_csv(csv_path: str | Path, model: str | None = None) -> dict[str, Any]:
    """
    Run the backend's ICP agent against an existing-clients CSV.

    This is a direct call to ``agents.icp_agent.extract_icp`` — the OpenAI
    prompt and parsing logic are entirely the backend's.

    Parameters
    ----------
    csv_path : str | Path
        Path to the uploaded clients CSV.
    model : str | None
        Optional model override forwarded to the agent.

    Returns
    -------
    dict[str, Any]
        The ICP profile exactly as the agent produced it.
    """
    extract = loader.attr("agents.icp_agent", "extract_icp")
    logger.info("Extracting ICP from %s", Path(csv_path).name)
    return extract(str(csv_path), model=model) if model else extract(str(csv_path))


def _categories_for(params: SearchParams) -> list[str]:
    """
    Derive discovery categories from the form, most specific first.

    Subcategory beats category beats industry, and the industry's known
    categories are appended so a bare industry still yields several queries.
    """
    candidates: list[str] = []
    for value in (params.subcategory, params.category, params.industry):
        if value and value.strip():
            candidates.append(value.strip())
    if params.industry:
        candidates.extend(CATEGORIES_BY_INDUSTRY.get(params.industry, ())[:3])
    return dedupe_preserve_order(c for c in candidates if c)[:5]


def _geos_for(params: SearchParams) -> list[str]:
    """
    Derive geography hints, most specific first.

    ``pincode`` and ``radius_km`` are folded in as locality *text* because the
    discovery agent searches the public web, which offers no radius filter.
    """
    geos: list[str] = []
    if params.city.strip():
        geos.append(params.city.strip())
    if params.state.strip() and params.state.strip().lower() != "pan-india":
        geos.append(params.state.strip())
    if params.pincode.strip():
        geos.append(params.pincode.strip())
    if not geos:
        geos.append("India")
    return dedupe_preserve_order(geos)[:4]


def synthesize_icp(
    params: SearchParams,
    *,
    extra_pain_signals: Sequence[str] | None = None,
) -> dict[str, Any]:
    """
    Build an ICP-shaped dict from manual form inputs — no model call.

    The result is structurally identical to what ``extract_icp`` returns for
    the keys the discovery agent consumes, so it can be handed to
    ``discover_lookalikes`` unchanged.

    Parameters
    ----------
    params : SearchParams
        The submitted search form.
    extra_pain_signals : Sequence[str] | None
        Additional pain phrases to seed pain-targeted queries.

    Returns
    -------
    dict[str, Any]
        A discovery-ready ICP profile, tagged with ``_meta.synthesised = True``
        so downstream UI can label it honestly.
    """
    categories = _categories_for(params)
    geos = _geos_for(params)
    pains = dedupe_preserve_order(
        [*(params.pain_signals or []), *(extra_pain_signals or []), *DEFAULT_PAIN_SIGNALS]
    )[:8]

    where = ", ".join(geos)
    summary = (
        f"{params.industry or 'Consumer brands'} companies in "
        f"{categories[0] if categories else 'all categories'} operating across "
        f"{where}, with distributor-led sales motions and manual order/field "
        f"processes."
    )

    profile: dict[str, Any] = {
        "top_categories": categories,
        "geo_concentrations": geos,
        "common_pain_signals": pains,
        "icp_summary": summary,
        "decision_maker_titles": [
            "Founder", "Managing Director", "Sales Head",
            "Distribution Head", "National Sales Manager",
        ],
        "company_size_range": {},
        "erp_landscape": [],
        "avg_conversion_signals": [],
        "_meta": {
            "synthesised": True,
            "source": "manual_search_form",
            "industry": params.industry,
            "category": params.category,
            "subcategory": params.subcategory,
            "state": params.state,
            "city": params.city,
            "pincode": params.pincode,
            "radius_km": params.radius_km,
        },
    }
    logger.info(
        "Synthesised ICP — categories=%s geos=%s", categories or "[]", geos or "[]"
    )
    return profile


def resolve_icp(params: SearchParams, *, model: str | None = None) -> dict[str, Any]:
    """
    Return the ICP for *params*, choosing the CSV agent or the form synthesiser.

    Parameters
    ----------
    params : SearchParams
        Submitted search configuration.
    model : str | None
        Optional OpenAI model override (CSV mode only).
    """
    if params.mode == SEARCH_MODE_ICP and params.clients_csv_path:
        return extract_icp_from_csv(params.clients_csv_path, model=model)
    return synthesize_icp(params)


def is_discovery_ready(icp: dict[str, Any]) -> bool:
    """True when *icp* carries enough signal for the discovery agent to query."""
    return bool((icp or {}).get("top_categories"))


def describe_icp(icp: dict[str, Any]) -> dict[str, Any]:
    """Flatten an ICP into label/value pairs for display panels."""
    meta = (icp or {}).get("_meta") or {}
    return {
        "Summary": icp.get("icp_summary") or "—",
        "Categories": ", ".join(icp.get("top_categories") or []) or "—",
        "Geographies": ", ".join(icp.get("geo_concentrations") or []) or "—",
        "Pain signals": ", ".join(icp.get("common_pain_signals") or []) or "—",
        "Decision makers": ", ".join(icp.get("decision_maker_titles") or []) or "—",
        "Source": "Manual form (synthesised)" if meta.get("synthesised")
                  else f"CSV · {meta.get('client_count', '?')} clients",
    }
