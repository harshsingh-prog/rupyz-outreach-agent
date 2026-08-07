"""
agents/enrichment_agent.py
---------------------------
Signal enrichment and scoring agent for rupyz.

For each company discovered by discovery_agent, this agent:
  1. Visits the company website and LinkedIn page to harvest text signals
  2. Detects FMCG/distribution pain keywords
  3. Searches job postings for distribution/sales hiring signals
  4. Looks up funding/expansion news (timing signals)
  5. Computes four sub-scores (0-25 each) and a total_score (0-100)
  6. Returns the enriched company dict ready for personalization

Sub-scores
----------
fit_score       (0-25): product-market fit based on category & size
pain_score      (0-25): depth of detectable operational pain
reachability_score (0-25): quality of contact info found
timing_score    (0-25): recency of funding, hiring sprees, expansions

Author : rupyz engineering
"""

from __future__ import annotations

import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# Make the project root importable so the scoring engine resolves whether this
# module is imported as part of the ``agents`` package (via pipeline) or run as
# a standalone script.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from scoring.scoring_engine import get_engine, ScoreResult  # noqa: E402

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REQUEST_TIMEOUT = 12        # seconds per HTTP request
REQUEST_DELAY = 0.8         # polite crawl delay between requests
USER_AGENT = (
    "Mozilla/5.0 (compatible; RupyzBot/1.0; +https://rupyz.com)"
)

# NOTE: Pain and timing keyword lists used to live here as hard-coded
# constants.  They have been removed — the scoring engine now reads every
# scoring signal (and its keywords) from lead_scoring_schema.json, the single
# source of truth.  See scoring/scoring_engine.py.

# Patterns for extracting email addresses from page text
EMAIL_RE = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")

# Common Indian founder/C-suite title keywords (evidence gathering only —
# used to detect decision-maker mentions that feed reachability evidence).
DECISION_MAKER_TITLES = [
    "founder",
    "co-founder",
    "ceo",
    "chief executive",
    "managing director",
    "md",
    "sales head",
    "vp sales",
    "national sales manager",
    "distribution head",
    "supply chain head",
    "coo",
    "cfo",
    "it head",
    "digital head",
]

SERP_API_URL = "https://serpapi.com/search"

# Compiled-regex cache for whole-token keyword matching.
_KW_REGEX_CACHE: dict[str, "re.Pattern[str]"] = {}


def _kw_present(keyword: str, text: str) -> bool:
    """
    Whole-token, case-insensitive keyword test against (already-lowercased) text.

    Uses word boundaries so short tokens such as 'asm', 'tsi', 'tse', 'md',
    'coo', 'cfo' do not match inside unrelated words (e.g. 'sarcasm',
    'command', 'cooperative'), which previously inflated the scores.
    """
    kw = keyword.lower().strip()
    if not kw:
        return False
    pat = _KW_REGEX_CACHE.get(kw)
    if pat is None:
        pat = re.compile(r"\b" + re.escape(kw) + r"\b", re.IGNORECASE)
        _KW_REGEX_CACHE[kw] = pat
    return pat.search(text) is not None


# ---------------------------------------------------------------------------
# Helpers — HTTP
# ---------------------------------------------------------------------------


def _get_page_text(url: str) -> str:
    """
    Fetch a URL and return its cleaned plain-text content.

    Falls back to empty string on any error so the pipeline keeps running.

    Parameters
    ----------
    url : str
        The URL to fetch.

    Returns
    -------
    str
        Stripped plain-text from the page body, or "" on failure.
    """
    if not url:
        return ""
    try:
        headers = {"User-Agent": USER_AGENT}
        resp = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        # Remove script/style noise
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        return soup.get_text(separator=" ", strip=True).lower()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not fetch %s: %s", url, exc)
        return ""


def _serp_news_search(company_name: str, api_key: str) -> list[dict[str, Any]]:
    """
    Search Google News snippets for a company to detect timing signals.

    Parameters
    ----------
    company_name : str
        Company to search for.
    api_key : str
        SerpAPI key.

    Returns
    -------
    list[dict[str, Any]]
        List of news snippet dicts (title + snippet).
    """
    params = {
        "engine": "google",
        "q": f'"{company_name}" funding OR expansion OR "new launch" OR hiring India',
        "api_key": api_key,
        "tbm": "nws",         # news tab
        "num": 5,
        "gl": "in",
        "hl": "en",
    }
    try:
        resp = requests.get(SERP_API_URL, params=params, timeout=15)
        resp.raise_for_status()
        return resp.json().get("news_results", [])
    except Exception as exc:
        logger.debug("News SERP failed for '%s': %s", company_name, exc)
        return []


