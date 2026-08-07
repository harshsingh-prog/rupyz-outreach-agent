"""
End-to-end smoke test against the REAL rupyz_agent backend.

Only the network boundary is stubbed — the SERP endpoint, page fetching and
SMTP transport. Every other line of agent code runs for real: query building,
dedup, the scoring schema, the email queue, validation and generation.

Run from anywhere:

    python rupyz_studio/tests/smoke_test.py
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
os.environ["RUPYZ_BACKEND_PATH"] = str(ROOT / "rupyz_agent")
os.environ.setdefault("RUPYZ_STUDIO_DATA_DIR", tempfile.mkdtemp(prefix="rupyz_smoke_"))
os.environ["RUPYZ_DB_PATH"] = os.path.join(os.environ["RUPYZ_STUDIO_DATA_DIR"], "rupyz_leads.db")
os.environ.setdefault("SERP_API_KEY", "test-serp-key")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-key")
sys.path.insert(0, str(ROOT / "rupyz_studio"))

import logging
logging.basicConfig(level=logging.WARNING, format="%(levelname)-8s %(name)s: %(message)s")

IGNORE_SUFFIXES = (".pyc", ".db", ".db-journal")


def _digest(root: Path) -> dict[str, str]:
    """SHA-256 every tracked backend source file."""
    out: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(p in ("__pycache__", ".venv") for p in rel.parts):
            continue
        if path.name.endswith(IGNORE_SUFFIXES) or rel.parts[0] == "logs":
            continue
        out[str(rel).replace("\\", "/")] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


_BASELINE = _digest(ROOT / "rupyz_agent")

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    """Record and print one assertion."""
    print(f"{'PASS' if condition else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    if not condition:
        failures.append(name)


# ---------------------------------------------------------------------------
print("\n=== 1. Adapter imports the real backend ===")
from backend_adapter import loader

status = loader.probe()
check("backend located", status.available, str(status.root))
check("all modules import", status.healthy, status.message)

# ---------------------------------------------------------------------------
print("\n=== 2. Stub ONLY the network boundary ===")
disc = loader.load("agents.discovery_agent")
enr = loader.load("agents.enrichment_agent")

FAKE_SERP = [
    {"title": f"Brand {i} | Leading Namkeen Manufacturer",
     "link": f"https://brand{i}.example.com",
     "snippet": "FMCG snacks brand with a distributor network across Indore. "
                "Hiring area sales manager. Orders on WhatsApp, Tally only."}
    for i in range(1, 9)
]
disc._serp_search = lambda q, k, num=10: FAKE_SERP
enr._get_page_text = lambda url: (
    "Contact sales@brandfoods.co.in or priya.nair@brandfoods.co.in. "
    "We use Tally and take orders on WhatsApp. Our distributor network spans "
    "400 dealers. Hiring an ASM for beat planning. Founder: Ramesh Gupta.")
enr._serp_jobs_search = lambda name, key: "area sales manager distributor beat plan"
enr._serp_news_search = lambda name, key: [
    {"title": f"{name} raises Series A", "snippet": "expansion into new territories"}]
enr.REQUEST_DELAY = 0
disc.REQUEST_DELAY = 0
check("network boundary stubbed", True)

# ---------------------------------------------------------------------------
print("\n=== 3. ICP synthesis from the manual form ===")
from backend_adapter import icp as icp_adapter
from backend_adapter.models import SearchParams

params = SearchParams(
    mode="manual", industry="FMCG", category="Snacks", subcategory="Namkeen",
    state="Madhya Pradesh", city="Indore", pincode="452001", radius_km=25,
    max_results=8, enable_enrichment=True, run_parallel=False, concurrency=3,
    save_to_leads_db=True, generate_messages=False, label="Smoke test run",
)
profile = icp_adapter.synthesize_icp(params)
check("icp has categories", bool(profile["top_categories"]), str(profile["top_categories"][:3]))
check("real query builder accepts it", len(disc._build_queries(profile)) > 10,
      f"{len(disc._build_queries(profile))} queries")

# ---------------------------------------------------------------------------
print("\n=== 4. Full search run through the job runner ===")
from services.search_service import build_search_job

job = build_search_job(params, {"openai_api_key": "sk-test-key",
                                "serp_api_key": "test-serp-key"}).start()
deadline = time.time() + 180
while time.time() < deadline and not job.snapshot().finished:
    time.sleep(0.02)
snap = job.snapshot()
result = snap.result
check("run completed", snap.status == "completed" and result is not None, snap.status)
log_text = " | ".join(e.message for e in job.log_entries)
check("every stage announced",
      all(t in log_text for t in ("Searching the web", "Enriching", "Saving results")))
check("agents' own logs surfaced", "Discovery complete" in log_text and "scored" in log_text)

if result is not None:
    top = result.companies[0] if result.companies else {}
    check("companies discovered", result.total_found > 0, f"{result.total_found}")
    check("companies enriched", result.enriched_count > 0, f"{result.enriched_count}")
    check("real scoring engine ran", "score_breakdown" in top, f"score={top.get('total_score')}")
    check("contacts extracted", bool(top.get("contact_emails")))
    check("leads written via pipeline._insert_lead", result.leads_inserted > 0,
          f"{result.leads_inserted}")

# ---------------------------------------------------------------------------
print("\n=== 5. History, exports, lead reads ===")
from database.repository import get_repository
from services.export_service import export_run
from services.search_service import load_run_results
from utils.excel import WorkbookMeta

repo = get_repository()
check("run row created", len(repo.list_runs(limit=5)) >= 1)
check("results reloadable", bool((load_run_results(result.run_id) or {}).get("companies")))
written = export_run(result.run_id, result.companies,
                     meta=WorkbookMeta(run_id=result.run_id, title=params.label),
                     filename_stem="smoke")
check("three exports written", len(written) == 3, str([w.kind for w in written]))
import openpyxl
wb = openpyxl.load_workbook(next(w for w in written if w.kind == "xlsx").path)
check("workbook sheets", wb.sheetnames == ["Summary", "Leads", "Breakdown"], str(wb.sheetnames))
check("autofilter + freeze", bool(wb["Leads"].auto_filter.ref) and wb["Leads"].freeze_panes == "A2")

from backend_adapter import leads as leads_adapter
check("lead stats readable", leads_adapter.lead_statistics()["total"] > 0)

# ---------------------------------------------------------------------------
print("\n=== 6. email_system — outbound queue (SMTP stubbed via dry-run) ===")
from backend_adapter import email as email_adapter
from email_system.smtp_client import SMTPClient, SMTPConfig

manager = email_adapter.get_manager()
manager.settings["dry_run"] = True
manager._smtp_client = SMTPClient(config=SMTPConfig(
    host="localhost", port=587, user="test@rupyz.local", password="x", dry_run=True))

queued = email_adapter.queue_email(
    "owner@brandfoods.co.in", "Quick idea for your distributor network",
    "Hi, noticed you take orders on WhatsApp. Worth a look?", campaign="smoke")
check("EmailManager.queue_email", queued.get("queued") is True, queued.get("message_id", ""))
check("manager returned its own scores",
      queued.get("spam_score") is not None or queued.get("personalization_score") is not None)
check("EmailManager.stats", email_adapter.outbound_stats().get("queued", 0) >= 1)
check("EmailQueue.pending_count", email_adapter.pending_count() >= 1)
rows = email_adapter.list_by_status("queued", 10)
check("EmailStore.list_by_status", len(rows) >= 1)
check("EmailTracker.history", isinstance(email_adapter.message_history(rows[0]["message_id"]), list))
tick = email_adapter.process_queue(10)
check("EmailManager.process_queue", tick.get("sent", 0) >= 1, str(tick))
check("message reached sent", email_adapter.outbound_stats().get("sent", 0) >= 1)
check("campaigns discovered", "smoke" in email_adapter.campaigns())

print("\n=== 7. email_system — validation and generation ===")
check("valid address accepted",
      email_adapter.validate_address("owner@brandfoods.co.in").get("valid") is True)
check("disposable domain detected",
      email_adapter.validate_address("x@mailinator.com").get("is_disposable") is True)
check("role address detected",
      email_adapter.validate_address("info@brandfoods.co.in").get("is_role_based") is True)
check("malformed rejected", email_adapter.validate_address("nope").get("valid") is False)
scores = email_adapter.score_draft("FREE!!! ACT NOW", "Click here now!!! Buy now!!!")
check("generation.spam_score", scores.get("spam_score") is not None, str(scores.get("spam_score")))
check("generation.improve_subject", "improved_subject" in scores)
check("generation.personalization_score", "personalization_score" in scores)

print("\n=== 8. email_system — inbound ===")
counts = email_adapter.inbound_counts()
check("InboundStore counts", set(counts) >= {"inbound_emails", "conversations"}, str(counts))
check("conversations readable", isinstance(email_adapter.conversations(10), list))
check("replies readable", isinstance(email_adapter.recent_replies(10), list))
inbound_cfg = email_adapter.inbound_configured()
check("inbound config read", "accounts" in inbound_cfg,
      f"accounts={len(inbound_cfg['accounts'])} ready={inbound_cfg['any_ready']}")

print("\n=== 9. Scoring schema ===")
from backend_adapter import scoring as scoring_adapter
overview = scoring_adapter.schema_overview()
check("schema available", overview.get("available") is True, str(overview.get("signal_counts")))
check("thresholds read", scoring_adapter.thresholds().get("min_total_score") is not None)

# ---------------------------------------------------------------------------
print("\n=== 10. Error translation ===")
from utils.errors import classify

for exc, expected in [
    (Exception("Error code: 401 - invalid_api_key"), "invalid_api_key"),
    (Exception("Error code: 429 - Rate limit reached"), "rate_limited"),
    (Exception("insufficient_quota: billing hard limit"), "quota_exceeded"),
    (Exception("HTTPSConnectionPool: Max retries exceeded"), "network_error"),
    (ValueError("SERP_API_KEY environment variable not set"), "missing_serp_key"),
    (RuntimeError("totally novel failure"), "unexpected_error"),
]:
    friendly = classify(exc)
    check(f"classify {expected}", friendly.code == expected, friendly.code)
    check(f"  {expected} has an action", len(friendly.action) > 10)

# ---------------------------------------------------------------------------
print("\n=== 11. Backend integrity — no file modified ===")
after = _digest(ROOT / "rupyz_agent")
changed = sorted(k for k in _BASELINE if k in after and _BASELINE[k] != after[k])
missing = sorted(k for k in _BASELINE if k not in after)
added = sorted(k for k in after if k not in _BASELINE)
check("no backend source file changed", not changed, str(changed[:5]))
check("no backend source file missing", not missing, str(missing[:5]))
check("no backend source file added", not added, str(added[:5]))

print("\n" + "=" * 62)
if failures:
    print(f"{len(failures)} FAILURE(S): {failures}")
    sys.exit(1)
print("ALL CHECKS PASSED")
