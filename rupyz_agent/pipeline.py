"""
pipeline.py
-----------
Main orchestration pipeline for the rupyz multi-agent outreach system.

Ties together all six agents into a configurable end-to-end pipeline:

  discover  → Run ICP extraction + lookalike discovery only
  enrich    → Run discovery + enrichment + scoring only
  outreach  → Advance engagement sequences for existing leads
  full      → Full pipeline: ICP → discovery → enrich → score →
               top-50 per batch → personalize → start sequences

Usage
-----
    python pipeline.py --csv data/clients.csv --mode full
    python pipeline.py --mode outreach          # daily cron tick

Config loaded from config.yaml (falls back to env vars for secrets).

Author : rupyz engineering
"""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import os
import sqlite3
import sys
import uuid
from datetime import date
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Bootstrap path so agents can be imported whether running from project root
# or from within the package directory
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from config_loader import get_config, get_discovery_settings, get_scoring_thresholds
from agents.icp_agent import extract_icp
from agents.discovery_agent import discover_lookalikes
from agents.enrichment_agent import enrich_company
from agents.personalization_agent import personalize_messages, PersonaType
from agents.engagement_agent import get_db_connection, update_lead, run_sequence
from agents.handoff_agent import scan_and_handoff_all

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(str(LOG_DIR / "pipeline.log"), encoding="utf-8"),
    ],
)
logger = logging.getLogger("pipeline")


