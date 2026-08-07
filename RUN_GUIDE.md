# Rupyz — step-by-step run guide

Two goals, in order:

- **Part A** — run a search, get leads, save the Excel file. No email needed.
- **Part B** — turn on email so outreach actually sends and replies come back.

Do Part A first. It proves the pipeline works before email adds variables.

---

# Part A — search → leads → Excel

## Step 1. Check Python

```bash
python --version
```

Needs **3.10 or newer**. On Windows use `py --version`, and `py -3.12` in place
of `python` below if you have several versions.

## Step 2. Unzip

```
rupyz_project/
├── rupyz_agent/     your backend
├── rupyz_studio/    the app
└── verify_backend_integrity.py
```

Keep this layout. The app finds your backend by looking one folder up.

## Step 3. Confirm your backend is untouched

```bash
cd rupyz_project
python verify_backend_integrity.py
```

Expect `CHANGED : 0`, `MISSING : 0`, and a line saying the backend is
byte-identical to your upload.

## Step 4. Create a virtual environment

**Windows**

```bat
python -m venv .venv
.venv\Scripts\activate
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Your prompt should now start with `(.venv)`.

## Step 5. Install both requirement sets

```bash
pip install --upgrade pip
pip install -r rupyz_agent/requirements.txt
pip install -r rupyz_studio/requirements.txt
```

Takes 2–4 minutes. Ignore warnings about scripts not being on PATH.

### Why the backend requirements are needed

You are not running `pipeline.py`, but you *are* running its code. Streamlit
imports your agents into the same Python process and calls them directly, so the
agents' own dependencies must be installed:

| Package | Imported by |
|---|---|
| `PyYAML` | `config_loader.py` — reads `config.yaml` |
| `openai` | `icp_agent`, `personalization_agent`, `engagement_agent`, `handoff_agent` |
| `requests` | `discovery_agent`, `enrichment_agent`, `engagement_agent` |
| `beautifulsoup4` | `enrichment_agent` — parses company websites |
| `SQLAlchemy` | `models/lead.py` |

`rupyz_studio/requirements.txt` only covers the UI itself — Streamlit, pandas,
plotly, openpyxl, cryptography. Install the studio set alone and the app will
start, but every agent call fails with `No module named 'yaml'`, then
`'openai'`, then `'requests'`.

### Optional: a slimmer install

Your `requirements.txt` also pulls in development tools the app never uses —
`pytest`, `black`, `ruff`, `mypy`, `alembic`, `reportlab`, and `lxml` (the
enrichment agent uses Python's built-in `html.parser`). If you want the smallest
working install, this is verified sufficient for all 13 backend modules:

```bash
pip install openai requests beautifulsoup4 PyYAML SQLAlchemy
pip install -r rupyz_studio/requirements.txt
```

Use the full file if you also want to run your own `tests/` with pytest.

## Step 6. Start the app

```bash
cd rupyz_studio
streamlit run app.py
```

A browser opens at <http://localhost:8501>. Leave this terminal running — closing
it stops the app. Stop with `Ctrl+C`.

Check the sidebar. **Agent backend** should have a green dot. If it is red, stop
and see Troubleshooting.

## Step 7. Add your API keys

Go to **API Settings**.

Under **Discovery & AI**:

| Field | Value |
|---|---|
| OpenAI API Key | `sk-...` from platform.openai.com |
| SERP API Key | 64-character key from serpapi.com |
| OpenAI Model | `gpt-4o` (or `gpt-4o-mini` to spend less) |

Press **Save & test**. You want two green "Connected" panels.

> Your `.env` file is **not** read — nothing in the project calls
> `load_dotenv()`. Keys entered here are encrypted into
> `rupyz_studio/data/.credentials.enc` and pushed into the environment when an
> agent runs. This is the reliable path.

## Step 8. Run your first search

Go to **New Search** → **Manual targeting** tab.

Start small so you spend few credits:

| Field | Value for a first test |
|---|---|
| Industry | FMCG |
| Category | Snacks |
| Subcategory | leave blank |
| State | Madhya Pradesh |
| City | Indore |
| Pincode | blank |
| Radius | 0 |
| **Maximum results** | **10** |
| Enrichment workers | 3 |
| Enable enrichment | ✅ on |
| Run in parallel | ✅ on |
| Save to lead database | ⬜ **off for now** |
| Generate outreach copy | ⬜ off |
| Run label | `Test run 1` |

Press **Start search**.

You will see the progress bar move through five stages, a live log of what the
agents are printing, counters for companies found and enriched, and a **Cancel**
button that stops after the current step and keeps whatever was found.

A 10-result run takes roughly 2–5 minutes. Most of it is enrichment fetching
each company's website, jobs and news.

## Step 9. Read the results

When it finishes you get metric cards, then a grid you can sort, filter, search
and paginate. Select rows to expand full detail — the four score dimensions, the
pain signals that drove them, contacts, and the raw score breakdown.

Scores are 0–100: fit + pain + reachability + timing, 25 points each.

## Step 10. Save the Excel file

Two ways, both above the grid:

**Download straight to your computer** — press **Excel (.xlsx)**. It lands in
your browser's Downloads folder. CSV and JSON sit next to it.

**Keep a copy inside the app** — press **Save all to Downloads**. This writes
all three formats into `rupyz_studio/data/runs/<run-id>/` and registers them on
the **Downloads** page, so you can fetch them again next week.

The workbook has three sheets:

| Sheet | Contents |
|---|---|
| Summary | Your search parameters and run stats |
| Leads | One row per company — frozen header, autofilter, data bars on score, colour scales on the four sub-scores, clickable websites |
| Breakdown | Leads by tier and category with percentage shares |

Open it, use the filter arrows, sort by Score. That is your deliverable.

## Step 11. Confirm it was recorded

**Search History** shows the run. **Dashboard** now has numbers. From History you
can reload a run into the results view or rebuild its exports later — no API
credits spent again.

**Part A is done.** You have leads in Excel.

---

# Part B — email

Only start this once Part A works.

## Step 12. Understand the flow

```
New Search (Save to lead DB + Generate copy)
        ↓  leads land in rupyz_leads.db with AI-written email copy
