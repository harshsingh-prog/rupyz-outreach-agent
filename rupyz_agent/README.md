# rupyz Multi-Agent Outreach System

A production-ready Python-based multi-agent pipeline that automates B2B outreach for [rupyz](https://rupyz.com) — a B2B e-commerce and field-sales automation platform for FMCG/CPG brands in India.

---

## Architecture

```
clients.csv
    │
    ▼
┌─────────────┐
│  icp_agent  │  ← GPT-4o analyses existing clients → ICP profile JSON
└──────┬──────┘
       │
       ▼
┌──────────────────┐
│ discovery_agent  │  ← SERP API queries → raw lookalike company list
└────────┬─────────┘
         │
         ▼
┌───────────────────┐
│ enrichment_agent  │  ← Website fetch + SERP news/jobs → pain/timing signals
└────────┬──────────┘         + 4 sub-scores (fit / pain / reachability / timing)
         │
         ▼
┌────────────────────────┐
│ personalization_agent  │  ← GPT-4o → 6 channel-specific messages per persona
└──────────┬─────────────┘
           │
           ▼
┌───────────────────┐
│ engagement_agent  │  ← 14-day sequence: email→LinkedIn→WhatsApp→voice→breakup
└────────┬──────────┘         SQLite DB tracks state per lead
         │
         ▼
┌──────────────┐
│ handoff_agent│  ← Qualification check → HubSpot/Zoho task + Slack dossier
└──────────────┘
```

---

## Setup

### 1. Clone and install

```bash
git clone <repo>
cd rupyz_agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment variables

Copy and fill in:

```bash
cp .env.example .env
# Edit .env with your actual keys
```

Required variables:

| Variable | Description |
|---|---|
| `OPENAI_API_KEY` | OpenAI API key (GPT-4o) |
| `SERP_API_KEY` | SerpAPI key for Google searches |
| `SMTP_HOST` | SMTP server (e.g. `smtp.gmail.com`) |
| `SMTP_PORT` | SMTP port (usually `587`) |
| `SMTP_USER` | Sender email address |
| `SMTP_PASSWORD` | Email password or app password |
| `SLACK_WEBHOOK_URL` | Slack incoming webhook for dossier notifications |
| `HUBSPOT_API_KEY` | HubSpot API key (or set `CRM_PROVIDER=zoho` + Zoho creds) |

Optional:

| Variable | Description |
|---|---|
| `WHATSAPP_BSP_API_KEY` | BSP API key (Gupshup/Interakt/Wati) |
| `WHATSAPP_BSP_URL` | BSP endpoint URL |
| `LINKEDIN_AUTOMATION_WEBHOOK` | Webhook for LinkedIn automation (Phantombuster etc.) |
| `VOICE_WEBHOOK_URL` | Dialler webhook for voice call tasks |
| `CRM_PROVIDER` | `hubspot` (default) or `zoho` |

### 3. Initialise the database

```bash
python models/lead.py init
```

---

## Usage

### Full pipeline (recommended)

```bash
python pipeline.py --csv data/sample_clients.csv --mode full --batch-size 50
```

### Modes

| Mode | Description |
|---|---|
| `full` | End-to-end: ICP → discover → enrich → personalise → start sequences |
| `discover` | ICP extraction + SERP discovery only (no enrichment) |
| `enrich` | Enrich an existing discovery JSON file |
| `outreach` | Daily cron tick: advance sequences + run handoff scan |

### Daily cron (outreach tick)

```bash
# Add to crontab for 9 AM daily execution:
0 9 * * * cd /path/to/rupyz_agent && python pipeline.py --mode outreach
```

### Individual agents (standalone)

```bash
# Extract ICP
python agents/icp_agent.py data/sample_clients.csv --output logs/icp.json

# Discover lookalikes
python agents/discovery_agent.py logs/icp.json --max 50 --output logs/discovery.json

# Enrich a company
python agents/enrichment_agent.py logs/company.json --output logs/enriched.json

# Personalise messages
python agents/personalization_agent.py logs/enriched.json --persona founder

# Run sequence for a lead
python agents/engagement_agent.py <lead_id>

# Classify a reply
python agents/engagement_agent.py dummy_id --classify "Sounds interesting, can we set up a demo?"

# Check and handoff a lead
python agents/handoff_agent.py --lead-id <lead_id>

# Scan all leads for handoff
python agents/handoff_agent.py --scan-all
```

---

## File Structure

```
rupyz_agent/
├── agents/
│   ├── __init__.py
│   ├── icp_agent.py              # ICP extraction (GPT-4o)
│   ├── discovery_agent.py        # Lookalike brand SERP discovery
│   ├── enrichment_agent.py       # Signal enrichment + scoring
│   ├── personalization_agent.py  # GPT-4o message generation (6 channels × 5 personas)
│   ├── engagement_agent.py       # 14-day sequence + SQLite state machine
│   └── handoff_agent.py          # Qualification + CRM/Slack handoff
├── models/
│   ├── __init__.py
│   └── lead.py                   # SQLAlchemy Lead + SequenceLog models
├── data/
│   └── sample_clients.csv        # Sample existing-client data
├── logs/                         # Auto-created; pipeline logs + JSON artifacts
├── pipeline.py                   # Main orchestration pipeline
├── config.yaml                   # All settings (secrets via env vars)
├── requirements.txt
└── README.md
```

---

## Scoring

Each lead receives a **0–100 total_score** composed of four sub-scores:

| Sub-score | Weight | What it measures |
|---|---|---|
| `fit_score` | 0–25 | Product-market fit (category, distribution network evidence) |
| `pain_score` | 0–25 | Depth of detectable operational pain (keyword signals) |
| `reachability_score` | 0–25 | Contact info quality (emails, LinkedIn, DM mentions) |
| `timing_score` | 0–25 | Funding, expansion, hiring signals |

Leads are sorted by `total_score` and only those above `scoring_thresholds.min_total_score` (default: 30) are pushed into the outreach sequence.

---

## Outreach Sequence

| Day | Channel | Condition |
|---|---|---|
| 1 | Email (AIDA format) | Always (if email available) |
| 3 | LinkedIn connection request | Always (if LinkedIn URL + webhook) |
| 5 | LinkedIn follow-up message | Only if connected |
| 7 | WhatsApp | Only if phone available + opted-in |
| 10 | Voice call task | Only if all above = no response |
| 14 | Final breakup email | Always (if email available) |

Sequence pauses immediately when a positive reply is received and handoff is triggered.

---

## Handoff Qualification Criteria

A lead is handed off when **any** of the following is true:

1. `reply_sentiment == "positive"`
2. `pain_score > 70` AND `reply_sentiment == "positive"`
3. Reply text contains: *interested, demo, call, pricing, how does it work, tell me more, features, integration, connect, discuss, schedule, meeting, trial, pilot*

On qualification:
- Creates a CRM task (HubSpot or Zoho)
- Posts a full lead dossier to Slack (Block Kit format) including GPT-4o-generated demo talking points

---

## Personas

| Persona key | Title | Hook angle |
|---|---|---|
| `founder` | Founder / CEO / MD | "Your distributors are running your growth — are you running them?" |
| `sales_head` | VP Sales / NSM | "What if you knew your secondary sales number by 9 AM every day?" |
| `dist_head` | Distribution Head | "How much scheme money leaked last quarter — do you know exactly?" |
| `finance` | CFO / Finance Head | "Your Tally already has the data — rupyz just makes it live." |
| `digital` | IT / Digital Head | "Native Tally sync, REST API, zero custom code from your team." |