def _apply_logging_config(config: dict[str, Any]) -> None:
    """
    Adjust root log level and (optionally) attach a file handler from
    ``config.yaml`` (``logging.level`` / ``logging.log_file``).

    Called after config is loaded so the CLI honours the configured level
    instead of always running at INFO.  Safe no-op if the section is absent.
    """
    log_cfg = (config or {}).get("logging") or {}
    level_name = str(log_cfg.get("level", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)

    log_file = log_cfg.get("log_file")
    if not log_file:
        return

    target = Path(log_file)
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        existing = {
            getattr(h, "baseFilename", None) for h in root.handlers
        }
        if str(target.resolve()) not in {e for e in existing if e}:
            handler = logging.FileHandler(str(target), encoding="utf-8")
            handler.setFormatter(
                logging.Formatter("%(asctime)s  %(levelname)-8s  %(name)s  %(message)s")
            )
            root.addHandler(handler)
            logger.debug("Attached log file: %s", target)
    except OSError as exc:
        logger.warning("Could not attach log file %s: %s", target, exc)

# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------

_CONFIG: dict[str, Any] = {}


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    """
    Load pipeline configuration from config.yaml.

    Environment variables referenced in the YAML (prefixed with ``$``) are
    resolved automatically.  Values already in ``os.environ`` take precedence
    over YAML literal values.

    Parameters
    ----------
    config_path : str | Path | None
        Path to config.yaml.  Defaults to ``<project_root>/config.yaml``.

    Returns
    -------
    dict[str, Any]
        Merged configuration dictionary.
    """
    # Delegate to the shared loader so every module resolves configuration
    # identically.  Kept as a thin wrapper for backward compatibility.
    return get_config(config_path)


# ---------------------------------------------------------------------------
# DB lead management helpers
# ---------------------------------------------------------------------------


def _insert_lead(
    company: dict[str, Any],
    messages: dict[str, Any],
    persona: str,
) -> str:
    """
    Insert a new lead into the SQLite database.

    If a lead with the same company_name already exists it is skipped to
    prevent duplicate sequences.

    Parameters
    ----------
    company : dict[str, Any]
        Enriched company dict.
    messages : dict[str, Any]
        Personalised messages dict from personalization_agent.
    persona : str
        Target persona used for personalisation.

    Returns
    -------
    str
        The lead_id of the new (or existing) record.
    """
    company_name: str = company.get("company_name") or "Unknown"
    if company_name == "Unknown":
        logger.warning("Inserting lead with missing company_name — stored as 'Unknown'")

    # Contact details from enrichment.
    emails = company.get("contact_emails") or []
    contact_email = emails[0] if emails else ""
    contact_phone = company.get("contact_phone", "") or ""

    pain_signals = company.get("pain_signals_detected", []) or []
    timing_signals = company.get("timing_signals", []) or []

    def _as_int(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    # messages_json keeps the personalised messages AND (for backward
    # compatibility with older readers) a copy of a few enriched fields.
    # The same fields are now ALSO written to dedicated columns below.
    messages_blob = json.dumps(
        {
            **(messages or {}),
            "pain_signals_detected": pain_signals,
            "category": company.get("category", ""),
            "hq_city": company.get("hq_city", ""),
            "website": company.get("website", ""),
        },
        ensure_ascii=False,
        default=str,
    )

    try:
        with get_db_connection() as conn:
            existing = conn.execute(
                "SELECT lead_id FROM leads WHERE company_name = ?", (company_name,)
            ).fetchone()

            if existing:
                lead_id = existing["lead_id"]
                logger.debug("Lead already exists: %s (%s)", company_name, lead_id)
                return lead_id

            lead_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO leads (
                    lead_id, company_name, contact_email, contact_phone,
                    linkedin_url, website, category, hq_city, persona,
                    messages_json, current_step, last_contacted,
                    reply_received, is_qualified, total_score,
                    fit_score, pain_score, reachability_score, timing_score,
                    pain_signals_json, timing_signals_json, source_url,
                    created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, 0, NULL,
                    0, 0, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?,
                    datetime('now'), datetime('now')
                )
                """,
                (
                    lead_id,
                    company_name,
                    contact_email,
                    contact_phone,
                    company.get("linkedin_url", ""),
                    company.get("website", ""),
                    company.get("category", ""),
                    company.get("hq_city", ""),
                    persona,
                    messages_blob,
                    _as_int(company.get("total_score")),
                    _as_int(company.get("fit_score")),
                    _as_int(company.get("pain_score")),
                    _as_int(company.get("reachability_score")),
                    _as_int(company.get("timing_score")),
                    json.dumps(pain_signals, ensure_ascii=False),
                    json.dumps(timing_signals, ensure_ascii=False),
                    company.get("source_url", ""),
                ),
            )
            conn.commit()
    except sqlite3.Error as exc:
        logger.error("Failed to insert lead %s: %s", company_name, exc)
        raise

    logger.info("Inserted lead: %s (%s)", company_name, lead_id)
    return lead_id


# ---------------------------------------------------------------------------
# Async enrichment
# ---------------------------------------------------------------------------


async def _enrich_async(
    companies: list[dict[str, Any]],
    serp_api_key: str,
    concurrency: int = 5,
) -> list[dict[str, Any]]:
    """
    Enrich a list of companies concurrently using asyncio + semaphore.

    Runs ``enrich_company`` in a thread pool so blocking HTTP calls don't
    block the event loop.

    Parameters
    ----------
    companies : list[dict[str, Any]]
        Company dicts from discovery_agent.
    serp_api_key : str
        SerpAPI key for enrichment searches.
    concurrency : int
        Max simultaneous enrichment workers.  Default 5.

    Returns
    -------
    list[dict[str, Any]]
        Enriched company dicts.
    """
    sem = asyncio.Semaphore(concurrency)
    loop = asyncio.get_event_loop()

    async def _enrich_one(company: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            return await loop.run_in_executor(
                None, enrich_company, company, serp_api_key
            )

    tasks = [_enrich_one(c) for c in companies]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    enriched: list[dict[str, Any]] = []
    for company, result in zip(companies, results):
        if isinstance(result, Exception):
            logger.warning("Enrichment failed for %s: %s", company.get("company_name"), result)
            enriched.append(company)   # keep unenriched version
        else:
            enriched.append(result)

    return enriched


# ---------------------------------------------------------------------------
# Pipeline modes
# ---------------------------------------------------------------------------


def run_discover(
    clients_csv: str,
    config: dict[str, Any],
    max_results: int = 100,
) -> list[dict[str, Any]]:
    """
    Run ICP extraction + lookalike discovery.

    Parameters
    ----------
    clients_csv : str
        Path to the existing-client CSV.
    config : dict[str, Any]
        Loaded config dict.
    max_results : int
        Max lookalike companies to return.

    Returns
    -------
    list[dict[str, Any]]
        Raw (unenriched) company dicts.
    """
    logger.info("=== MODE: discover ===")

    serp_key = (
        config.get("serp_api_key")
        or os.getenv("SERP_API_KEY", "")
    )
    serp_per_query = get_discovery_settings().get("serp_results_per_query", 10)

    logger.info("Step 1/2: Extracting ICP from %s", clients_csv)
    icp = extract_icp(clients_csv)
    logger.info("ICP summary: %s", icp.get("icp_summary", ""))

    logger.info("Step 2/2: Discovering lookalike brands (max=%d)", max_results)
    companies = discover_lookalikes(
        icp,
        max_results=max_results,
        serp_api_key=serp_key,
        serp_results_per_query=serp_per_query,
    )
    logger.info("Discovered %d companies", len(companies))

    # Persist ICP and raw discovery results for audit
    _save_json(icp, LOG_DIR / f"icp_{date.today().isoformat()}.json")
    _save_json(companies, LOG_DIR / f"discovery_{date.today().isoformat()}.json")

    return companies


def run_enrich(
    companies: list[dict[str, Any]],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """
    Enrich and score a list of companies asynchronously.

    Parameters
    ----------
    companies : list[dict[str, Any]]
        Companies from run_discover or a saved JSON file.
    config : dict[str, Any]
        Loaded config dict.

    Returns
    -------
    list[dict[str, Any]]
        Enriched companies sorted by total_score descending.
    """
    logger.info("=== MODE: enrich (%d companies) ===", len(companies))

    serp_key = config.get("serp_api_key") or os.getenv("SERP_API_KEY", "")
    concurrency = int(config.get("enrichment_concurrency", 5))

    enriched = asyncio.run(
        _enrich_async(companies, serp_key, concurrency=concurrency)
    )

    # Sort by total_score descending
    enriched.sort(key=lambda x: x.get("total_score", 0), reverse=True)
    logger.info(
        "Enrichment complete. Top score: %d | Bottom: %d",
        enriched[0].get("total_score", 0) if enriched else 0,
        enriched[-1].get("total_score", 0) if enriched else 0,
    )

    _save_json(enriched, LOG_DIR / f"enriched_{date.today().isoformat()}.json")
    return enriched


def run_outreach(config: dict[str, Any]) -> None:
    """
    Advance engagement sequences for all active leads.

    Designed as a daily cron tick.  Calls run_sequence() for every lead
    that hasn't completed all steps and hasn't been qualified.

    Parameters
    ----------
    config : dict[str, Any]
        Loaded config dict.
    """
    logger.info("=== MODE: outreach ===")

    daily_limit = int(config.get("daily_outreach_limit", 100))
    processed = 0

    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT lead_id FROM leads
            WHERE current_step < 6 AND is_qualified = 0
            ORDER BY total_score DESC
            LIMIT ?
            """,
            (daily_limit,),
        ).fetchall()
        lead_ids = [r["lead_id"] for r in rows]

    logger.info("Advancing sequences for %d leads (daily limit: %d)", len(lead_ids), daily_limit)

    for lead_id in lead_ids:
        try:
            run_sequence(lead_id)
            processed += 1
        except Exception as exc:  # noqa: BLE001
            logger.error("run_sequence failed for %s: %s", lead_id, exc)

    logger.info("Outreach tick complete: %d leads processed", processed)

    # Also run handoff scan
    logger.info("Running handoff scan…")
    scan_and_handoff_all()


def run_full(
    clients_csv: str,
    config: dict[str, Any],
    batch_size: int = 50,
) -> None:
    """
    Execute the complete pipeline end-to-end.

    Flow:
      1. ICP extraction
      2. Lookalike discovery
      3. Async enrichment + scoring
      4. Rank by total_score; take top ``batch_size``
      5. Personalise messages for each (using top persona from ICP)
      6. Insert into DB and start engagement sequences

    Parameters
    ----------
    clients_csv : str
        Path to existing-client CSV.
    config : dict[str, Any]
        Loaded config dict.
    batch_size : int
        Number of top-scored leads to push into outreach per pipeline run.
        Defaults to 50.
    """
    logger.info("=== MODE: full (batch_size=%d) ===", batch_size)

    # Step 1+2: Discover (max_results honoured from config.yaml discovery.*)
    disc = get_discovery_settings()
    companies = run_discover(clients_csv, config, max_results=disc["max_results"])
    if not companies:
        logger.warning("No companies discovered — aborting pipeline")
        return

    # Step 3: Enrich
    enriched = run_enrich(companies, config)

    # Step 4: Top N
    top_batch = enriched[:batch_size]
    logger.info("Selected top %d companies for outreach", len(top_batch))

    # Determine default persona from ICP (most common buyer title)
    # Fall back to "founder" if ICP doesn't specify
    default_persona: PersonaType = "founder"

    min_score = get_scoring_thresholds()["min_total_score"]

    inserted = 0
    skipped_score = 0

    for company in top_batch:
        total_score = company.get("total_score", 0)
        if total_score < min_score:
            logger.debug(
                "Skipping %s — score %d below threshold %d",
                company.get("company_name"), total_score, min_score,
            )
            skipped_score += 1
            continue

        # Step 5: Personalise
        try:
            messages = personalize_messages(company, default_persona)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "Personalization failed for %s: %s",
                company.get("company_name"), exc,
            )
            messages = {}

        # Step 6: Insert to DB
        lead_id = _insert_lead(company, messages, default_persona)

        # Kick off sequence (Step 1 fires immediately)
        try:
            run_sequence(lead_id)
            inserted += 1
        except Exception as exc:  # noqa: BLE001
            logger.error("Sequence start failed for %s: %s", lead_id, exc)

    logger.info(
        "Full pipeline complete: %d leads inserted, %d skipped (score < %d)",
        inserted, skipped_score, min_score,
    )


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