Outreach → Run outreach tick
        ↓  engagement_agent fires step 1 for each lead
        ↓  because route_through_manager: true, it goes through EmailManager
Email Ops → the queue, the sends, the lifecycle
        ↓
Inbox → Poll → replies come back and get matched to threads
```

Email Ops is not a separate mail system. It is a window onto the queue your
sequences already write into.

## Step 13. Get an app password

**Gmail:** your normal password will not work. Turn on 2-Step Verification, then
create an App Password at <https://myaccount.google.com/apppasswords>. You get a
16-character string — that is your SMTP and IMAP password.

**SendGrid / SES / Mailgun:** use the API key as the password, and the provider's
host.

## Step 14. Enter the email settings

**API Settings** → **Outbound email (SMTP)**:

| Field | Gmail example |
|---|---|
| SMTP Host | `smtp.gmail.com` |
| SMTP Port | `587` |
| SMTP User | `outreach@yourdomain.com` |
| SMTP Password | the 16-character app password |

**Inbound email (IMAP)** — only if you want replies pulled in:

| Field | Value |
|---|---|
| IMAP User | usually the same address |
| IMAP Password | the same app password |

Press **Save keys**.

## Step 15. Test safely with dry run FIRST

Open `rupyz_agent/config.yaml` and set:

```yaml
email:
  dry_run: true
