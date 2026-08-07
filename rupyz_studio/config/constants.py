"""
config.constants
================
Static, non-secret reference data shared across the UI.

Keeping these here (rather than inline in page modules) means a label, an
option list or a column order is changed in exactly one place.
"""

from __future__ import annotations

from typing import Final, Literal, NamedTuple

# --------------------------------------------------------------------------- #
# Navigation
# --------------------------------------------------------------------------- #


class NavItem(NamedTuple):
    """A single sidebar navigation entry."""

    key: str
    label: str
    icon: str
    module: str
    section: str
    description: str


NAV_ITEMS: Final[tuple[NavItem, ...]] = (
    NavItem("dashboard", "Dashboard", ":material/dashboard:", "pages/1_dashboard.py",
            "Workspace", "Pipeline health at a glance"),
    NavItem("new_search", "New Search", ":material/travel_explore:", "pages/2_new_search.py",
            "Workspace", "Discover and enrich lookalike brands"),
    NavItem("leads", "Leads", ":material/groups:", "pages/3_leads.py",
            "Workspace", "Browse the lead database"),
    NavItem("outreach", "Outreach", ":material/send:", "pages/4_outreach.py",
            "Workspace", "Advance sequences and hand off"),
    NavItem("email_ops", "Email Ops", ":material/outgoing_mail:", "pages/5_email_ops.py",
            "Email", "Outbound queue, tracking and validation"),
    NavItem("inbox", "Inbox", ":material/inbox:", "pages/6_inbox.py",
            "Email", "Replies ingested over IMAP"),
    NavItem("scoring", "Scoring", ":material/rule:", "pages/7_scoring.py",
            "Records", "How the 0-100 score is built"),
    NavItem("history", "Search History", ":material/history:", "pages/8_history.py",
            "Records", "Every run, replayable"),
    NavItem("downloads", "Downloads", ":material/download:", "pages/9_downloads.py",
            "Records", "Exported workbooks and datasets"),
    NavItem("logs", "Logs", ":material/terminal:", "pages/10_logs.py",
            "Records", "Live and historical agent logs"),
    NavItem("settings", "API Settings", ":material/key:", "pages/11_api_settings.py",
            "System", "Credentials and connectivity"),
    NavItem("about", "About", ":material/info:", "pages/12_about.py",
            "System", "Architecture and versions"),
)

NAV_SECTIONS: Final[tuple[str, ...]] = ("Workspace", "Email", "Records", "System")

# --------------------------------------------------------------------------- #
# Pipeline vocabulary (mirrors the backend — never diverge from it)
# --------------------------------------------------------------------------- #

#: Personas accepted by ``agents.personalization_agent.personalize_messages``.
PersonaKey = Literal["founder", "sales_head", "dist_head", "finance", "digital"]

PERSONA_LABELS: Final[dict[str, str]] = {
    "founder": "Founder / MD",
    "sales_head": "Sales Head",
    "dist_head": "Distribution Head",
    "finance": "Finance / CFO",
    "digital": "Digital / IT Head",
}

#: Sequence steps as defined by ``agents.engagement_agent.SEQUENCE_STEPS``.
SEQUENCE_STEP_LABELS: Final[dict[int, str]] = {
    0: "Not started",
    1: "Email sent",
    2: "LinkedIn connect",
    3: "LinkedIn message",
    4: "WhatsApp",
    5: "Voice call task",
    6: "Breakup email",
}

CHANNEL_ICONS: Final[dict[str, str]] = {
    "email": "✉️",
    "linkedin_connect": "🔗",
    "linkedin_message": "💬",
    "whatsapp": "📱",
    "voice": "📞",
    "email_breakup": "👋",
}

#: Score bands used for badges and colour scales (inclusive lower bound).
SCORE_BANDS: Final[tuple[tuple[int, str, str], ...]] = (
    (75, "Hot", "success"),
    (55, "Warm", "info"),
    (30, "Cool", "warning"),
    (0, "Cold", "neutral"),
)

# --------------------------------------------------------------------------- #
# Pipeline stages (drive the progress UI)
# --------------------------------------------------------------------------- #


class Stage(NamedTuple):
    """One visible stage of a search run."""

    key: str
    label: str
    weight: float


PIPELINE_STAGES: Final[tuple[Stage, ...]] = (
    Stage("preflight", "Pre-flight checks", 0.03),
    Stage("icp", "Building ICP profile", 0.12),
    Stage("discovery", "Discovering companies", 0.35),
    Stage("enrichment", "Enriching & scoring", 0.40),
    Stage("persist", "Saving results", 0.10),
)

# --------------------------------------------------------------------------- #
# Result table
# --------------------------------------------------------------------------- #

#: Preferred column order for the results grid; unknown columns are appended.
RESULT_COLUMN_ORDER: Final[tuple[str, ...]] = (
    "company_name",
    "total_score",
    "classification",
    "category",
    "hq_city",
    "website",
    "linkedin_url",
    "contact_email",
    "contact_phone",
    "fit_score",
    "pain_score",
    "reachability_score",
    "timing_score",
    "confidence_label",
    "assigned_persona",
    "pain_signals_detected",
    "timing_signals",
    "decision_maker_mentions",
    "estimated_size",
    "disqualified",
    "source_url",
)

#: Columns shown by default (the rest are opt-in via column selection).
DEFAULT_VISIBLE_COLUMNS: Final[tuple[str, ...]] = (
    "company_name",
    "total_score",
    "classification",
    "category",
    "hq_city",
    "website",
    "contact_email",
    "fit_score",
    "pain_score",
    "reachability_score",
    "timing_score",
)

