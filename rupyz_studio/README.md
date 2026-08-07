# Rupyz Studio

A production Streamlit application wrapped around the existing **rupyz_agent**
multi-agent pipeline.

> **The backend is not modified.** Rupyz Studio contains no agent logic, no
> prompts, no SERP queries, no email templates and no scoring rules. It imports
> `rupyz_agent` and calls its functions. Every backend touchpoint lives in
> `backend_adapter/`. Run `python ../verify_backend_integrity.py` to confirm.

---

## Quick start

```bash
# Layout (already correct in the zip)
#   rupyz_project/
#   ├── rupyz_agent/     <- your backend, byte-identical
#   └── rupyz_studio/    <- this app

pip install -r ../rupyz_agent/requirements.txt
pip install -r requirements.txt

streamlit run app.py
```

Open <http://localhost:8501> → **API Settings** → paste your OpenAI and SerpAPI
keys → **Save & test** → run a search.

Your CLI is unaffected:

```bash
cd ../rupyz_agent && python pipeline.py --csv data/sample_clients.csv --mode full
```

---

## The 12 pages

| Page | Purpose | Backend it drives |
|---|---|---|
| **Dashboard** | KPIs, trend, funnel, category mix, API usage | history DB + `engagement_agent` |
| **New Search** | Run the pipeline — progress, cancel, grid, exports | `icp_agent` → `discovery_agent` → `enrichment_agent` → `scoring_engine` |
| **Leads** | Lead database; sequences, replies, handoff | `engagement_agent`, `handoff_agent`, `personalization_agent` |
| **Outreach** | Daily sequence tick and handoff scan | `engagement_agent.run_sequence`, `handoff_agent.scan_and_handoff_all` |
| **Email Ops** | Outbound queue, lifecycle, compose, validate | `EmailManager`, `EmailStore`, `EmailTracker`, `EmailQueue`, `validation`, `generation` |
| **Inbox** | Replies ingested over IMAP, threaded | `MailPoller`, `InboundStore`, `ThreadMatcher`, `InboundProcessor` |
| **Scoring** | Live view of the scoring schema | `scoring.scoring_engine.ScoringEngine` |
| **Search History** | Every run stored, reloadable, re-exportable | Studio history DB |
| **Downloads** | Exported workbooks and datasets | — |
| **Logs** | Live agent output, backend log files, app events | root logging + `logs/pipeline.log` |
| **API Settings** | Encrypted key vault, connection tests | `config_loader` via `os.environ` |
| **About** | Backend health, agent inventory, scoring model | live import probe |

### A note on the email system

Your `engagement_agent` **already** routes outreach through `EmailManager`
whenever `email.route_through_manager` is true in `config.yaml` — see
`engagement_agent._get_email_manager()`. The email system has been live since
day one; what was missing was *visibility*. Email Ops and Inbox surface the same
queue and tables your sequences already write into. There is no second, parallel
mail path.

---

## Architecture

```
app.py                  router — declares the page graph, nothing else
pages/                  rendering only; never imports an agent
components/             layout, metrics, charts, tables, console, forms, feedback
services/               credentials, connection tests, jobs, search, exports, analytics
backend_adapter/   *    the ONLY module tree that imports rupyz_agent
database/               the Studio's own SQLite history (separate DB file)
utils/                  error translation, formatting, validation, Excel writer
config/                 settings, constants, design system
```

### The adapter boundary

| Adapter module | Backend it calls |
|---|---|
| `icp.py` | `agents.icp_agent.extract_icp` |
| `discovery.py` | `agents.discovery_agent.discover_lookalikes` |
| `enrichment.py` | `agents.enrichment_agent.enrich_company`, `pipeline._enrich_async` |
| `leads.py` | `engagement_agent.*`, `handoff_agent.*`, `personalization_agent.*`, `pipeline._insert_lead` |
| `email.py` | `email_system.EmailManager/EmailStore/EmailTracker/EmailQueue/InboundStore/MailPoller`, `validation.*`, `generation.*` |
| `scoring.py` | `scoring.scoring_engine.get_engine` (read-only) |
| `config_bridge.py` | `config_loader.get_config` / `get_discovery_settings` / `get_email_settings` / … |

