"""
agents/personalization_agent.py
--------------------------------
Message personalization agent for rupyz.

Given an enriched company dict (from enrichment_agent) and a persona type,
generates channel-specific outreach messages that:
  - Reference the specific pain signals detected during enrichment
  - Speak directly to the persona's goals and frustrations
  - Follow best-practice length and format constraints per channel
  - Stay consistent with rupyz's brand voice: direct, results-focused,
    never pushy

Supported personas
------------------
  founder         : Founder / CEO / MD
  sales_head      : VP Sales / National Sales Manager
  dist_head       : Distribution Head / Channel Head
  finance         : CFO / Finance Head / Accounts Head
  digital         : IT Head / Digital Head / CTO

Output channels per persona
----------------------------
  email_subject           : <50 chars, no spam trigger words
  email_body              : AIDA format, plain text, <150 words
  linkedin_connection_note: <300 chars, no overt pitch
  linkedin_followup_message: <500 chars, soft hook
  whatsapp_message        : <160 chars, value-first
  voice_script            : 30-second opener, natural speech (~75 words)

Author : rupyz engineering
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Literal

import openai

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

PersonaType = Literal["founder", "sales_head", "dist_head", "finance", "digital"]

# ---------------------------------------------------------------------------
# System prompt — rupyz full product context
# ---------------------------------------------------------------------------

RUPYZ_SYSTEM_PROMPT = """\
You are a world-class B2B SaaS outreach copywriter for rupyz
(https://rupyz.com), a B2B e-commerce and field-sales automation platform
for FMCG, CPG, food, personal care, pharma, and agri-inputs brands in India.

rupyz core value props (use these — do NOT invent features):
1. Retailer self-ordering portal — retailers order 24/7 via a branded app/web
2. WhatsApp order automation — retailers send orders via WhatsApp; rupyz auto-processes them
3. Dispatch-to-invoice workflow — order → dispatch → delivery → invoice in one system
4. Field-team GPS tracking & beat planning — live location, daily beat plans, outlet visit logs
5. Tally ERP integration — two-way sync; no double entry, no reconciliation headaches
6. Real-time secondary sales analytics — SKU-level, outlet-level, rep-level dashboards
7. Distributor management portal — primary orders, scheme management, scheme claims, ledger

Pain rupyz solves:
- Sales teams waste hours on WhatsApp/phone order collection
- No visibility into what retailers are ordering from distributors (secondary data gap)
- Field reps fill paper or Excel beat plans; managers fly blind
- Tally entries are manual and delayed; invoice errors cause disputes
- New state launches fail because distribution ops aren't scalable
- No single view of distributor stock, outstanding, and scheme utilisation

Tone: confident but never arrogant; data-driven; focused on ROI;
      avoid buzzwords like "synergy", "revolutionary", "disruptive";
      write like a sharp ex-FMCG-operator who deeply understands the
      distribution pain, not like a generic SaaS salesperson.

IMPORTANT OUTPUT FORMAT:
Return ONLY valid JSON (no markdown fences) with these exact keys:
{
  "email_subject": "string under 50 chars — no spam words like free/guaranteed/click now",
  "email_body": "AIDA plain text under 150 words — Attention/Interest/Desire/Action",
  "linkedin_connection_note": "under 300 chars, no pitch, human and warm",
  "linkedin_followup_message": "under 500 chars, reference a specific pain, soft call-to-action",
  "whatsapp_message": "under 160 chars, value-first, conversational",
  "voice_script": "30-second opener ~75 words, natural speech cadence, pause markers [pause]"
}
"""

# ---------------------------------------------------------------------------
# Persona context blocks injected into the user message
# ---------------------------------------------------------------------------

PERSONA_CONTEXT: dict[str, str] = {
    "founder": """\
Target persona: Founder / CEO / MD
Their primary goal: grow revenue, expand to new states/regions, build
a scalable distribution business without proportional headcount growth.
Core fear: burning cash on a sales team that isn't tracked and can't
prove ROI; distributors underperforming; no real-time view of the business.
Hook angle: "Your distributors are running your growth — are you running them?"
""",
    "sales_head": """\
Target persona: VP Sales / National Sales Manager / Head of Sales
Their primary goal: hit quarterly targets, increase productive calls per rep,
expand numeric/weighted distribution.
Core fear: reps not hitting outlets; no visibility into secondary sales;
reporting is always late and inaccurate.
Hook angle: "What if you knew your secondary sales number by 9 AM every day?"
""",
    "dist_head": """\
Target persona: Distribution Head / Channel Sales Head / Trade Marketing Head
Their primary goal: expand distributor network, reduce stock returns,
improve scheme claim accuracy and distributor profitability.
Core fear: distributors going out of the system; scheme leakage;
manual reconciliation eating up weeks every quarter.
Hook angle: "How much scheme money leaked last quarter — do you know exactly?"
""",
    "finance": """\
Target persona: CFO / Finance Head / Accounts Head / Controller
Their primary goal: close books faster, reduce disputes with distributors,
eliminate invoice errors, get clean MIS with zero Excel dependency.
Core fear: Tally data is always stale; distributor ledger disputes;
month-end close takes 10+ days.
Hook angle: "Your Tally already has the data — rupyz just makes it live."
""",
    "digital": """\
Target persona: IT Head / Digital Head / CTO / Technology Manager
Their primary goal: deliver a scalable tech stack for sales ops;
integrate with existing ERP; minimise custom dev and maintenance.
Core fear: SaaS vendor that doesn't integrate with Tally/SAP;
adoption failure on the field; data silos.
Hook angle: "Native Tally sync, REST API, and zero custom code from your team."
""",
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_user_message(company: dict[str, Any], persona: PersonaType) -> str:
    """
    Build the GPT user message combining company signals and persona context.

    Parameters
    ----------
    company : dict[str, Any]
        Enriched company dict from enrichment_agent.
    persona : PersonaType
        One of: founder, sales_head, dist_head, finance, digital.

    Returns
    -------
    str
        Formatted prompt string for GPT.
    """
    persona_block = PERSONA_CONTEXT.get(persona, PERSONA_CONTEXT["founder"])

    pain_signals = company.get("pain_signals_detected", [])
    pain_str = ", ".join(pain_signals[:8]) if pain_signals else "distribution complexity"

    timing_signals = company.get("timing_signals", [])
    timing_str = ", ".join(timing_signals[:4]) if timing_signals else "none detected"

    return f"""\
{persona_block}

COMPANY PROFILE:
  Name       : {company.get("company_name", "N/A")}
  Category   : {company.get("category", "N/A")}
  HQ City    : {company.get("hq_city", "N/A")}
  Website    : {company.get("website", "N/A")}
  LinkedIn   : {company.get("linkedin_url", "N/A")}
  Fit Score  : {company.get("fit_score", 0)}/25
  Pain Score : {company.get("pain_score", 0)}/25
  Total Score: {company.get("total_score", 0)}/100

DETECTED PAIN SIGNALS (reference at least 2 of these naturally in the messages):
  {pain_str}

TIMING SIGNALS (if any, reference the most relevant one):
  {timing_str}

DECISION MAKER CONTEXT SNIPPETS:
  {'; '.join(company.get("decision_maker_mentions", [])[:3]) or 'None found'}

Now generate ALL six outreach messages for this persona and company.
Every message must feel hand-written for this specific company — zero
generic filler. Reference actual pain signals found above.
"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def personalize_messages(
    company_dict: dict[str, Any],
    persona: PersonaType,
    model: str | None = None,
) -> dict[str, str]:
    """
    Generate persona-specific, pain-signal-aware outreach messages for a company.

    Uses GPT-4o to produce six channel-specific messages that directly
    reference pain signals detected during enrichment, framed through the
    lens of the target persona's goals and fears.

    Parameters
    ----------
    company_dict : dict[str, Any]
        Enriched company dict from ``enrichment_agent.enrich_company()``.
        Must contain at minimum: company_name, category, pain_signals_detected.
    persona : PersonaType
        Target buyer persona.  One of:
        "founder" | "sales_head" | "dist_head" | "finance" | "digital"
    model : str | None
        OpenAI model.  Defaults to OPENAI_MODEL env var or "gpt-4o".

    Returns
    -------
    dict[str, str]
        Dict containing:
            email_subject, email_body, linkedin_connection_note,
            linkedin_followup_message, whatsapp_message, voice_script

    Raises
    ------
    ValueError
        If persona is not one of the supported values.
    EnvironmentError
        If OPENAI_API_KEY is not set.
    openai.OpenAIError
        If the API call fails.
    json.JSONDecodeError
        If the model returns malformed JSON.

    Example
    -------
    >>> msgs = personalize_messages(enriched_company, persona="founder")
    >>> print(msgs["email_subject"])
    >>> print(msgs["whatsapp_message"])
    """
    valid_personas = set(PERSONA_CONTEXT.keys())
    if persona not in valid_personas:
        raise ValueError(
            f"Invalid persona '{persona}'. Must be one of: {', '.join(sorted(valid_personas))}"
        )

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise EnvironmentError("OPENAI_API_KEY environment variable not set.")

    _model = model or os.getenv("OPENAI_MODEL", "gpt-4o")
    oa_client = openai.OpenAI(api_key=api_key)

    user_message = _build_user_message(company_dict, persona)
    company_name = company_dict.get("company_name", "Unknown")

    logger.info(
        "Personalizing messages for %s | persona=%s | model=%s",
        company_name, persona, _model,
    )

    response = oa_client.chat.completions.create(
        model=_model,
        messages=[
            {"role": "system", "content": RUPYZ_SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        temperature=0.7,       # slight creativity for natural copy
        max_tokens=1800,
        response_format={"type": "json_object"},
    )

    raw = response.choices[0].message.content or "{}"
    try:
        messages: dict[str, str] = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.error("%s: personalization returned invalid JSON: %s", company_name, exc)
        raise ValueError(
            f"Personalization returned malformed JSON for {company_name}: {exc}"
        ) from exc

    if not isinstance(messages, dict):
        raise ValueError(
            f"Personalization expected a JSON object for {company_name}, "
            f"got {type(messages).__name__}"
        )

    # Validate required keys exist and enforce hard length limits silently
    expected_keys = [
        "email_subject",
        "email_body",
        "linkedin_connection_note",
        "linkedin_followup_message",
        "whatsapp_message",
        "voice_script",
    ]
    for key in expected_keys:
        if key not in messages:
            messages[key] = ""
            logger.warning("%s: missing key '%s' in GPT response", company_name, key)

    # Soft truncation guards (GPT should respect limits, but just in case)
    if len(messages.get("email_subject", "")) > 70:
        messages["email_subject"] = messages["email_subject"][:70]
    if len(messages.get("linkedin_connection_note", "")) > 300:
        messages["linkedin_connection_note"] = messages["linkedin_connection_note"][:300]
    if len(messages.get("whatsapp_message", "")) > 160:
        messages["whatsapp_message"] = messages["whatsapp_message"][:160]

    # Attach metadata
    messages["_meta"] = {   # type: ignore[assignment]
        "company_name": company_name,
        "persona": persona,
        "model_used": _model,
        "total_score": company_dict.get("total_score", 0),
    }

    logger.info("Messages generated for %s [%s]", company_name, persona)
    return messages


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    parser = argparse.ArgumentParser(description="Personalize outreach messages")
    parser.add_argument("company_json", help="Path to enriched company JSON file")
    parser.add_argument(
        "--persona",
        choices=list(PERSONA_CONTEXT.keys()),
        default="founder",
        help="Target persona (default: founder)",
    )
    parser.add_argument("--output", "-o", help="Write messages JSON to this file")
    args = parser.parse_args()

    with open(args.company_json, encoding="utf-8") as f:
        company = json.load(f)

    try:
        messages = personalize_messages(company, args.persona)
    except Exception as exc:  # noqa: BLE001
        logger.error("Personalization failed: %s", exc)
        sys.exit(1)

    output = json.dumps(messages, indent=2, ensure_ascii=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(output)
        print(f"Messages saved to {args.output}")
    else:
        print(output)