#: Human-readable headers for exports and the grid.
COLUMN_LABELS: Final[dict[str, str]] = {
    "company_name": "Company",
    "total_score": "Score",
    "classification": "Tier",
    "category": "Category",
    "hq_city": "City",
    "website": "Website",
    "linkedin_url": "LinkedIn",
    "contact_email": "Email",
    "contact_phone": "Phone",
    "contact_emails": "Emails",
    "fit_score": "Fit",
    "pain_score": "Pain",
    "reachability_score": "Reach",
    "timing_score": "Timing",
    "confidence_label": "Confidence",
    "assigned_persona": "Persona",
    "pain_signals_detected": "Pain signals",
    "timing_signals": "Timing signals",
    "decision_maker_mentions": "Decision makers",
    "estimated_size": "Size",
    "disqualified": "Disqualified",
    "source_url": "Source",
    "is_enriched": "Enriched",
    "lead_confidence": "Confidence %",
}

# --------------------------------------------------------------------------- #
# Search form reference data
# --------------------------------------------------------------------------- #

INDUSTRIES: Final[tuple[str, ...]] = (
    "FMCG", "Food & Beverage", "Personal Care", "Pharmaceuticals",
    "Agri Inputs", "Home Care", "Apparel & Textiles", "Consumer Durables",
    "Building Materials", "Auto Components", "Packaging", "Other",
)

CATEGORIES_BY_INDUSTRY: Final[dict[str, tuple[str, ...]]] = {
    "FMCG": ("Packaged Foods", "Beverages", "Snacks", "Staples", "Confectionery"),
    "Food & Beverage": ("Dairy", "Bakery", "Frozen Foods", "Spices & Masala",
                        "Edible Oils", "Ready to Eat"),
    "Personal Care": ("Skin Care", "Hair Care", "Oral Care", "Cosmetics",
                      "Ayurvedic & Herbal"),
    "Pharmaceuticals": ("OTC", "Generics", "Nutraceuticals", "Ayurveda",
                        "Medical Devices"),
    "Agri Inputs": ("Seeds", "Fertilisers", "Crop Protection", "Farm Equipment"),
    "Home Care": ("Detergents", "Cleaners", "Air Care", "Insecticides"),
    "Apparel & Textiles": ("Ethnic Wear", "Innerwear", "Footwear", "Home Textiles"),
    "Consumer Durables": ("Small Appliances", "Kitchenware", "Electricals"),
    "Building Materials": ("Paints", "Tiles & Sanitaryware", "Cement", "Plywood"),
    "Auto Components": ("Aftermarket Parts", "Lubricants", "Tyres", "Batteries"),
    "Packaging": ("Flexible Packaging", "Rigid Packaging", "Labels"),
    "Other": ("General",),
}

SUBCATEGORY_HINTS: Final[dict[str, tuple[str, ...]]] = {
    "Snacks": ("Namkeen", "Chips", "Extruded Snacks"),
    "Dairy": ("Milk & Curd", "Ghee & Butter", "Cheese", "Paneer"),
    "Skin Care": ("Face Care", "Body Lotion", "Sunscreen"),
    "Hair Care": ("Shampoo", "Hair Oil", "Colourants"),
    "Seeds": ("Vegetable Seeds", "Field Crop Seeds", "Hybrid Seeds"),
    "Paints": ("Decorative", "Industrial", "Wood Coatings"),
}

INDIAN_STATES: Final[tuple[str, ...]] = (
    "Andhra Pradesh", "Assam", "Bihar", "Chhattisgarh", "Delhi NCR", "Goa",
    "Gujarat", "Haryana", "Himachal Pradesh", "Jammu & Kashmir", "Jharkhand",
    "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Odisha", "Punjab",
    "Rajasthan", "Tamil Nadu", "Telangana", "Uttar Pradesh", "Uttarakhand",
    "West Bengal", "Pan-India",
)

#: Default pain phrases injected into a synthesised ICP when the operator does
#: not supply their own.  These mirror the vocabulary the scoring schema and
#: discovery agent already recognise.
DEFAULT_PAIN_SIGNALS: Final[tuple[str, ...]] = (
    "WhatsApp order chaos",
    "manual order taking",
    "no secondary sales visibility",
    "distributor stock mismatch",
    "manual beat plan",
    "Tally only",
    "field team tracking",
)

# --------------------------------------------------------------------------- #
# Run bookkeeping
# --------------------------------------------------------------------------- #

RunStatus = Literal["queued", "running", "completed", "cancelled", "failed"]

RUN_STATUS_STYLES: Final[dict[str, tuple[str, str]]] = {
    "queued": ("Queued", "neutral"),
    "running": ("Running", "info"),
    "completed": ("Completed", "success"),
    "cancelled": ("Cancelled", "warning"),
    "failed": ("Failed", "danger"),
}

#: Outbound email lifecycle states, mirroring ``email_system.models.EmailStatus``.
EMAIL_STATUS_TONES: Final[dict[str, str]] = {
    "queued": "neutral", "scheduled": "info", "sending": "info",
    "sent": "success", "delivered": "success", "replied": "success",
    "bounced": "warning", "failed": "danger", "cancelled": "neutral",
}

SEARCH_MODE_ICP: Final[str] = "icp_csv"
SEARCH_MODE_MANUAL: Final[str] = "manual"

EXPORT_FORMATS: Final[tuple[tuple[str, str, str], ...]] = (
    ("xlsx", "Excel workbook", "Formatted, multi-sheet, business ready"),
    ("csv", "CSV", "Flat file for spreadsheets and imports"),
    ("json", "JSON", "Full fidelity including nested score breakdowns"),
)
