# Rupyz AI Outreach Automation Pipeline — Setup Guide

**File:** `rupyz_outreach_workflow.json`  
**n8n Version:** 1.x (tested against n8n ≥ 1.20)  
**Timezone:** Asia/Kolkata (IST)  
**Pipeline purpose:** Fully automated B2B outreach for rupyz — discovers FMCG/CPG brands in India, enriches leads, scores them, generates persona-specific multi-channel messages, and runs a 10-day automated sequence.

---

## Architecture Overview

```
TRIGGERS (Manual / Daily 9 AM IST)
    │
    ▼
NODE 1 → Read Client CSV (Google Sheets)
    │
    ▼
NODE 2 → ICP Extraction (OpenAI GPT-4o)
    │
    ▼  [splits into 3 parallel searches]
NODE 3a → SerpAPI: LinkedIn brand search
NODE 3b → SerpAPI: FMCG field sales search
NODE 3c → SerpAPI: IndiaMART manufacturer search
    │
    ▼  [merge + deduplicate]
Parse & Deduplicate Companies
    │
    ▼  [3 parallel enrichment calls per company]
NODE 4a → Fetch company website HTML
NODE 4b → Extract clean text
NODE 4c → OpenAI pain signal detection
NODE 4d → LinkedIn contact SERP lookup
NODE 4e → Hunter.io email finder
    │
    ▼
NODE 4f → Aggregate scores (fit + pain + reachability)
    │
    ▼
NODE 5 → Score Filter (≥ 60/100 pass)
    │
    ▼  [5 items per company — one per persona]
Prepare Persona Context (founder / sales_head / dist_head / finance / digital)
    │
    ▼
NODE 6 → Personalization — GPT-4o generates 6 message types per persona
    │
    ▼
NODE 7 → Store enriched lead + messages → Google Sheets
    │
    ▼
NODE 14 → Sequence Manager (daily limit 50, unsubscribe detection)
    │
    ├── Has email? → NODE 8a: Send Day-1 email
    │                    │
    │               NODE 8b: Wait 3 days → Day-3 follow-up email
    │
    ├── NODE 9a: Generate LinkedIn CSV export
    │   NODE 9b: LinkedIn Approval Webhook (semi-manual trigger)
    │
    ├── Wait 7 days → NODE 12: WhatsApp (only if opened & no reply)
    │
    └── Wait 10 days → NODE 13: Bland AI voice call → Log outcome

PARALLEL MONITOR:
    NODE 10a: Gmail Reply Trigger
    NODE 10b: OpenAI reply classification
    NODE 10c: Route positive → handoff
              NODE 11a: Slack notification
              NODE 11b: HubSpot CRM update
              NODE 11c: Auto-response email
```

---

## Prerequisites

### APIs & Services Required

| Service | Purpose | Pricing tier needed |
|---------|---------|-------------------|
| OpenAI | ICP extraction, pain detection, personalization, reply classification | GPT-4o (pay-per-use) |
| SerpAPI | Google/LinkedIn/IndiaMART brand discovery | Free: 100 searches/mo; Paid: $50/mo for 5k |
| Hunter.io | Email finding by domain | Free: 25/mo; Starter: $49/mo for 500 |
| Google Sheets | Client list source + leads tracking | Free (Google account) |
| Gmail | Day-1 email + reply monitoring | Existing Google account |
| Slack | Sales team notifications + error alerts | Free or existing workspace |
| HubSpot | CRM contact creation + task management | Free CRM tier works |
| 360Dialog / Twilio | WhatsApp Business API | 360Dialog: €49/mo setup + usage |
| Bland AI | AI voice calls | ~$0.09/min; sign up at bland.ai |
| n8n | Workflow automation | Self-hosted (free) or Cloud ($20/mo) |

---

## Step-by-Step Setup

### 1. Import the Workflow

1. Open your n8n instance
2. Go to **Workflows → Import from File**
3. Select `rupyz_outreach_workflow.json`
4. The workflow will load with all nodes. Credentials will show as unlinked (expected).

### 2. Configure n8n Variables

Go to **Settings → Variables** and create the following variables:

| Variable Name | Value | Description |
|--------------|-------|-------------|
| `RUPYZ_CLIENT_SHEET_ID` | Your Google Sheet ID | The ID from your client list sheet URL: `docs.google.com/spreadsheets/d/THIS_PART/` |
| `RUPYZ_LEADS_SHEET_ID` | Your leads Sheet ID | Where enriched leads will be written |
| `SERPAPI_KEY` | Your SerpAPI key | From serpapi.com/manage-api-key |
| `HUNTER_API_KEY` | Your Hunter.io key | From hunter.io/api-keys |
| `DIALOG360_API_KEY` | Your 360Dialog key | From app.360dialog.com |
| `BLAND_AI_API_KEY` | Your Bland AI key | From app.bland.ai/developer |
| `SLACK_CHANNEL_SALES` | `#rupyz-hot-leads` | Change to your Slack channel name |
| `SLACK_CHANNEL_ERRORS` | `#rupyz-pipeline-errors` | Error alerting channel |
| `RUPYZ_OUTREACH_EMAIL` | `outreach@rupyz.com` | Gmail address used for outreach |
| `RUPYZ_CALLING_NUMBER` | `+91XXXXXXXXXX` | Number registered with Bland AI |
| `N8N_WEBHOOK_BASE_URL` | `https://your-n8n.domain.com/webhook` | Your n8n instance's public URL |

### 3. Create Credentials

In n8n, go to **Credentials** and create each of these:

#### OpenAI API Key
- Type: **HTTP Header Auth**
- Name: `OpenAI API Key`
- Header Name: `Authorization`
- Header Value: `Bearer sk-YOUR_OPENAI_KEY`

#### Google Sheets
- Type: **Google Sheets OAuth2 API** (or Service Account)
- Name: `Google Sheets (rupyz)`
- Scopes required: `https://www.googleapis.com/auth/spreadsheets`
- If using Service Account: Download JSON key from Google Cloud Console, share your Google Sheet with the service account email

#### Gmail
- Type: **Gmail OAuth2**
- Name: `Gmail (rupyz outreach)`
- Authorize with the Gmail account you'll use for outreach
- Required scopes: `gmail.send`, `gmail.readonly`

#### Slack
- Type: **Slack API**
- Name: `Slack (rupyz sales)`
- Create a Slack App at api.slack.com, add `chat:write` bot scope, install to workspace, copy Bot Token (`xoxb-...`)

#### HubSpot
- Type: **HubSpot OAuth2 API**
- Name: `HubSpot (rupyz)`
- Create a Private App in HubSpot with scopes: `crm.objects.contacts.write`, `crm.objects.contacts.read`

### 4. Prepare Google Sheets

#### Client List Sheet (source — `RUPYZ_CLIENT_SHEET_ID`)
Sheet name: **Client List**

Required columns (header row):
```
company_name | industry | annual_revenue | employee_count | hq_state | distributor_count | primary_contact | contact_title | website | notes
```

Populate with 20–50 of rupyz's existing customers for best ICP quality.

#### Leads Tracking Sheet (destination — `RUPYZ_LEADS_SHEET_ID`)
Sheet name: **Leads**

Create these columns (n8n will auto-map):
```
company_name | domain | linkedin_url | discovery_category | industry | total_score | fit_score | pain_score | reachability_score | detected_pain_signals | has_distribution_network | has_field_sales_team | primary_contact_name | primary_contact_email | primary_contact_title | linkedin_contacts | all_emails | persona | email_subject | email_body | linkedin_connection_note | linkedin_followup_message | whatsapp_message | voice_call_script | sequence_stage | email_opened | replied | unsubscribed | sequence_active | enriched_at | created_at | call_outcome | call_recording_url | call_duration_seconds | last_updated | whatsapp_number | phone_number
```

### 5. WhatsApp Setup (360Dialog)

