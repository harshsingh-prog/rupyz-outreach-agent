"""
services.analytics
==================
Shapes raw history rows into the series the Dashboard charts consume.

Kept separate from the repository so the SQL stays about storage and this
module stays about presentation maths — and so both can be tested without a
browser.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Mapping, Sequence

from backend_adapter import leads as leads_adapter
from database.repository import get_repository
from utils.errors import safe_call
from utils.formatting import score_band

logger = logging.getLogger("rupyz_studio.analytics")


@dataclass(slots=True)
class DashboardData:
    """Everything the Dashboard needs, gathered in one call."""

    kpis: dict[str, Any] = field(default_factory=dict)
    trend: list[dict[str, Any]] = field(default_factory=list)
    score_distribution: list[dict[str, Any]] = field(default_factory=list)
    category_breakdown: list[dict[str, Any]] = field(default_factory=list)
    funnel: list[dict[str, Any]] = field(default_factory=list)
    api_usage: dict[str, Any] = field(default_factory=dict)
    recent_runs: list[dict[str, Any]] = field(default_factory=list)
    lead_stats: dict[str, Any] = field(default_factory=dict)
    backend_online: bool = False
    notices: list[str] = field(default_factory=list)

    @property
    def has_activity(self) -> bool:
        """True when at least one run has been recorded."""
        return bool(self.kpis.get("total_searches"))


def fill_date_gaps(rows: Sequence[Mapping[str, Any]], days: int = 14) -> list[dict[str, Any]]:
    """
    Return a continuous daily series, inserting zeroes for missing days.

    A chart with gaps reads as missing data; a chart with explicit zeroes reads
    as "nothing happened", which is the truth.
    """
    indexed = {str(row.get("day")): row for row in rows}
    series: list[dict[str, Any]] = []
    start = date.today() - timedelta(days=days - 1)
    for offset in range(days):
        day = (start + timedelta(days=offset)).isoformat()
        row = indexed.get(day, {})
        series.append(
            {
                "day": day,
                "runs": int(row.get("runs") or 0),
                "leads": int(row.get("leads") or 0),
                "enriched": int(row.get("enriched") or 0),
            }
        )
    return series


def score_histogram(companies: Sequence[Mapping[str, Any]], buckets: int = 10) -> list[dict[str, Any]]:
    """Bucket ``total_score`` into equal bands for a distribution chart."""
    width = max(1, 100 // buckets)
    counts = Counter()
    for company in companies:
        try:
            score = max(0, min(100, int(company.get("total_score") or 0)))
        except (TypeError, ValueError):
            score = 0
        counts[min(score // width, buckets - 1)] += 1
    return [
        {
            "band": f"{index * width}-{min(100, (index + 1) * width - 1)}",
            "count": counts.get(index, 0),
        }
        for index in range(buckets)
    ]


def tier_breakdown(companies: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Count companies per score tier (Hot / Warm / Cool / Cold)."""
    counts = Counter(
        str(c.get("classification") or score_band(c.get("total_score"))[0]) for c in companies
    )
    return [{"tier": tier, "count": count} for tier, count in counts.most_common()]


def category_breakdown(companies: Sequence[Mapping[str, Any]], top: int = 10) -> list[dict[str, Any]]:
    """Count companies per category, largest first."""
    counts = Counter(str(c.get("category") or "Unknown") for c in companies)
    return [{"category": name, "count": count} for name, count in counts.most_common(top)]


def build_funnel(kpis: Mapping[str, Any], lead_stats: Mapping[str, Any]) -> list[dict[str, Any]]:
    """
    Assemble the discovery → enrichment → qualification → outreach funnel.

    Uses run history for the first three stages and the backend lead database
    for the last two, so the funnel reflects reality rather than intent.
    """
    return [
        {"stage": "Discovered", "count": int(kpis.get("total_leads") or 0)},
        {"stage": "Enriched", "count": int(kpis.get("enriched_leads") or 0)},
        {"stage": "Qualified", "count": int(kpis.get("qualified_leads") or 0)},
        {"stage": "In outreach", "count": int(lead_stats.get("contacted") or 0)},
        {"stage": "Replied", "count": int(lead_stats.get("replied") or 0)},
    ]


def collect_dashboard(trend_days: int = 14) -> DashboardData:
    """
    Gather every Dashboard input, degrading gracefully when the backend is down.

    Returns
    -------
    DashboardData
        Populated as far as available; ``notices`` explains any gaps.
    """
    data = DashboardData()

    repository, repo_error = safe_call(get_repository, default=None, context="history_db")
    if repository is None:
        data.notices.append(
            repo_error.message if repo_error else "History database unavailable."
        )
        data.funnel = build_funnel({}, {})
        data.trend = fill_date_gaps([], days=trend_days)
        return data

    stats, error = safe_call(repository.dashboard_stats, trend_days=trend_days,
                             default={}, context="dashboard_stats")
    if error:
        data.notices.append(error.message)
    stats = stats or {}

    data.kpis = {
        key: stats.get(key, 0)
        for key in (
            "total_searches", "completed_searches", "failed_searches", "cancelled_searches",
            "today_searches", "today_leads", "total_leads", "enriched_leads",
            "qualified_leads", "success_rate", "avg_runtime", "avg_score",
        )
    }
    data.trend = fill_date_gaps(stats.get("trend") or [], days=trend_days)
    data.recent_runs = stats.get("recent") or []

    usage, usage_error = safe_call(repository.usage_summary, days=30,
                                   default={}, context="usage_summary")
    if usage_error:
        data.notices.append(usage_error.message)
    data.api_usage = usage or {}

    lead_stats, lead_error = safe_call(
        leads_adapter.lead_statistics, default={}, context="lead_statistics"
    )
    if lead_error:
        data.notices.append(
            "Lead database not reachable yet — outreach metrics will appear once "
            "the first search saves leads."
        )
        data.backend_online = False
    else:
        data.backend_online = True
    data.lead_stats = lead_stats or {}

    data.category_breakdown = [
        {"category": name, "count": count}
        for name, count in (data.lead_stats.get("by_category") or {}).items()
    ]
    data.funnel = build_funnel(data.kpis, data.lead_stats)
    return data


def summarise_results(companies: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compute the header metrics shown above a results table."""
    total = len(companies)
    if not total:
        return {"total": 0, "enriched": 0, "avg_score": 0.0, "hot": 0,
                "with_email": 0, "disqualified": 0}
    scores = [int(c.get("total_score") or 0) for c in companies]
    return {
        "total": total,
        "enriched": sum(1 for c in companies if c.get("is_enriched")),
        "avg_score": round(sum(scores) / total, 1),
        "hot": sum(1 for s in scores if s >= 75),
        "with_email": sum(
            1 for c in companies if c.get("contact_emails") or c.get("contact_email")
        ),
        "disqualified": sum(1 for c in companies if c.get("disqualified")),
    }
