"""
agents/discovery_agent.py
--------------------------
Lookalike brand discovery agent for rupyz.

Given an ICP profile (from icp_agent), this agent uses Google SERP API
to find brands matching the profile across:
  - LinkedIn company searches
  - IndiaMART / TradeIndia trade directories
  - Job postings for distribution/sales roles
  - Industry rankings and trade press

Each result is deduplicated (by domain) and scored 0-100 for ICP fit.

Author : rupyz engineering
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from typing import Any
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SERP_API_URL = "https://serpapi.com/search"

# Max time to wait between SERP pages (seconds) to avoid rate-limits
REQUEST_DELAY = 1.2

# Signals in a snippet that increase fit score
FIT_SIGNAL_KEYWORDS: list[str] = [
    "distributor",
    "distribution network",
    "dealer network",
    "stockist",
    "retail",
    "field sales",
    "ASM",
    "TSI",
    "TSE",
    "beat plan",
    "FMCG",
    "CPG",
    "food brand",
    "packaged goods",
    "personal care",
    "pharma brand",
    "agri",
]

# Domains to skip (competitors, marketplaces, news sites, etc.)
BLOCKLIST_DOMAINS: set[str] = {
    "amazon.in",
    "flipkart.com",
    "snapdeal.com",
    "myntra.com",
    "nykaa.com",
    "bigbasket.com",
    "grofers.com",
    "swiggy.com",
    "zomato.com",
    "justdial.com",
    "indiamart.com",   # source only — don't add as company website
    "tradeindia.com",
    "wikipedia.org",
    "economictimes.com",
    "livemint.com",
    "business-standard.com",
    "financialexpress.com",
    "thehindu.com",
    "moneycontrol.com",
    "crunchbase.com",
    "linkedin.com",
}


# ---------------------------------------------------------------------------
# Helpers — SERP
# ---------------------------------------------------------------------------


def _serp_search(query: str, api_key: str, num: int = 10) -> list[dict[str, Any]]:
    """
    Execute a single Google SERP query and return organic results.

    Parameters
    ----------
    query : str
        Full search query string.
    api_key : str
        SerpAPI key.
    num : int
        Number of results to request (max 10 per SERP page).

    Returns
    -------
    list[dict[str, Any]]
        List of organic result dicts with keys: title, link, snippet.
    """
    params = {
        "engine": "google",
        "q": query,
        "api_key": api_key,
        "num": num,
        "gl": "in",          # geolocation → India
        "hl": "en",
        "safe": "off",
    }
    try:
        resp = requests.get(SERP_API_URL, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        return data.get("organic_results", [])
    except requests.RequestException as exc:
        logger.warning("SERP request failed for query '%s': %s", query, exc)
        return []


def _build_queries(icp: dict[str, Any]) -> list[str]:
    """
    Build a diverse set of SERP queries from the ICP profile.

    Generates queries targeting:
      1. LinkedIn company pages for each top category
      2. IndiaMART/TradeIndia brand listings
      3. Job postings for distribution/ASM roles
      4. Industry-specific rankings

    Parameters
    ----------
    icp : dict[str, Any]
        ICP profile as returned by icp_agent.extract_icp().

    Returns
    -------
    list[str]
        Deduplicated list of search query strings.
    """
    queries: list[str] = []
    categories: list[str] = icp.get("top_categories", [])
    geos: list[str] = icp.get("geo_concentrations", [])
    geo_str = " OR ".join(geos[:3]) if geos else "India"

    for cat in categories[:5]:
        # LinkedIn company discovery
        queries.append(
            f'site:linkedin.com/company "{cat}" brand India distributor'
        )
        # IndiaMART brand directory
        queries.append(
            f'site:indiamart.com "{cat}" brand manufacturer India distributor'
        )
        # Job postings for field-sales / distribution hires
        queries.append(
            f'"{cat}" brand India "area sales manager" OR "ASM" OR '
            f'"distribution head" hiring site:linkedin.com'
        )
        # Trade India
        queries.append(
            f'site:tradeindia.com "{cat}" manufacturer brand India'
        )
        # General brand + distribution signal
        queries.append(
            f'"{cat}" FMCG brand India distributor network ({geo_str})'
        )

    # Pain-signal targeted queries (Tally, WhatsApp orders, etc.)
    pain_signals: list[str] = icp.get("common_pain_signals", [])
    for pain in pain_signals[:3]:
        queries.append(
            f'FMCG brand India "{pain}" distributor'
        )

    # Deduplicate while preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for q in queries:
        if q not in seen:
            seen.add(q)
            unique.append(q)

    logger.info("Built %d SERP queries from ICP", len(unique))
    return unique


# ---------------------------------------------------------------------------
# Helpers — Parsing & Scoring
# ---------------------------------------------------------------------------


def _extract_domain(url: str) -> str:
    """Return the host of a URL without a leading 'www.', e.g. 'example.com'."""
    try:
        host = urlparse(url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]   # strip the 'www.' prefix (NOT a char set)
        return host
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not parse domain from %r: %s", url, exc)
        return url.lower()


# Compiled-regex cache for whole-token keyword matching.
_KW_REGEX_CACHE: dict[str, "re.Pattern[str]"] = {}


def _kw_present(keyword: str, text: str) -> bool:
    """
    Whole-token, case-insensitive keyword test against (already-lowercased) text.

    Uses word boundaries so short tokens like 'asm'/'tsi'/'tse' do not match
    inside unrelated words (e.g. 'sarcasm'), which previously inflated scores.
    """
    kw = keyword.lower().strip()
    if not kw:
        return False
    pat = _KW_REGEX_CACHE.get(kw)
    if pat is None:
        pat = re.compile(r"\b" + re.escape(kw) + r"\b", re.IGNORECASE)
        _KW_REGEX_CACHE[kw] = pat
    return pat.search(text) is not None


def _is_blocked(domain: str) -> bool:
    """Return True if this domain should be excluded."""
    for blocked in BLOCKLIST_DOMAINS:
        if blocked in domain:
            return True
    return False


def _score_result(result: dict[str, Any], icp: dict[str, Any]) -> int:
    """
    Score a single SERP result 0-100 for ICP fit.

    Scoring heuristic
    -----------------
    - +10 per FIT_SIGNAL_KEYWORD found in title+snippet (max 40)
    - +20 if category matches an ICP top category
    - +20 if geo matches an ICP geo concentration
    - +20 if LinkedIn URL found (reachability signal)
    - Base = 0

    Parameters
    ----------
    result : dict[str, Any]
        SERP organic result dict.
    icp : dict[str, Any]
        ICP profile.

    Returns
    -------
    int
        Fit score 0-100.
    """
    text = (
        (result.get("title") or "")
        + " "
        + (result.get("snippet") or "")
    ).lower()

    score = 0

    # Keyword signals (whole-token match to avoid false positives)
    keyword_hits = sum(1 for kw in FIT_SIGNAL_KEYWORDS if _kw_present(kw, text))
    score += min(keyword_hits * 10, 40)

    # Category match
    for cat in icp.get("top_categories", []):
        if cat.lower() in text:
            score += 20
            break

    # Geo match
    for geo in icp.get("geo_concentrations", []):
        if geo.lower() in text:
            score += 20
            break

    # LinkedIn URL presence (reachability)
    if "linkedin.com" in (result.get("link") or ""):
        score += 20

    return min(score, 100)


def _parse_result(result: dict[str, Any], icp: dict[str, Any]) -> dict[str, Any] | None:
    """
    Convert a raw SERP result into a standardised company dict.

    Returns None if the result should be skipped.

    Parameters
    ----------
    result : dict[str, Any]
        SERP organic result.
    icp : dict[str, Any]
        ICP profile for scoring.

    Returns
    -------
    dict[str, Any] | None
        Standardised company dict or None if skipped.
    """
    url: str = result.get("link") or ""
    if not url:
        return None

    domain = _extract_domain(url)
    if _is_blocked(domain):
        return None

    title: str = result.get("title") or ""
    snippet: str = result.get("snippet") or ""

    # Attempt to infer category from snippet
    inferred_category = "Unknown"
    for cat in icp.get("top_categories", []):
        if cat.lower() in (title + " " + snippet).lower():
            inferred_category = cat
            break

    # Attempt to infer LinkedIn URL
    linkedin_url = ""
    if "linkedin.com/company" in url:
        linkedin_url = url

    # Infer city from snippet against known ICP geos
    hq_city = ""
    for geo in icp.get("geo_concentrations", []):
        if geo.lower() in (title + " " + snippet).lower():
            hq_city = geo
            break

    fit_score = _score_result(result, icp)

    return {
        "company_name": title.split("|")[0].split("-")[0].strip(),
        "website": url if "linkedin.com" not in url else "",
        "linkedin_url": linkedin_url,
        "hq_city": hq_city,
        "category": inferred_category,
        "estimated_size": "Unknown",  # enrichment_agent will populate
        "source_url": url,
        "fit_score": fit_score,
        # Dedup key
        "_domain": domain,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def discover_lookalikes(
    icp_profile: dict[str, Any],
    max_results: int = 100,
    serp_api_key: str | None = None,
    serp_results_per_query: int = 10,
) -> list[dict[str, Any]]:
    """
    Find lookalike brands matching the provided ICP profile.

    Executes multiple SERP queries derived from the ICP, parses and
    deduplicates results, scores each for ICP fit, and returns the
    top-``max_results`` matches sorted by fit_score descending.

    Parameters
    ----------
    icp_profile : dict[str, Any]
        ICP profile returned by ``icp_agent.extract_icp()``.
    max_results : int
        Maximum number of company dicts to return.  Defaults to 100.
    serp_api_key : str | None
        SerpAPI key.  Falls back to SERP_API_KEY env var if not provided.

    Returns
    -------
    list[dict[str, Any]]
        Deduplicated, scored list of company dicts, each containing:
            company_name, website, linkedin_url, hq_city, category,
            estimated_size, source_url, fit_score

    Raises
    ------
    EnvironmentError
        If no SERP API key is available.

    Example
    -------
    >>> leads = discover_lookalikes(icp, max_results=50)
    >>> print(leads[0]["company_name"], leads[0]["fit_score"])
    """
    api_key = serp_api_key or os.getenv("SERP_API_KEY")
    if not api_key:
        raise EnvironmentError("SERP_API_KEY environment variable not set.")

    queries = _build_queries(icp_profile)
    seen_domains: dict[str, dict[str, Any]] = {}  # domain → best result

    for idx, query in enumerate(queries):
        logger.info("[%d/%d] Searching: %s", idx + 1, len(queries), query[:80])
        results = _serp_search(query, api_key, num=serp_results_per_query)

        for raw in results:
            company = _parse_result(raw, icp_profile)
            if company is None:
                continue

            domain = company["_domain"]
            # Keep the version with the higher fit score
            if domain not in seen_domains or company["fit_score"] > seen_domains[domain]["fit_score"]:
                seen_domains[domain] = company

        # Polite delay between SERP calls
        if idx < len(queries) - 1:
            time.sleep(REQUEST_DELAY)

    # Sort by fit_score descending, cap at max_results
    ranked = sorted(seen_domains.values(), key=lambda x: x["fit_score"], reverse=True)
    top = ranked[:max_results]

    # Remove internal dedup key before returning
    for company in top:
        company.pop("_domain", None)

    logger.info(
        "Discovery complete: %d unique companies found, returning top %d",
        len(seen_domains),
        len(top),
    )
    return top


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    parser = argparse.ArgumentParser(description="Discover lookalike brands from ICP JSON")
    parser.add_argument("icp_json", help="Path to ICP JSON file (from icp_agent)")
    parser.add_argument("--max", type=int, default=100, help="Max results to return")
    parser.add_argument("--output", "-o", help="Write results JSON to this file")
    args = parser.parse_args()

    with open(args.icp_json, encoding="utf-8") as f:
        icp = json.load(f)

    try:
        results = discover_lookalikes(icp, max_results=args.max)
    except Exception as exc:  # noqa: BLE001
        logger.error("Discovery failed: %s", exc)
        sys.exit(1)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
        print(f"Results saved to {args.output}")
    else:
        print(json.dumps(results, indent=2, ensure_ascii=False))