Progress reporting works by **listening to the agents' own log records** — the
discovery agent already logs `[3/25] Searching: …` and the enrichment agent logs
`… scored → 74/100 …`. A logging handler translates those into a progress bar.
Nothing was added to the agents to make this work.

---

## How credentials are handled

Resolution order, highest trust first:

1. **`st.secrets`** — deployment-managed, read-only in the UI.
2. **Encrypted vault** — Fernet (AES-128-CBC + HMAC) at `data/.credentials.enc`,
   key at `data/.vault.key` with owner-only permissions.
3. **Environment** — existing `OPENAI_API_KEY` / `SERP_API_KEY`, including
   anything the backend's `.env` already loaded.

Keys are **never** written into `config.yaml` or `.env`. Before an agent runs,
resolved values are exported to `os.environ` — precisely where `config_loader`
resolves its `${ENV_VAR}` placeholders from.

---

## Error handling

No traceback ever reaches the browser. `utils/errors.py` classifies every
exception into a title, a plain-language explanation and a concrete next step:
invalid key, quota exhausted, rate limited, no internet, SERP failure, OpenAI
failure, database busy, permission denied, and a safe fallback. The full
traceback is kept in the Logs page and a collapsed expander.

---

## Cancellation

Searches run on a background thread. **Cancel** sets a `threading.Event` the
adapter checks between backend calls — nothing is killed mid-write. Companies
found before the cancel are kept, saved to history and exportable.

---

## Excel output

`utils/excel.py` builds a three-sheet workbook with openpyxl: **Summary** (run
parameters and stats), **Leads** (frozen header, autofilter, banded rows, data
bars on the total score, colour scales on the four sub-scores, clickable links)
and **Breakdown** (leads by tier and category with percentage shares).

---

## Configuration

| Variable | Purpose |
|---|---|
| `RUPYZ_BACKEND_PATH` | Absolute path to the `rupyz_agent` folder |
| `RUPYZ_STUDIO_DATA_DIR` | Relocate the writable data directory |
| `OPENAI_API_KEY`, `SERP_API_KEY` | Read by the agents; set by the UI at call time |
| `RUPYZ_DB_PATH` | Backend lead database (your own variable) |

Read from your `config.yaml`, never written: `discovery.*`,
`scoring_thresholds.*`, `daily_outreach_limit`, `enrichment_concurrency`,
`email.*`, `inbound.*`, `smtp.*`.

> **Synced folders.** SQLite cannot run on some network or cloud-synced volumes.
> If the app reports the history database could not be created, set
> `RUPYZ_STUDIO_DATA_DIR` to a local folder.

---

## Verifying the install

```bash
python tests/smoke_test.py
```

55 assertions against the **real** agents, with only the network boundary
stubbed (SERP, page fetch, SMTP dry-run). Covers adapter import, ICP synthesis
against your real query builder, a full job-runner run, the real scoring engine,
history, all three export formats, lead reads, the email queue end to end
(`queue_email` → `process_queue` → `sent`), validation, generation scoring,
inbound stores, error translation, and a SHA-256 integrity check over every
backend source file.

---

## Troubleshooting

**"Agent backend not found"** — set `RUPYZ_BACKEND_PATH` to the folder holding
`agents/` and `config_loader.py`, then restart.

**Email Ops shows "SMTP not configured"** — set `smtp.host`, `smtp.user` and
`smtp.password` in `config.yaml` or the matching environment variables.

**Inbox "Poll" is disabled** — add `inbound.accounts` in `config.yaml` with
`IMAP_USER` / `IMAP_PASSWORD` set.

**Discovery returns nothing** — category too narrow or SERP plan exhausted.

**Slow runs** — enrichment fetches each website, a jobs search and a news search
with a polite delay. Lower Max Results, or enable "Run in parallel".