def _serp_jobs_search(company_name: str, api_key: str) -> str:
    """
    Search for job postings to detect distribution/field-sales hiring.

    Parameters
    ----------
    company_name : str
        Company name.
    api_key : str
        SerpAPI key.

    Returns
    -------
    str
        Concatenated text of job titles + snippets, lowercased.
    """
    params = {
        "engine": "google",
        "q": (
            f'"{company_name}" "area sales manager" OR "ASM" OR '
            f'"distribution manager" OR "TSI" OR "TSE" '
            f'site:linkedin.com OR site:naukri.com'
        ),
        "api_key": api_key,
        "num": 5,
        "gl": "in",
        "hl": "en",
    }
    try:
        resp = requests.get(SERP_API_URL, params=params, timeout=15)
        resp.raise_for_status()
        results = resp.json().get("organic_results", [])
        texts = [(r.get("title", "") + " " + r.get("snippet", "")) for r in results]
        return " ".join(texts).lower()
    except Exception as exc:
        logger.debug("Jobs SERP failed for '%s': %s", company_name, exc)
        return ""


# ---------------------------------------------------------------------------
# Helpers — Signal Detection
# ---------------------------------------------------------------------------
# Pain/timing keyword detection now lives in the schema-driven scoring engine
# (scoring/scoring_engine.py).  The helpers below only gather *evidence*
# (emails, decision-maker mentions) that the engine consumes.


def _extract_emails(text: str) -> list[str]:
    """
    Extract email addresses from page text.

    Excludes obvious placeholder / example addresses.

    Parameters
    ----------
    text : str
        Raw page text.

    Returns
    -------
    list[str]
        Unique email addresses found.
    """
    emails = EMAIL_RE.findall(text)
    # Filter common noise
    filtered = [
        e for e in emails
        if not any(bad in e.lower() for bad in ["example.com", "domain.com", "email.com"])
    ]
    return list(dict.fromkeys(filtered))[:5]  # max 5 unique emails


def _find_decision_maker_mentions(text: str) -> list[str]:
    """
    Detect sentences containing decision-maker titles.

    Parameters
    ----------
    text : str
        Lowercased combined text.

    Returns
    -------
    list[str]
        Short context snippets around title mentions.
    """
    snippets: list[str] = []
    sentences = re.split(r"[.!?\n]", text)
    for sentence in sentences:
        for title in DECISION_MAKER_TITLES:
            if _kw_present(title, sentence):
                # Trim to max 120 chars for readability
                snippets.append(sentence.strip()[:120])
                break
    return list(dict.fromkeys(snippets))[:5]


# ---------------------------------------------------------------------------
# Helpers — Scoring (delegates to the schema-driven engine)
# ---------------------------------------------------------------------------


