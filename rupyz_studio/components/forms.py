"""
components.forms
================
The New Search form.

Two entry paths share one submit handler:

* **Manual** — the Industry / Category / Subcategory / State / City / Pincode /
  Radius fields from the brief, which the adapter converts into an ICP profile.
* **Clients CSV** — an upload passed to the backend's own ICP agent.

The form returns a :class:`~backend_adapter.models.SearchParams` plus a
:class:`~utils.validators.ValidationResult`, and never triggers work itself.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from backend_adapter.models import SearchParams
from config.constants import (
    CATEGORIES_BY_INDUSTRY,
    DEFAULT_PAIN_SIGNALS,
    INDIAN_STATES,
    INDUSTRIES,
    PERSONA_LABELS,
    SEARCH_MODE_ICP,
    SEARCH_MODE_MANUAL,
    SUBCATEGORY_HINTS,
)
from config.settings import get_settings
from utils.validators import (
    MAX_CONCURRENCY,
    MAX_RESULTS,
    ValidationResult,
    validate_clients_csv,
    validate_manual_search,
)


def _save_upload(uploaded: Any) -> Path:
    """Persist an uploaded CSV into the app's uploads folder and return its path."""
    settings = get_settings()
    target = settings.uploads_dir / uploaded.name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(uploaded.getbuffer())
    return target


def _execution_controls(defaults: SearchParams) -> dict[str, Any]:
    """Render the shared execution options and return them as kwargs."""
    row = st.columns([1.3, 1.3, 1.4])
    with row[0]:
        max_results = st.slider(
            "Maximum results", 10, MAX_RESULTS, defaults.max_results, step=10,
            help="Upper bound on companies returned by discovery. Larger runs use "
                 "more SERP credits.",
        )
    with row[1]:
        concurrency = st.slider(
            "Enrichment workers", 1, MAX_CONCURRENCY, defaults.concurrency,
            help="Simultaneous enrichment workers when running in parallel.",
        )
    with row[2]:
        persona = st.selectbox(
            "Target persona", options=list(PERSONA_LABELS),
            format_func=lambda p: PERSONA_LABELS[p],
            index=list(PERSONA_LABELS).index(defaults.persona)
            if defaults.persona in PERSONA_LABELS else 0,
            help="Used when generating outreach copy.",
        )

    toggles = st.columns(4)
    with toggles[0]:
        enable_enrichment = st.checkbox(
            "Enable enrichment", value=defaults.enable_enrichment,
            help="Fetch websites, jobs and news, then score each company 0-100.",
        )
    with toggles[1]:
        run_parallel = st.checkbox(
            "Run in parallel", value=defaults.run_parallel,
            help="Use the pipeline's concurrent enrichment. Faster, but noisier logs.",
        )
    with toggles[2]:
        save_to_db = st.checkbox(
            "Save to lead database", value=defaults.save_to_leads_db,
            help="Write qualifying companies into the backend's leads table.",
        )
    with toggles[3]:
        generate_messages = st.checkbox(
            "Generate outreach copy", value=defaults.generate_messages,
            help="Runs the personalisation agent per saved lead. Uses OpenAI credits.",
            disabled=not save_to_db,
        )

    return {
        "max_results": int(max_results),
        "concurrency": int(concurrency),
        "persona": persona,
        "enable_enrichment": bool(enable_enrichment),
        "run_parallel": bool(run_parallel),
        "save_to_leads_db": bool(save_to_db),
        "generate_messages": bool(generate_messages and save_to_db),
    }