```

Save, then restart the app (`Ctrl+C`, `streamlit run app.py`).

Dry run means the queue, validation, scoring, tracking and retry logic all run
for real, but **no socket opens and nothing is delivered**. This is how you test
without emailing a real prospect by accident.

## Step 16. Send a test email through the queue

**Email Ops** → **Compose** tab:

- Recipient: **your own address**
- Campaign: `test`
- Subject: `Quick idea for your distributor network`
- Body: two or three sentences

Press **Score draft** first. You get the spam score, personalisation score and a
suggested subject — all from your own `generation` module. High spam score means
too many exclamation marks and words like FREE.

Press **Queue email**. Then in the queue panel press **Process queue**.

You should see `claimed: 1, sent: 1, failed: 0`. Switch to the **Messages** tab,
open the message, and read its lifecycle: queued → sending → sent, with
timestamps from `EmailTracker`.

Also try the **Validate addresses** tab — paste a good address, an `info@` one
and a `@mailinator.com` one, and watch your own rules flag role-based and
disposable domains.

## Step 17. Go live

When the dry run looks right, set `dry_run: false` in `config.yaml`, restart, and
repeat Step 16 with your own address. A real email should arrive.

Start with a tiny `daily_outreach_limit` in `config.yaml` — try `5` — before
pointing this at real prospects.

## Step 18. Run outreach on real leads

Re-run **New Search**, this time with:

- **Save to lead database** ✅
- **Generate outreach copy** ✅ (this calls your personalization agent — it uses
  OpenAI credits, one call per saved lead)

Then **Leads** — confirm companies are there and have email addresses. Many
discovered companies will not have one; that is normal, reachability scoring
reflects it.

Then **Outreach** → check the channel readiness dots → set the daily limit →
**Run outreach tick**. Step 1 emails fire and appear in Email Ops.

## Step 19. Collect replies

**Inbox** → **Poll inbox now**. Unread replies are fetched, parsed, stripped of
quoted history, matched to the outbound thread, and the original email is marked
`replied`.

To classify sentiment, go to **Leads**, open the lead, paste the reply into "Log
an inbound reply" — that runs your `classify_reply()`.

## Step 20. Hand off

**Outreach** → **Run handoff scan**. Qualified leads get a dossier with AI talking
points posted to Slack and your CRM, if those are configured in `config.yaml`.

---

# Daily use

```bash
cd rupyz_project
.venv\Scripts\activate        # Windows
source .venv/bin/activate     # macOS / Linux
cd rupyz_studio
streamlit run app.py
```

---

# Costs

| Action | Spends |
|---|---|
| Manual search | SERP credits ≈ 25–30 searches per run |
| Enrichment | ~2 SERP calls per company |
| CSV/ICP mode | 1 OpenAI call per run |
| Generate outreach copy | 1 OpenAI call per saved lead |
| Reply classification | 1 OpenAI call per reply |
| Handoff scan | 1 OpenAI call per qualified lead |

Manual targeting spends no OpenAI credits at all unless you tick "Generate
outreach copy".

---

# Troubleshooting

**Sidebar "Agent backend" is red**

```bash
# Windows
set RUPYZ_BACKEND_PATH=C:\full\path\to\rupyz_project\rupyz_agent
# macOS / Linux
export RUPYZ_BACKEND_PATH=/full/path/to/rupyz_project/rupyz_agent
```

Then restart.

**"History database could not be created"** — the project sits on OneDrive, a
network share, or another volume SQLite cannot use. Point the data folder
somewhere local:

```bash
set RUPYZ_STUDIO_DATA_DIR=C:\rupyz_data
```

**"API key was rejected"** — re-paste the key in API Settings and press Test
Connection. Watch for a trailing space.

**Discovery returns nothing** — category too narrow, or SERP credits exhausted.
Clear the city, widen the category, check API Settings.

**Search is slow** — expected. Each company means a website fetch, a jobs search
and a news search, with a deliberate delay between calls. Lower Maximum results.

**Email Ops says SMTP not configured** — fill all four SMTP fields in API
Settings, then restart the app.

**Inbox "Poll" is greyed out** — add an account under `inbound.accounts` in
`config.yaml` and set IMAP User and IMAP Password in API Settings.

**Nothing sends but the queue says sent** — `dry_run: true` is still set in
`config.yaml`.

**Verify everything at once**

```bash
python rupyz_studio/tests/smoke_test.py
```

55 checks against your real agents and email system, no network, no credits.
