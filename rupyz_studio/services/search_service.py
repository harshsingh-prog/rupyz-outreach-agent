"""
services.search_service
=======================
Orchestrates one search run.

Every step below is a *call into the backend* via :mod:`backend_adapter`:

===========  ==============================================================
Stage        Backend function invoked
===========  ==============================================================
preflight    ``config_loader.get_config`` (via config_bridge)
icp          ``agents.icp_agent.extract_icp``  *or* form synthesis
discovery    ``agents.discovery_agent.discover_lookalikes``
enrichment   ``agents.enrichment_agent.enrich_company`` /
             ``pipeline._enrich_async``
persist      ``pipeline._insert_lead``, ``agents.personalization_agent``,
             ``agents.engagement_agent.run_sequence``
===========  ==============================================================

No prompt, query, threshold or scoring rule is defined here — this module only
sequences the calls, reports progress, and records the outcome.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from backend_adapter import discovery as discovery_adapter
from backend_adapter import enrichment as enrichment_adapter
from backend_adapter import icp as icp_adapter
from backend_adapter import leads as leads_adapter
from backend_adapter.config_bridge import (
    apply_credentials,
    get_discovery_settings,
    missing_credentials,
)
from backend_adapter.models import RunResult, SearchParams
from config.constants import SEARCH_MODE_ICP
from config.settings import get_settings
from database.repository import get_repository
from services.job_runner import Job, ProgressReporter
from utils.errors import CredentialsMissingError, RunCancelledError, classify
from utils.formatting import safe_filename

logger = logging.getLogger("rupyz_studio.search")


def build_search_job(params: SearchParams, credentials: dict[str, str]) -> Job:
    """
    Create (but do not start) a :class:`~services.job_runner.Job` for a search.

    Credentials are captured now and applied *inside* the worker thread, so the
    environment is populated on the thread that actually calls the agents.

    Parameters
    ----------
    params : SearchParams
        Validated form input.
    credentials : dict[str, str]
        Resolved credentials from :mod:`services.credentials`.

    Returns
    -------
    Job
        Ready to ``.start()``.
    """

    def _work(reporter: ProgressReporter) -> RunResult:
        return execute_search(params, credentials, reporter)

    return Job(_work, name=f"rupyz-search-{params.mode}")


def execute_search(
    params: SearchParams,
    credentials: dict[str, str],
    reporter: ProgressReporter,
) -> RunResult:
    """
    Run the full search pipeline and persist its history row and artifacts.

    Parameters
    ----------
    params : SearchParams
        What to search for and how.
    credentials : dict[str, str]
        Keys to export into the environment before calling the agents.
    reporter : ProgressReporter
        Progress channel supplied by the job.

    Returns
    -------
    RunResult
        Populated with companies, ICP, timings and status. Cancellation and
        failure are represented in ``status``/``error`` rather than raised, so
        partial results are always preserved.
    """
    settings = get_settings()
    repository = get_repository()
    result = RunResult(params=params, started_at=datetime.now())
    run_dir = settings.run_dir(result.run_id)

    label = params.label.strip() or params.describe()
    repository.create_run(
        result.run_id, label=label, mode=params.mode, params=params.as_dict()
    )

    try:
        # -- Stage 1: pre-flight ------------------------------------------
        reporter.stage("preflight", "Checking credentials and backend")
        apply_credentials(credentials)
        needs_openai = params.mode == SEARCH_MODE_ICP or params.generate_messages
        gaps = missing_credentials(require_openai=needs_openai, require_serp=True)
        if gaps:
            raise CredentialsMissingError(
                f"Missing: {', '.join(gaps)}. Add them on the API Settings page."
            )
        _raise_if_cancelled(reporter)
        reporter.advance(1.0, "Credentials verified")

        # -- Stage 2: ICP --------------------------------------------------
        reporter.stage("icp", "Building the ideal-customer profile")
        if params.mode == SEARCH_MODE_ICP:
            reporter.note(f"Extracting ICP from {Path(params.clients_csv_path).name}")
            result.icp = icp_adapter.extract_icp_from_csv(params.clients_csv_path)
            repository.record_usage("openai", operation="icp_extraction", run_id=result.run_id)
        else:
            result.icp = icp_adapter.synthesize_icp(params)
        reporter.advance(1.0, "ICP ready")
        _raise_if_cancelled(reporter)

        if not icp_adapter.is_discovery_ready(result.icp):
            raise ValueError(
                "The ICP has no categories, so discovery has nothing to search for."
            )

        # -- Stage 3: discovery -------------------------------------------
        estimated = discovery_adapter.estimate_query_count(result.icp)
        reporter.stage("discovery", f"Searching the web · about {estimated} queries")

        def _on_discovery(fraction: float, detail: str) -> None:
            reporter.advance(fraction, f"Discovery · {detail}")

        companies = discovery_adapter.discover(
            result.icp,
            max_results=params.max_results,
            serp_api_key=credentials.get("serp_api_key") or None,
            serp_results_per_query=get_discovery_settings().get("serp_results_per_query", 10),
            on_progress=_on_discovery,
            cancel_event=reporter.cancel_event,
        )
        result.companies = companies
        reporter.counter(companies_found=len(companies))
        repository.record_usage(
            "serpapi", operation="discovery", calls=estimated, run_id=result.run_id
        )
        reporter.advance(1.0, f"Found {len(companies)} companies")

        if not companies:
            reporter.note("Discovery returned no companies for this profile.", "WARNING")

        # -- Stage 4: enrichment ------------------------------------------
        if params.enable_enrichment and companies:
            reporter.stage("enrichment", f"Enriching {len(companies)} companies")

            def _on_enrich(done: int, total: int, name: str) -> None:
                reporter.advance(done / max(1, total), f"Enriched {done}/{total} · {name}")
                reporter.counter(enriched=done)

            enriched = enrichment_adapter.enrich(
                companies,
                parallel=params.run_parallel,
                serp_api_key=credentials.get("serp_api_key") or None,
                concurrency=params.concurrency,
                on_progress=_on_enrich,
                cancel_event=reporter.cancel_event,
            )
            result.companies = enrichment_adapter.sort_by_score(enriched)
            repository.record_usage(
                "serpapi", operation="enrichment", calls=len(companies) * 2, run_id=result.run_id
            )
            reporter.counter(enriched=result.enriched_count)
            reporter.advance(1.0, f"Scored {result.enriched_count} companies")
        elif companies:
            reporter.note("Enrichment disabled — companies keep their discovery fit score.")
            result.companies = enrichment_adapter.sort_by_score(companies)

        _raise_if_cancelled(reporter)

        # -- Stage 5: persist ---------------------------------------------
        reporter.stage("persist", "Saving results")
        _write_run_files(result, run_dir)

        if params.save_to_leads_db and result.companies:
            reporter.advance(0.3, "Writing leads to the database")

            def _on_push(done: int, total: int, name: str) -> None:
                reporter.advance(0.3 + 0.6 * done / max(1, total), f"Saved {done}/{total} · {name}")

            summary = leads_adapter.push_to_outreach(
                result.companies,
                persona=params.persona,
                generate_messages=params.generate_messages,
                start_sequence=False,
                on_progress=_on_push,
                cancel_event=reporter.cancel_event,
            )
            result.leads_inserted = int(summary.get("inserted", 0))
            if params.generate_messages:
                repository.record_usage(
                    "openai", operation="personalisation",
                    calls=result.leads_inserted, run_id=result.run_id,
                )
            reporter.note(
                f"{result.leads_inserted} leads saved, "
                f"{summary.get('skipped_score', 0)} below the score threshold."
            )

        result.status = "completed"
        reporter.advance(1.0, "Done")

    except RunCancelledError:
        result.status = "cancelled"
        logger.info("Run %s cancelled with %d companies kept", result.run_id, result.total_found)
    except Exception as exc:  # noqa: BLE001 - converted, never surfaced raw
        friendly = classify(exc)
        result.status = "failed"
        result.error = friendly.as_dict()
        logger.error("Run %s failed [%s]: %s", result.run_id, friendly.code, exc, exc_info=True)

    # -- Always: finalise history -----------------------------------------
    result.finished_at = datetime.now()
    try:
        results_path = _write_run_files(result, run_dir)
        repository.complete_run(
            result.run_id,
            status=result.status,
            stats=result.summary_stats(),
            icp=result.icp,
            error=result.error,
            results_path=str(results_path),
            leads_inserted=result.leads_inserted,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not finalise run %s: %s", result.run_id, exc)

    return result


def _raise_if_cancelled(reporter: ProgressReporter) -> None:
    """Abort the run when the operator pressed Cancel."""
    if reporter.cancelled:
        raise RunCancelledError("Run cancelled by operator")


def _write_run_files(result: RunResult, run_dir: Path) -> Path:
    """
    Persist the raw run payload as JSON next to its future exports.

    Returns
    -------
    pathlib.Path
        Path to ``results.json``.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": result.run_id,
        "status": result.status,
        "params": result.params.as_dict(),
        "icp": result.icp,
        "stats": result.summary_stats(),
        "error": result.error,
        "started_at": result.started_at.isoformat() if result.started_at else "",
        "finished_at": result.finished_at.isoformat() if result.finished_at else "",
        "companies": result.companies,
    }
    target = run_dir / "results.json"
    target.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return target


def load_run_results(run_id: str) -> dict[str, Any] | None:
    """
    Reload a previous run's full payload from disk.

    Returns ``None`` when the run has no stored results (e.g. it was deleted).
    """
    path = get_settings().runs_dir / run_id / "results.json"
    if not path.exists():
        record = get_repository().get_run(run_id)
        stored = Path((record or {}).get("results_path") or "")
        if not stored.exists():
            return None
        path = stored
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.error("Could not read results for %s: %s", run_id, exc)
        return None


def suggested_filename(params: SearchParams, run_id: str, extension: str) -> str:
    """Build a descriptive export filename, e.g. ``rupyz_snacks_indore_0803.xlsx``."""
    stem = safe_filename(params.describe().replace("·", " ").strip(), fallback="leads")
    stamp = run_id.split("-")[1] if "-" in run_id else datetime.now().strftime("%Y%m%d")
    return f"rupyz_{stem.lower()}_{stamp}.{extension}"