def _save_json(data: Any, path: Path) -> None:
    """Save data as a pretty-printed JSON file."""
    try:
        with path.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False, default=str)
        logger.debug("Saved JSON to %s", path)
    except OSError as exc:
        logger.warning("Could not save JSON to %s: %s", path, exc)


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="rupyz multi-agent outreach pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Modes:
  discover   ICP extraction + lookalike discovery (no enrichment)
  enrich     Discovery + enrichment + scoring
  outreach   Daily cron: advance engagement sequences for existing leads
  full       Complete pipeline: discover → enrich → personalize → sequence
        """,
    )
    parser.add_argument(
        "--csv",
        dest="clients_csv",
        help="Path to existing-clients CSV (required for discover/full modes)",
    )
    parser.add_argument(
        "--mode",
        choices=["discover", "enrich", "outreach", "full"],
        default="full",
        help="Pipeline mode (default: full)",
    )
    parser.add_argument(
        "--config",
        dest="config_path",
        default=None,
        help="Path to config.yaml (default: ./config.yaml)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="Number of top leads per batch for outreach (default: 50)",
    )
    parser.add_argument(
        "--max-results",
        type=int,
        default=100,
        help="Max lookalike companies to discover (default: 100)",
    )
    parser.add_argument(
        "--companies-json",
        dest="companies_json",
        help="For enrich mode: path to existing discovery JSON",
    )

    args = parser.parse_args()
    config = load_config(args.config_path)
    _apply_logging_config(config)

    if args.mode in ("discover", "full") and not args.clients_csv:
        parser.error(f"--csv is required for mode '{args.mode}'")

    try:
        if args.mode == "discover":
            results = run_discover(args.clients_csv, config, max_results=args.max_results)
            print(f"\nDiscovered {len(results)} companies. Saved to logs/")

        elif args.mode == "enrich":
            if args.companies_json:
                with open(args.companies_json, encoding="utf-8") as f:
                    raw_companies = json.load(f)
            elif args.clients_csv:
                raw_companies = run_discover(args.clients_csv, config)
            else:
                parser.error("--csv or --companies-json required for enrich mode")
            enriched = run_enrich(raw_companies, config)
            print(f"\nEnriched {len(enriched)} companies. Top score: {enriched[0].get('total_score', 0) if enriched else 0}")

        elif args.mode == "outreach":
            run_outreach(config)

        elif args.mode == "full":
            run_full(args.clients_csv, config, batch_size=args.batch_size)

    except KeyboardInterrupt:
        logger.info("Pipeline interrupted by user")
        sys.exit(0)
    except Exception as exc:  # noqa: BLE001
        logger.error("Pipeline failed: %s", exc, exc_info=True)
        sys.exit(1)