def manual_search_form(defaults: SearchParams | None = None) -> tuple[SearchParams | None, ValidationResult]:
    """
    Render the manual search form.

    Returns
    -------
    tuple[SearchParams | None, ValidationResult]
        Params are ``None`` until the form is submitted.
    """
    defaults = defaults or SearchParams()

    with st.form("manual_search_form", border=False):
        st.markdown("##### Target market")
        row1 = st.columns(3)
        with row1[0]:
            industry = st.selectbox("Industry", INDUSTRIES, index=0)
        with row1[1]:
            category_options = list(CATEGORIES_BY_INDUSTRY.get(industry, ("General",)))
            category = st.selectbox("Category", category_options)
        with row1[2]:
            hints = SUBCATEGORY_HINTS.get(category, ())
            subcategory = st.text_input(
                "Subcategory", value="",
                placeholder=", ".join(hints[:2]) if hints else "Optional refinement",
                help="Optional. Narrows the discovery queries further.",
            )

        st.markdown("##### Geography")
        row2 = st.columns(4)
        with row2[0]:
            state = st.selectbox("State", ["", *INDIAN_STATES], index=0)
        with row2[1]:
            city = st.text_input("City", value="", placeholder="e.g. Indore")
        with row2[2]:
            pincode = st.text_input("Pincode", value="", max_chars=6, placeholder="452001")
        with row2[3]:
            radius = st.number_input(
                "Radius (km)", 0, 500, 0, step=10,
                help="Advisory only — web discovery has no geo-radius filter, so this "
                     "is used as a locality hint.",
            )

        with st.expander("Pain signals to target", expanded=False):
            pain_signals = st.multiselect(
                "Signals",
                options=list(DEFAULT_PAIN_SIGNALS),
                default=list(DEFAULT_PAIN_SIGNALS)[:4],
                help="Seeds extra discovery queries aimed at these problems.",
                label_visibility="collapsed",
            )

        st.markdown("##### Execution")
        options = _execution_controls(defaults)
        label = st.text_input(
            "Run label", value="", placeholder="Optional name for Search History"
        )
        submitted = st.form_submit_button(
            "Start search", type="primary", use_container_width=True
        )

    if not submitted:
        return None, ValidationResult()

    validation = validate_manual_search(
        industry=industry, category=category, subcategory=subcategory,
        state=state, city=city, pincode=pincode, radius_km=int(radius),
        max_results=options["max_results"], concurrency=options["concurrency"],
    )
    params = SearchParams(
        mode=SEARCH_MODE_MANUAL,
        industry=industry, category=category, subcategory=subcategory.strip(),
        state=state, city=city.strip(), pincode=pincode.strip(), radius_km=int(radius),
        pain_signals=list(pain_signals) or list(DEFAULT_PAIN_SIGNALS),
        label=label.strip(), **options,
    )
    return (params if validation.ok else None), validation


def icp_search_form(defaults: SearchParams | None = None) -> tuple[SearchParams | None, ValidationResult]:
    """
    Render the clients-CSV form that drives the backend's ICP agent.

    Returns
    -------
    tuple[SearchParams | None, ValidationResult]
    """
    defaults = defaults or SearchParams()

    st.markdown("##### Existing clients")
    st.caption(
        "Upload a CSV of current customers. The ICP agent analyses it with OpenAI "
        "and produces the profile that discovery searches against."
    )
    uploaded = st.file_uploader(
        "Clients CSV", type=["csv"], accept_multiple_files=False,
        help="Recognised columns: brand_name, category, hq_city, regions, "
             "distributor_count, retailer_count, field_team_size, erp_used, "
             "buyer_title, deal_reason, roi_metrics.",
    )

    saved_path: Path | None = None
    validation = ValidationResult()
    if uploaded is not None:
        saved_path = _save_upload(uploaded)
        validation = validate_clients_csv(saved_path)
        if validation.ok:
            st.success(f"{uploaded.name} accepted.")
        for message in validation.errors:
            st.error(message)
        for message in validation.warnings:
            st.warning(message)

    with st.form("icp_search_form", border=False):
        st.markdown("##### Execution")
        options = _execution_controls(defaults)
        label = st.text_input(
            "Run label", value="", placeholder="Optional name for Search History"
        )
        submitted = st.form_submit_button(
            "Start search", type="primary", use_container_width=True,
            disabled=saved_path is None,
        )

    if not submitted:
        return None, ValidationResult()
    if saved_path is None or not validation.ok:
        result = ValidationResult()
        result.fail("Upload a valid clients CSV before starting.")
        return None, result

    params = SearchParams(
        mode=SEARCH_MODE_ICP,
        clients_csv_path=str(saved_path),
        label=label.strip(),
        **options,
    )
    return params, validation
