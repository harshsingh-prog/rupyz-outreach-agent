"""
agents/icp_agent.py
-------------------
ICP (Ideal Customer Profile) extraction agent for rupyz.

Reads an existing-client CSV, sends the data to GPT-4o, and returns a
structured ICP profile that downstream discovery and scoring agents use.

Author : rupyz engineering
"""

from __future__ import annotations

import csv
import json
import logging
import os
from pathlib import Path
from typing import Any

import openai

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Fields expected in the client CSV (all optional; missing ones are skipped)
EXPECTED_FIELDS: list[str] = [
    "brand_name",
    "category",
    "hq_city",
    "regions",
    "distributor_count",
    "retailer_count",
    "field_team_size",
    "erp_used",
    "buyer_title",
    "deal_reason",
    "roi_metrics",
]

SYSTEM_PROMPT = """\
You are a B2B SaaS go-to-market analyst for rupyz, a B2B e-commerce and
field-sales-automation platform used by FMCG, CPG, food, packaged-goods,
personal-care, pharma, and agri-inputs brands in India.

Your task: analyse a list of existing rupyz customers (provided as JSON)
and extract a precise Ideal Customer Profile (ICP) that can be used to
find lookalike prospects.

Return ONLY valid JSON (no markdown fences, no extra text) matching this
exact structure:
{
  "top_categories": ["string"],           // top 3-5 product categories
  "common_pain_signals": ["string"],      // 5-8 recurring pain phrases
  "geo_concentrations": ["string"],       // top cities / states / regions
  "company_size_range": {
    "distributor_count": {"min": int, "max": int, "median": int},
    "retailer_count":    {"min": int, "max": int, "median": int},
    "field_team_size":   {"min": int, "max": int, "median": int}
  },
  "decision_maker_titles": ["string"],    // titles of buyers who signed
  "erp_landscape": ["string"],            // ERPs commonly in use / replaced
  "avg_conversion_signals": ["string"],   // top 3-5 signals that triggered a deal
  "icp_summary": "string"                 // 2-3 sentence plain-English ICP statement
}
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_csv(path: str | Path) -> list[dict[str, str]]:
    """
    Load a CSV file into a list of row dicts.

    Parameters
    ----------
    path : str | Path
        Absolute or relative path to the CSV file.

    Returns
    -------
    list[dict[str, str]]
        Each dict maps column header → cell value (both strings).

    Raises
    ------
    FileNotFoundError
        If the CSV file does not exist.
    ValueError
        If the CSV contains no rows after the header.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Client CSV not found: {path}")

    rows: list[dict[str, str]] = []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            # Keep only recognised fields; strip whitespace
            cleaned = {
                k.strip(): v.strip()
                for k, v in row.items()
                if k and k.strip() in EXPECTED_FIELDS
            }
            if cleaned:
                rows.append(cleaned)

    if not rows:
        raise ValueError(f"CSV is empty or no recognised columns found: {path}")

    logger.info("Loaded %d client rows from %s", len(rows), path)
    return rows


def _call_gpt(client_data: list[dict[str, str]], model: str) -> dict[str, Any]:
    """
    Send client data to OpenAI and parse the returned ICP JSON.

    Parameters
    ----------
    client_data : list[dict[str, str]]
        Cleaned client rows.
    model : str
        OpenAI model name (e.g. "gpt-4o").

    Returns
    -------
    dict[str, Any]
        Parsed ICP profile dict.

    Raises
    ------
    openai.OpenAIError
        If the API call fails after retries.
    json.JSONDecodeError
        If the model response is not valid JSON.
    """
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise EnvironmentError("OPENAI_API_KEY environment variable not set.")

    oa_client = openai.OpenAI(api_key=api_key)

    user_message = (
        "Here is the list of existing rupyz customers. "
        "Analyse them and return the ICP JSON as specified.\n\n"
        + json.dumps(client_data, ensure_ascii=False, indent=2)
    )

    logger.info("Calling OpenAI %s for ICP extraction (%d clients)…", model, len(client_data))

    response = oa_client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        temperature=0.2,   # low temperature → consistent, analytical output
        max_tokens=1500,
        response_format={"type": "json_object"},
    )

    raw = response.choices[0].message.content or ""
    logger.debug("Raw ICP response: %s", raw[:500])

    try:
        icp: dict[str, Any] = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.error("ICP model returned invalid JSON: %s", exc)
        raise ValueError(f"ICP extraction returned malformed JSON: {exc}") from exc

    if not isinstance(icp, dict):
        raise ValueError(
            f"ICP extraction expected a JSON object, got {type(icp).__name__}"
        )

    # Guarantee the keys downstream agents read always exist with sane types.
    icp.setdefault("icp_summary", "")
    for list_key in ("top_categories", "geo_concentrations", "common_pain_signals"):
        if not isinstance(icp.get(list_key), list):
            icp[list_key] = []

    return icp


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def extract_icp(
    clients_csv_path: str | Path,
    model: str | None = None,
) -> dict[str, Any]:
    """
    Extract an Ideal Customer Profile from an existing-client CSV.

    Reads the CSV, sends the structured data to GPT-4o, and returns a
    comprehensive ICP dict that downstream agents use for lookalike
    discovery and lead scoring.

    Parameters
    ----------
    clients_csv_path : str | Path
        Path to the CSV file containing existing client data.
        Expected columns (all optional):
            brand_name, category, hq_city, regions, distributor_count,
            retailer_count, field_team_size, erp_used, buyer_title,
            deal_reason, roi_metrics
    model : str | None
        OpenAI model to use.  Defaults to the OPENAI_MODEL env var or
        "gpt-4o" if not set.

    Returns
    -------
    dict[str, Any]
        ICP profile containing:
            top_categories, common_pain_signals, geo_concentrations,
            company_size_range, decision_maker_titles, erp_landscape,
            avg_conversion_signals, icp_summary

    Raises
    ------
    FileNotFoundError
        If the CSV path does not exist.
    ValueError
        If the CSV is empty or lacks recognised columns.
    EnvironmentError
        If OPENAI_API_KEY is not set.
    openai.OpenAIError
        If the API call fails.
    json.JSONDecodeError
        If the model returns malformed JSON.

    Example
    -------
    >>> icp = extract_icp("data/clients.csv")
    >>> print(icp["icp_summary"])
    """
    _model = model or os.getenv("OPENAI_MODEL", "gpt-4o")

    client_data = _load_csv(clients_csv_path)
    icp = _call_gpt(client_data, _model)

    # Attach metadata for downstream agents
    icp["_meta"] = {
        "source_csv": str(clients_csv_path),
        "client_count": len(client_data),
        "model_used": _model,
    }

    logger.info(
        "ICP extracted successfully. Top categories: %s",
        icp.get("top_categories", []),
    )
    return icp


# ---------------------------------------------------------------------------
# CLI entry-point (convenience)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    parser = argparse.ArgumentParser(description="Extract ICP from client CSV")
    parser.add_argument("csv_path", help="Path to clients CSV file")
    parser.add_argument("--output", "-o", help="Write ICP JSON to this file")
    parser.add_argument("--model", default=None, help="OpenAI model override")
    args = parser.parse_args()

    try:
        profile = extract_icp(args.csv_path, model=args.model)
    except Exception as exc:  # noqa: BLE001
        logger.error("ICP extraction failed: %s", exc)
        sys.exit(1)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(profile, f, indent=2, ensure_ascii=False)
        print(f"ICP saved to {args.output}")
    else:
        print(json.dumps(profile, indent=2, ensure_ascii=False))