def _build_reachability_evidence(
    company: dict[str, Any],
    emails: list[str],
    linkedin_url: str,
    dm_mentions: list[str],
) -> dict[str, bool]:
    """
    Map locally-available contact evidence onto the engine's reachability
    (api/manual) signals.

    Reachability signals carry no keywords, so they are resolved from explicit
    evidence rather than text.  The mapping is derived by matching the engine's
    signal *labels* (not hard-coded ids), so it adapts automatically if the
    schema wording changes.  Only positive evidence is supplied; signals we
    cannot verify (e.g. an individual's LinkedIn profile) are deliberately left
    unassessed, which lowers the confidence score honestly.

    Parameters
    ----------
    company : dict[str, Any]
        Company record (read for optional inbound / whatsapp flags).
    emails : list[str]
        Verified emails discovered during enrichment.
    linkedin_url : str
        Company/person LinkedIn URL, if any.
    dm_mentions : list[str]
        Decision-maker mention snippets.

    Returns
    -------
    dict[str, bool]
        ``{signal_id: True}`` evidence consumed by the scoring engine.
    """
    engine = get_engine()
    evidence: dict[str, bool] = {}

    def mark(predicate, value: bool) -> None:
        if not value:
            return
        for sig in engine.evidence_signals():
            if predicate(sig.label.lower()):
                evidence[sig.id] = True
                return

    inbound = bool(company.get("inbound") or company.get("inbound_signal"))
    whatsapp = bool(company.get("whatsapp_number") or company.get("contact_phone"))

    mark(lambda l: "email" in l, bool(emails))
    mark(lambda l: "company linkedin" in l, bool(linkedin_url))
    mark(lambda l: "posts" in l, bool(dm_mentions))
    mark(lambda l: "inbound" in l, inbound)
    mark(lambda l: "whatsapp" in l, whatsapp)
    return evidence


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def enrich_company(
    company_dict: dict[str, Any],
    serp_api_key: str | None = None,
) -> dict[str, Any]:
    """
    Enrich a company dict with signals, contacts, and a 0-100 score.

    Visits the company website and LinkedIn page, runs news and job SERP
    searches, detects pain/timing signals, extracts contact information,
    and computes four sub-scores that add up to a total_score.

    Parameters
    ----------
    company_dict : dict[str, Any]
        A company entry from ``discovery_agent.discover_lookalikes()``.
        Expected keys: company_name, website, linkedin_url, category, hq_city.
    serp_api_key : str | None
        SerpAPI key.  Falls back to SERP_API_KEY env var.

    Returns
    -------
    dict[str, Any]
        The enriched company dict with additional keys:
            website_text_preview, pain_signals_detected, timing_signals,
            contact_emails, decision_maker_mentions, fit_score (0-25),
            pain_score (0-25), reachability_score (0-25),
            timing_score (0-25), total_score (0-100), is_enriched

    Example
    -------
    >>> enriched = enrich_company({"company_name": "Acme Foods", "website": "https://acmefoods.in"})
    >>> print(enriched["total_score"])
    """
    if not isinstance(company_dict, dict):
        raise TypeError(
            f"enrich_company expected a dict, got {type(company_dict).__name__}"
        )

    api_key = serp_api_key or os.getenv("SERP_API_KEY", "")
    company = dict(company_dict)    # work on a copy
    company_name: str = company.get("company_name") or "Unknown"

    logger.info("Enriching: %s", company_name)

    # ------------------------------------------------------------------
    # 1. Fetch website text
    # ------------------------------------------------------------------
    website_text = _get_page_text(company.get("website", ""))
    time.sleep(REQUEST_DELAY)

    # ------------------------------------------------------------------
    # 2. Fetch LinkedIn page (basic public view)
    # ------------------------------------------------------------------
    linkedin_text = _get_page_text(company.get("linkedin_url", ""))
    time.sleep(REQUEST_DELAY)

    combined_text = website_text + " " + linkedin_text

    # ------------------------------------------------------------------
    # 3. Jobs SERP search (distribution/sales hiring signals)
    # ------------------------------------------------------------------
    jobs_text = _serp_jobs_search(company_name, api_key) if api_key else ""
    combined_text += " " + jobs_text
    time.sleep(REQUEST_DELAY)

    # ------------------------------------------------------------------
    # 4. News SERP search (timing signals)
    # ------------------------------------------------------------------
    news_results = _serp_news_search(company_name, api_key) if api_key else []
    news_text = " ".join(
        [(r.get("title", "") + " " + r.get("snippet", "")) for r in news_results]
    ).lower()

    # ------------------------------------------------------------------
    # 5. Evidence gathering
    # ------------------------------------------------------------------
    emails = _extract_emails(website_text + " " + linkedin_text)
    dm_mentions = _find_decision_maker_mentions(combined_text)
    # One text blob for all keyword signals (website + LinkedIn + jobs + news).
    scoring_text = combined_text + " " + news_text

    # ------------------------------------------------------------------
    # 6. Schema-driven scoring — single source of truth is
    #    scoring/lead_scoring_schema.json (see scoring/scoring_engine.py).
    # ------------------------------------------------------------------
    reachability_evidence = _build_reachability_evidence(
        company, emails, company.get("linkedin_url", ""), dm_mentions
    )
    result: ScoreResult = get_engine().score(
        company, text=scoring_text, evidence=reachability_evidence
    )

    fit = result.dimension_value("fit_score")
    pain = result.dimension_value("pain_score")
    reachability = result.dimension_value("reachability_score")
    timing = result.dimension_value("timing_score")
    total = result.effective_total

    # Signal lists preserved for downstream consumers (handoff dossier, etc.)
    pain_signals = result.matched_keywords("pain_score")
    timing_signals = result.matched_keywords("timing_score")

    # ------------------------------------------------------------------
    # 7. Build enriched dict (backward-compatible keys + additive metadata)
    # ------------------------------------------------------------------
    company.update(
        {
            # Previews for debugging / display
            "website_text_preview": combined_text[:300].strip(),
            # Detected signals (now sourced from the scoring engine)
            "pain_signals_detected": pain_signals,
            "timing_signals": timing_signals,
            # Contact info
            "contact_emails": emails,
            "decision_maker_mentions": dm_mentions,
            # Sub-scores (0-25 each)
            "fit_score": fit,
            "pain_score": pain,
            "reachability_score": reachability,
            "timing_score": timing,
            # Composite score (0-100; 0 when disqualified)
            "total_score": total,
            # --- additive scoring metadata (new; non-breaking) ---------
            "classification": result.classification,
            "lead_confidence": result.confidence,
            "confidence_label": result.confidence_label,
            "assigned_persona": result.assigned_persona,
            "disqualified": result.disqualified,
            "disqualification_reasons": result.disqualification_reasons,
            "score_breakdown": result.to_dict(),
            # Meta
            "is_enriched": True,
        }
    )

    logger.info(
        "%s scored → %d/100 [%s] (fit=%d pain=%d reach=%d timing=%d) conf=%.0f%%%s",
        company_name, total, result.classification, fit, pain, reachability, timing,
        result.confidence * 100,
        " DISQUALIFIED" if result.disqualified else "",
    )
    return company


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    import json
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    parser = argparse.ArgumentParser(description="Enrich a single company JSON")
    parser.add_argument("company_json", help="Path to JSON file with a single company dict")
    parser.add_argument("--output", "-o", help="Write enriched JSON to this file")
    args = parser.parse_args()

    with open(args.company_json, encoding="utf-8") as f:
        comp = json.load(f)

    try:
        enriched = enrich_company(comp)
    except Exception as exc:  # noqa: BLE001
        logger.error("Enrichment failed: %s", exc)
        sys.exit(1)

    output = json.dumps(enriched, indent=2, ensure_ascii=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(output)
        print(f"Enriched data saved to {args.output}")
    else:
        print(output)
