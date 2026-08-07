# Rupyz — complete project

```
rupyz_project/
├── rupyz_agent/                 YOUR backend — byte-identical, untouched
├── rupyz_studio/                the Streamlit UI (12 pages)
├── verify_backend_integrity.py  proves your agents were not modified
├── backend_manifest.json        SHA-256 of your 44 original source files
└── START_HERE.md
```

## 1. Prove nothing was changed

```bash
python verify_backend_integrity.py
```

Expected: `CHANGED : 0`, `MISSING : 0`, and

```
RESULT: backend is byte-identical to your original upload.
```

## 2. Install

```bash
pip install -r rupyz_agent/requirements.txt
pip install -r rupyz_studio/requirements.txt
```

## 3. Run

```bash
cd rupyz_studio
streamlit run app.py
```

## 4. Verify end to end (optional)

```bash
python rupyz_studio/tests/smoke_test.py
```

55 assertions against your real agents and email system, network stubbed.

---

## Every module of your project is now surfaced

| Your module | Where it appears |
|---|---|
| `agents/icp_agent.py` | New Search (CSV tab) |
| `agents/discovery_agent.py` | New Search |
| `agents/enrichment_agent.py` | New Search |
| `agents/personalization_agent.py` | New Search ("Generate outreach copy"), Leads |
| `agents/engagement_agent.py` | Leads, Outreach |
| `agents/handoff_agent.py` | Leads ("Check handoff"), Outreach ("Handoff scan") |
| `scoring/scoring_engine.py` | Scoring page, New Search results |
| `email_system/manager.py` | Email Ops — queue, process, send |
| `email_system/store.py` | Email Ops — message listings, status counts |
| `email_system/tracking.py` | Email Ops — lifecycle history per message |
| `email_system/queue.py` | Email Ops — pending / due counters |
| `email_system/validation.py` | Email Ops — Validate addresses tab |
| `email_system/generation.py` | Email Ops — Compose tab, "Score draft" |
| `email_system/smtp_client.py` | Email Ops — via the manager |
| `email_system/inbound_store.py` | Inbox — conversations and replies |
| `email_system/mail_poller.py` | Inbox — "Poll inbox now" |
| `email_system/imap_client.py` | Inbox — via the poller |
| `email_system/email_parser.py` | Inbox — cleaned reply text |
| `email_system/thread_matcher.py` | Inbox — thread linkage |
| `email_system/inbound.py` | Inbox — via the poller |
| `config_loader.py` | API Settings — environment panel |
| `pipeline.py` | New Search (`_insert_lead`, `_enrich_async`) |

Your `engagement_agent` already routed email through `EmailManager` when
`email.route_through_manager` is true. Email Ops surfaces that same queue — it
is not a second mail path.