1. Sign up at [360dialog.com](https://www.360dialog.com)
2. Register your WhatsApp Business number
3. Submit the template `warm_followup` for approval with this format:
   ```
   Hi {{1}}, we noticed {{2}} has a strong distribution network. {{3}} Reply STOP to opt out.
   ```
4. After approval, update the template name in **NODE 12b** if different

### 6. Bland AI Voice Call Setup

1. Sign up at [bland.ai](https://www.bland.ai)
2. Purchase/verify a calling number with `+91` country code
3. Set `RUPYZ_CALLING_NUMBER` variable to this number
4. The voice script from personalization is passed dynamically as the `task` parameter
5. Call outcomes are received via webhook at: `{N8N_WEBHOOK_BASE_URL}/rupyz-call-outcome`
6. Ensure your n8n instance is publicly accessible for webhooks

### 7. Email Tracking (Optional — for WhatsApp trigger logic)

The WhatsApp node fires only when `email_opened = true AND replied = false`. To populate the `email_opened` field:

**Option A — Pixel tracking (recommended):**
- Add a 1x1 pixel to emails: `<img src="https://your-tracking-server.com/pixel?id={lead_id}" width="1" height="1">`
- When pixel loads, update the Leads sheet via a separate webhook workflow

**Option B — Gmail API read receipts:**
- Use n8n's Gmail node to check if sent emails have been read (limited API support)

**Option C — SendGrid / Postmark:**
- Replace the Gmail send node with SendGrid, which natively supports open tracking webhooks

---

## Node-by-Node Reference

### Trigger Nodes

#### Manual Trigger
- **Purpose:** Run the pipeline on demand for testing or ad-hoc prospecting runs
- **Config:** No configuration needed. Click **Execute Workflow** in n8n UI.

#### Daily Schedule (9 AM IST)
- **Purpose:** Automated daily execution
- **Cron:** `0 3 * * *` — This is 03:00 UTC = 08:30 IST. Adjust to `0 3 * * 1-5` to run weekdays only
- **Note:** If your n8n server is already in IST timezone, change cron to `0 9 * * *`

---

### NODE 1 — Read Client List
- **Type:** Google Sheets → Read
- **Input:** None (reads from configured sheet)
- **Output:** Array of client objects, one per row
- **Key config:** Sheet ID from `RUPYZ_CLIENT_SHEET_ID` variable, Sheet name = "Client List"
- **What to populate:** 20-100 existing rupyz customers for accurate ICP generation

---

### NODE 2 — ICP Extraction (OpenAI)
- **Type:** HTTP Request → OpenAI Chat Completions
- **Model:** `gpt-4o` (response_format: json_object)
- **Input:** Full client list JSON
- **Output:** ICP object with 6 fields:
  - `top_categories` — FMCG verticals where rupyz is strongest
  - `pain_signals` — Common problems across current clients
  - `company_size_range` — Employee count range of ideal prospect
  - `decision_maker_titles` — Most responsive job titles
  - `geo_focus` — Indian states with most clients
  - `avg_distributor_count` — Typical distributor count at ICP companies
- **Error handling:** Falls back to hardcoded FMCG defaults if API fails

---

### NODE 3 — Brand Discovery Loop
Three parallel SerpAPI requests per ICP category:

#### NODE 3a — LinkedIn Brand Search
- Query: `[category] brand distributor network India site:linkedin.com/company`
- Targets: Company LinkedIn pages of FMCG brands
- `gl=in` parameter restricts to India-relevant results

#### NODE 3b — FMCG Field Sales Search
- Query: `[category] FMCG brand field sales team India`
- Captures brands with explicit field sales mentions

#### NODE 3c — IndiaMART Search
- Query: `[category] brand manufacturer distributor India site:indiamart.com`
- IndiaMART is India's largest B2B marketplace — strong signal for distribution presence

**Deduplication logic (Parse & Deduplicate Companies node):**
- Deduplicates by domain hostname
- Deduplicates by company name (case-insensitive)
- Extracts LinkedIn company slug from URLs
- Passes `icp` and `current_category` downstream

---

### NODE 4 — Enrichment Loop

#### NODE 4a — Fetch Company Website
- Fetches raw HTML from company domain
- Follows up to 3 redirects
- 15s timeout (skips slow/blocked sites via error output)

#### NODE 4b — Extract Website Text
- Strips `<script>`, `<style>`, and all HTML tags
- Decodes HTML entities
- Limits to 3,000 characters (token budget for GPT-4o-mini)

#### NODE 4c — Detect Pain Signals (OpenAI)
- **Model:** `gpt-4o-mini` (cost-efficient for bulk enrichment)
- Scores each company 0–100 for rupyz fit
- Detects: distribution network presence, field sales team signals
- Returns `reasoning` field for sales team context

#### NODE 4d — LinkedIn Contact Search
- SERP query: `[company] sales head OR founder OR distribution manager site:linkedin.com/in`
- Extracts up to 3 contacts with name, title, LinkedIn URL
- No LinkedIn API needed — uses public SERP data

#### NODE 4e — Hunter.io Email Finder
- Domain-based email lookup
- Returns up to 5 personal emails with confidence scores
- `type=personal` filter avoids generic info@ addresses

#### NODE 4f — Aggregate Scores
Scoring breakdown (max 100):

| Signal | Max Points | Logic |
|--------|-----------|-------|
| Fit score (from OpenAI) | 40 pts | GPT-4o-mini fit_score scaled to 40 |
| Pain signals detected | 20 pts | 5 pts per pain signal, max 4 |
| Reachability | 20 pts | 5 pts per email found + 3 pts per LinkedIn contact |
| Has distribution network | 10 pts | Boolean from website analysis |
| Has field sales team | 10 pts | Boolean from website analysis |

---

### NODE 5 — Score Filter
- **Threshold:** 60/100
- **True output:** Companies that proceed to personalization
- **False output:** Dead-end (can wire to "low-score archive" sheet if needed)
- **Adjustment:** Lower to 50 for more volume, raise to 70 for higher quality

---

### NODE 6 — Personalization (OpenAI GPT-4o)

Creates 5 items per company — one per persona. Each calls GPT-4o with:
- Company name, domain, industry
- Detected pain signals from website
- Persona-specific pain focus and value hook

**Personas and their hooks:**

| Persona | Title targeted | Core angle |
|---------|---------------|-----------|
| `founder` | CEO / Founder | Scale distribution without headcount |
| `sales_head` | VP Sales / NSM | Beat planning, order leakage, coverage gaps |
| `dist_head` | Distribution / Supply Chain Head | Claims, schemes, secondary sales data |
| `finance` | CFO / Finance Head | Credit control, deduction management |
| `digital` | CTO / IT Head | ERP integration, mobile-first, 2-week deploy |

**6 message types generated per persona:**
1. `email_subject` — Max 60 chars, no spam trigger words
2. `email_body` — Max 200 words, conversational, soft CTA
3. `linkedin_connection_note` — Max 300 chars (LinkedIn limit)
4. `linkedin_followup_message` — Max 500 chars, sent after connection accepted
5. `whatsapp_message` — Max 160 chars, casual tone
6. `voice_call_script` — Max 150 words, opening 30-second pitch

---

### NODE 7 — Store in Google Sheets
- **Operation:** Append or Update (upserts by `domain` + `persona` composite key)
- **Sheet:** "Leads" in `RUPYZ_LEADS_SHEET_ID`
- **All 35+ fields** stored including messages, scores, contacts, and sequence tracking fields

---

### NODE 8 — Email Sequence

#### NODE 8a — Send Day-1 Email (Gmail)
- Only sends if: `primary_contact_email` is not empty AND persona is `founder` (primary persona)
- Uses `email_subject` and `email_body` from personalization
- Reply-to: `outreach@rupyz.com`
- **To send for all personas:** Remove the persona filter in "Has Email & Is Primary Persona?"

#### NODE 8b — Wait 3 Days for Follow-up
- Uses n8n's Wait node (pauses execution, not a sleep loop)
- After 3 days, re-triggers the email send node for a follow-up
- **Customization:** Change `daysInterval` to adjust follow-up cadence

---

### NODE 9 — LinkedIn Automation (Semi-Manual)

#### NODE 9a — Generate LinkedIn CSV Export
- Generates a CSV with columns: `company_name, linkedin_url, contact_name, contact_title, connection_note, followup_message`
- Saved to `/tmp/rupyz_linkedin_targets_{timestamp}.csv`
- **Manual step:** Download this CSV and use with LinkedIn helper tools (e.g., Dripify, Expandi, or manual outreach)

#### NODE 9b — LinkedIn Approval Webhook
- **Webhook URL:** `{N8N_WEBHOOK_BASE_URL}/rupyz-linkedin-approve`
- **Usage:** POST to this webhook with lead data when a LinkedIn message has been approved by a human reviewer
- **Purpose:** Keeps LinkedIn outreach human-in-the-loop to avoid automation detection

---

### NODE 10 — Reply Monitoring

#### NODE 10a — Gmail Reply Trigger
- Polls Gmail every minute for unread emails
- Filters to the outreach email address

#### NODE 10b — Classify Reply (OpenAI GPT-4o-mini)
- Classifications: `positive`, `neutral`, `negative`, `ooo`
- Returns `confidence` score (0–1) and `suggested_next_step`
- Used for routing and updating lead status

#### NODE 10c — Route by Reply Type
- **True (positive):** Triggers full handoff flow (Nodes 11a/b/c)
- **False (other):** Can be extended with neutral/OOO handling

---

### NODE 11 — Human Handoff

#### NODE 11a — Slack Sales Notification
- Posts to `#rupyz-hot-leads` (configurable via `SLACK_CHANNEL_SALES`)
- Includes: company, contact, score, pain signals, reply classification, Calendly link
- Team members reply to the thread to claim the lead

#### NODE 11b — HubSpot CRM Update
- Creates or updates contact with `lifecyclestage: salesqualifiedlead`
- Sets `hs_lead_status: IN_PROGRESS`
- **Alternative:** Replace with Zoho CRM node if using Zoho

#### NODE 11c — Auto-Response Email
- Sends within seconds of reply detection
- Includes Calendly booking link
- Signed as "rupyz Team" from `outreach@rupyz.com`

---

### NODE 12 — WhatsApp Follow-up (Day 7)

#### NODE 12a — Warm Lead Check
- Fires only if ALL three conditions are true:
  1. `email_opened = true`
  2. `replied = false`
  3. `unsubscribed = false`
- Requires email tracking pixel (see setup section above)

#### NODE 12b — Send WhatsApp (360Dialog)
- Uses approved WhatsApp template `warm_followup`
- Template variables: `{{1}}` = first name, `{{2}}` = company name, `{{3}}` = personalized message
- `whatsapp_number` field must be populated in lead data (requires separate phone enrichment step)

**Phone number enrichment options:**
- Apollo.io (`/people/match` API endpoint)
- Lusha (lusha.com/api)
- RocketReach
- Manual entry in the Leads sheet

---

### NODE 13 — Voice Call Trigger (Day 10)

#### NODE 13a — Voice Call Gate
- Checks `sequence_active = true` AND `replied = false`
- Prevents calling leads who have already responded

#### NODE 13b — Bland AI Voice Call
- API: `POST https://api.bland.ai/v1/calls`
- Passes `voice_call_script` as the `task` (Bland AI's dynamic prompt)
- `language: en-IN` for Indian English accent
- `max_duration: 5` minutes
- `amd: true` — answering machine detection (skips voicemail)
- Records call; recording URL returned in webhook callback

#### NODE 13c — Call Outcome Webhook
- Bland AI POSTs call results here when call completes
- Payload includes: `outcome`, `recording_url`, `call_length`, `transcript`

#### NODE 13d — Log Call Outcome
- Updates Leads sheet: `call_outcome`, `call_recording_url`, `call_duration_seconds`
- Sets `sequence_stage = day_10_called`

**Alternative to Bland AI:** Use Retell AI (`api.retellai.com/v2/create-phone-call`) with identical structure.

---

### NODE 14 — Sequence Manager

Central control node that runs before every outreach action:

| Feature | Logic |
|---------|-------|
| Daily limit | Max 50 new contacts/day (configurable via `DAILY_LIMIT` constant) |
| Unsubscribe detection | Checks for keywords: "unsubscribe", "remove me", "stop", "do not contact", "opt out", "not interested", "please remove" |
| Stage progression | Tracks: `day_1_pending → day_1_sent → day_3_followup_pending → day_7_whatsapp_pending → day_10_call_pending → day_10_called → sequence_complete` |
| Deferred leads | Leads beyond daily limit get `stage = day_1_pending_deferred` and are retried next run |

---

## Error Handling

All HTTP request nodes have `onError: continueErrorOutput` — errors flow to an error branch rather than stopping the workflow.

The **Error Handler** node catches errors from the ICP extraction step. The **Error → Slack Alert** node posts to `#rupyz-pipeline-errors` with:
- Node name that errored
- Error message
- Timestamp

**Recommended additions:**
- Add more error output connections from enrichment nodes to the Slack error alert
- Set up a global n8n error workflow (Settings → Error Workflow) for unhandled failures

---

## Configuration Tuning

### Increase/Decrease Lead Volume
- **More leads:** Change `num=10` in SerpAPI nodes to `num=20`; lower score threshold in NODE 5 to 50
- **Fewer, higher-quality leads:** Raise threshold to 70; reduce `num` to 5

### Change Daily Outreach Limit
In **NODE 14 - Sequence Manager** code, find `const DAILY_LIMIT = 50;` and change the value.

### Add More Personas
In **Prepare Persona Context** node, add a new entry to `personaContextMap` and include the key in the `personas` array.

### Switch from Hunter.io to Apollo
Replace NODE 4e's URL with:
```
https://api.apollo.io/v1/people/match
```
With body:
```json
{
  "api_key": "{{ $vars.APOLLO_API_KEY }}",
  "domain": "{{ $json.domain }}",
  "reveal_personal_emails": true
}
```

### Switch from HubSpot to Zoho CRM
Replace NODE 11b (HubSpot node) with an HTTP Request to Zoho's CRM API:
```
POST https://www.zohoapis.in/crm/v2/Leads
```

---

## Compliance & Best Practices

### CAN-SPAM / DPDP Act (India) Compliance
- All emails include a reply-to address for opt-out responses
- NODE 14 detects unsubscribe keywords and stops the sequence immediately
- Consider adding an explicit "Reply STOP to unsubscribe" line to all email templates
- Under India's Digital Personal Data Protection Act (2023), ensure you have legitimate interest or consent basis for processing contact data

### Email Deliverability
- Warm up the outreach Gmail account gradually (start with 10/day, increase over 4 weeks)
- Use a subdomain for outreach: `outreach@rupyz.com` (set up SPF, DKIM, DMARC)
- Avoid spam trigger words in subject lines (free, guarantee, act now, limited offer)
- Keep HTML minimal — plain text emails have higher deliverability

### LinkedIn Safety
- NODE 9b is intentionally semi-manual to avoid LinkedIn automation detection
- Do not send more than 20-25 connection requests per day from a single account
- Use SalesNavigator for higher limits

### API Rate Limits

| Service | Limit | Mitigation |
|---------|-------|-----------|
| OpenAI GPT-4o | 500 RPM | Add 1s delay between enrichment calls |
| SerpAPI | 100/hr (free) | Upgrade plan or add retry with backoff |
| Hunter.io | 50 requests/hr (free) | Upgrade or cache results |
| Bland AI | 10 concurrent calls | Set `max_duration=5` to free lines quickly |
| Gmail Send | 500 emails/day | Split across multiple accounts if needed |

---

## Testing the Pipeline

### Step 1 — Test ICP Extraction Only
1. Temporarily disconnect all nodes after NODE 2
2. Run manually with your client sheet populated
3. Check that ICP JSON is valid and reflects your actual client mix

### Step 2 — Test Discovery (No Enrichment)
1. Manually set `top_categories` in Parse ICP node to `["Biscuits"]` for a controlled test
2. Run through Node 3 and deduplication
3. Verify 5-15 companies are found

### Step 3 — Test Full Enrichment on 1 Company
1. Pin a single company item after deduplication
2. Run through Nodes 4a–4f
3. Check the score calculation

### Step 4 — Test Personalization
1. Pin a high-scoring company
2. Run through Node 5 and 6
3. Review all 5 persona messages for quality

### Step 5 — Full Pipeline Dry Run
1. Set `DAILY_LIMIT = 3` in NODE 14 for initial test
2. Use a test email address in `RUPYZ_OUTREACH_EMAIL`
3. Run full pipeline and monitor Slack and Sheets

---

## File Locations

| File | Path |
|------|------|
| n8n workflow JSON | `/home/user/workspace/rupyz_agent/n8n_workflow/rupyz_outreach_workflow.json` |
| This setup guide | `/home/user/workspace/rupyz_agent/n8n_workflow/workflow_setup_guide.md` |
| LinkedIn CSV export (runtime) | `/tmp/rupyz_linkedin_targets_{timestamp}.csv` |

---

## Support & Extension Ideas

- **Airtable alternative to Sheets:** Replace Google Sheets nodes with Airtable nodes (n8n has native Airtable support)
- **SMS via Exotel/MSG91:** Add an SMS node after WhatsApp for non-WhatsApp numbers  
- **Looker Studio dashboard:** Connect Leads sheet to Google Looker Studio for pipeline visualization
- **GPT-4o for reply drafting:** After reply classification, add a node that drafts a personalized follow-up reply for the sales rep to review and send
- **Automatic demo scheduling:** Integrate Calendly API to check availability and propose a specific slot in the auto-response email
