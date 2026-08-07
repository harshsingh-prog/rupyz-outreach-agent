"""
backend_adapter
===============
The **only** module tree permitted to import ``rupyz_agent``.

Every UI page, component and service reaches the agents through the functions
re-exported here.  That single rule is what keeps the backend untouched: the
agents are imported, called and their return values passed along unchanged —
no prompt, threshold, query or scoring rule is redefined anywhere above this
package.

Layout
------
``loader``          locate and import backend modules
``config_bridge``   push UI credentials into the env the agents already read
``icp``             ICP extraction (CSV) and synthesis (form)
``discovery``       lookalike discovery with progress and cancel
``enrichment``      sequential or parallel enrichment + scoring
``leads``           lead database reads, outreach and handoff
``email``           the email_system package: queue, tracking, inbound, scoring
``scoring``         read-only view of the scoring schema
``models``          typed carriers exchanged with the UI
"""

from backend_adapter import (  # noqa: F401
    config_bridge,
    discovery,
    email,
    enrichment,
    icp,
    leads,
    loader,
    models,
    scoring,
)
from backend_adapter.loader import BackendStatus, probe  # noqa: F401
from backend_adapter.models import (  # noqa: F401
    RunResult,
    SearchParams,
    StageProgress,
    new_run_id,
)

__all__ = [
    "config_bridge", "discovery", "email", "enrichment", "icp", "leads", "loader",
    "models", "scoring", "BackendStatus", "probe", "RunResult", "SearchParams",
    "StageProgress", "new_run_id",
]
