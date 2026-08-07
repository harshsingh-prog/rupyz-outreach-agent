"""
backend_adapter.models
======================
Typed data carriers exchanged between the UI and the adapter.

The backend speaks in plain ``dict``s.  Rather than change it, the adapter
converts *at the boundary*: forms become :class:`SearchParams`, and a finished
run becomes a :class:`RunResult`.  Everything above this line therefore gets
type-checked structures, while everything below keeps receiving the exact
dicts it already expects.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal

from config.constants import (
    DEFAULT_PAIN_SIGNALS,
    SEARCH_MODE_ICP,
    SEARCH_MODE_MANUAL,
)

SearchMode = Literal["icp_csv", "manual"]


def new_run_id() -> str:
    """Return a short, sortable, human-quotable run identifier."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"run-{stamp}-{uuid.uuid4().hex[:6]}"


@dataclass(slots=True)
class SearchParams:
    """
    Everything needed to execute one search run.

    The manual fields (``industry`` … ``radius_km``) exist so the UI can offer
    the requested form; :func:`backend_adapter.icp.synthesize_icp` turns them
    into the ICP dictionary shape ``discover_lookalikes`` already consumes.
    """

    mode: SearchMode = SEARCH_MODE_MANUAL

    # --- manual mode -------------------------------------------------------
    industry: str = ""
    category: str = ""
    subcategory: str = ""
    state: str = ""
    city: str = ""
    pincode: str = ""
    radius_km: int = 0
    pain_signals: list[str] = field(default_factory=lambda: list(DEFAULT_PAIN_SIGNALS))

    # --- ICP/CSV mode ------------------------------------------------------
    clients_csv_path: str = ""

    # --- shared execution knobs -------------------------------------------
    max_results: int = 50
    enable_enrichment: bool = True
    run_parallel: bool = True
    concurrency: int = 5
    persona: str = "founder"
    generate_messages: bool = False
    save_to_leads_db: bool = False
    label: str = ""

    def describe(self) -> str:
        """One-line human summary used in history rows and file names."""
        if self.mode == SEARCH_MODE_ICP:
            stem = self.clients_csv_path.rsplit("/", 1)[-1] or "clients.csv"
            return f"ICP from {stem}"
        parts = [p for p in (self.subcategory, self.category, self.industry) if p]
        where = ", ".join(p for p in (self.city, self.state) if p) or "India"
        return f"{parts[0] if parts else 'All categories'} · {where}"

    def as_dict(self) -> dict[str, Any]:
        """JSON-serialisable copy, safe to store in SQLite."""
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "SearchParams":
        """Rebuild params from a stored dict, ignoring unknown keys."""
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in (payload or {}).items() if k in allowed})


@dataclass(slots=True)
class StageProgress:
    """Progress snapshot for the live processing panel."""

    stage_key: str = "preflight"
    stage_label: str = "Preparing"
    fraction: float = 0.0
    detail: str = ""
    companies_found: int = 0
    enriched: int = 0
    started_at: datetime | None = None

    @property
    def elapsed_seconds(self) -> float:
        """Seconds since the run began."""
        if self.started_at is None:
            return 0.0
        return max(0.0, (datetime.now() - self.started_at).total_seconds())


@dataclass(slots=True)
class RunResult:
    """
    The outcome of one search run.

    Attributes
    ----------
    run_id
        Identifier shared by the history row, artifact folder and log file.
    params
        The exact inputs used, so a run can be replayed.
    companies
        Enriched company dicts, straight from the backend agents.
    icp
        The ICP profile used for discovery (extracted or synthesised).
    status
        ``completed`` | ``cancelled`` | ``failed``.
    error
        Friendly error payload when ``status != "completed"``.
    """

    run_id: str = field(default_factory=new_run_id)
    params: SearchParams = field(default_factory=SearchParams)
    companies: list[dict[str, Any]] = field(default_factory=list)
    icp: dict[str, Any] = field(default_factory=dict)
    status: str = "completed"
    error: dict[str, str] | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    log_lines: list[str] = field(default_factory=list)
    leads_inserted: int = 0

    @property
    def duration_seconds(self) -> float:
        """Wall-clock run time in seconds."""
        if not self.started_at:
            return 0.0
        end = self.finished_at or datetime.now()
        return max(0.0, (end - self.started_at).total_seconds())

    @property
    def total_found(self) -> int:
        """Number of companies returned."""
        return len(self.companies)

    @property
    def enriched_count(self) -> int:
        """How many companies carry the backend's ``is_enriched`` flag."""
        return sum(1 for c in self.companies if c.get("is_enriched"))

    @property
    def qualified_count(self) -> int:
        """Companies above the backend's minimum total score and not disqualified."""
        return sum(
            1 for c in self.companies
            if not c.get("disqualified") and int(c.get("total_score") or 0) >= 30
        )

    @property
    def average_score(self) -> float:
        """Mean total score across returned companies."""
        if not self.companies:
            return 0.0
        return sum(int(c.get("total_score") or 0) for c in self.companies) / len(self.companies)

    def summary_stats(self) -> dict[str, Any]:
        """Compact stats block used on cover sheets and history rows."""
        return {
            "total_leads": self.total_found,
            "enriched_leads": self.enriched_count,
            "qualified_leads": self.qualified_count,
            "average_score": round(self.average_score, 1),
            "duration": round(self.duration_seconds, 1),
            "status": self.status,
        }
