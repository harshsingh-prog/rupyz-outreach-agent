"""
config.theme
============
Design tokens and the single stylesheet injected into every page.

The palette is deliberately minimal — one accent, one surface ramp, four
semantic states — so the product reads as a focused SaaS tool rather than a
dashboard demo.  Both themes share the same token *names*, which means every
component can be written once and re-themed for free.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Final, Literal

ThemeName = Literal["dark", "light"]


@dataclass(frozen=True, slots=True)
class Palette:
    """Named colour tokens for one theme."""

    bg: str
    surface: str
    surface_alt: str
    surface_hover: str
    border: str
    border_strong: str
    text: str
    text_muted: str
    text_faint: str
    accent: str
    accent_soft: str
    accent_text: str
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    danger: str
    danger_soft: str
    info: str
    info_soft: str
    neutral: str
    neutral_soft: str


DARK: Final[Palette] = Palette(
    bg="#0B0D10",
    surface="#12151A",
    surface_alt="#171B21",
    surface_hover="#1C212A",
    border="#232936",
    border_strong="#31394A",
    text="#E9EDF4",
    text_muted="#9BA6B8",
    text_faint="#68738A",
    accent="#5B8CFF",
    accent_soft="rgba(91,140,255,0.14)",
    accent_text="#FFFFFF",
    success="#3FCF8E",
    success_soft="rgba(63,207,142,0.14)",
    warning="#F5B544",
    warning_soft="rgba(245,181,68,0.14)",
    danger="#FF6B6B",
    danger_soft="rgba(255,107,107,0.14)",
    info="#5B8CFF",
    info_soft="rgba(91,140,255,0.14)",
    neutral="#8A94A6",
    neutral_soft="rgba(138,148,166,0.14)",
)

LIGHT: Final[Palette] = Palette(
    bg="#F7F8FA",
    surface="#FFFFFF",
    surface_alt="#F1F3F7",
    surface_hover="#E9EDF3",
    border="#E2E6EE",
    border_strong="#CBD2DE",
    text="#111826",
    text_muted="#5A6577",
    text_faint="#8A94A6",
    accent="#2C5CE6",
    accent_soft="rgba(44,92,230,0.10)",
    accent_text="#FFFFFF",
    success="#129A6A",
    success_soft="rgba(18,154,106,0.12)",
    warning="#B87A0B",
    warning_soft="rgba(184,122,11,0.12)",
    danger="#D63B3B",
    danger_soft="rgba(214,59,59,0.12)",
    info="#2C5CE6",
    info_soft="rgba(44,92,230,0.10)",
    neutral="#6B7688",
    neutral_soft="rgba(107,118,136,0.12)",
)

PALETTES: Final[dict[str, Palette]] = {"dark": DARK, "light": LIGHT}

#: Ordered colours for categorical Plotly traces.
CHART_SEQUENCE: Final[tuple[str, ...]] = (
    "#5B8CFF", "#3FCF8E", "#F5B544", "#C77DFF", "#4CC9F0",
    "#FF6B6B", "#89DDFF", "#B5E48C",
)


def palette_for(theme: ThemeName) -> Palette:
    """Return the :class:`Palette` for *theme*, defaulting to dark."""
    return PALETTES.get(theme, DARK)


def _css_variables(palette: Palette) -> str:
    """Render a palette as a CSS custom-property block."""
    return "\n".join(f"  --rz-{k.replace('_', '-')}: {v};" for k, v in asdict(palette).items())


def build_stylesheet(theme: ThemeName = "dark") -> str:
    """
    Build the complete ``<style>`` block for a theme.

    Parameters
    ----------
    theme : ThemeName
        ``"dark"`` or ``"light"``.

    Returns
    -------
    str
        HTML string ready to pass to ``st.markdown(..., unsafe_allow_html=True)``.
    """
    palette = palette_for(theme)
    return f"""
<style>
:root {{
{_css_variables(palette)}
  --rz-radius: 12px;
  --rz-radius-sm: 8px;
  --rz-shadow: 0 1px 2px rgba(0,0,0,0.06), 0 8px 24px rgba(0,0,0,0.08);
  --rz-font: "Inter", "Segoe UI", -apple-system, BlinkMacSystemFont, sans-serif;
  --rz-mono: "JetBrains Mono", "SFMono-Regular", Consolas, monospace;
}}

/* ---------- Shell ---------------------------------------------------- */
.stApp {{ background: var(--rz-bg); color: var(--rz-text); font-family: var(--rz-font); }}
.block-container {{ padding-top: 2.2rem; padding-bottom: 4rem; max-width: 1480px; }}
[data-testid="stHeader"] {{ background: transparent; }}
#MainMenu, footer, [data-testid="stDecoration"] {{ visibility: hidden; }}

h1, h2, h3, h4 {{ font-family: var(--rz-font); color: var(--rz-text); letter-spacing: -0.02em; }}
h1 {{ font-size: 1.75rem; font-weight: 650; }}
h2 {{ font-size: 1.3rem; font-weight: 620; }}
h3 {{ font-size: 1.05rem; font-weight: 600; }}
p, li, label, .stMarkdown {{ color: var(--rz-text); }}

/* ---------- Sidebar --------------------------------------------------- */
[data-testid="stSidebar"] {{
  background: var(--rz-surface);
  border-right: 1px solid var(--rz-border);
}}
[data-testid="stSidebar"] .block-container {{ padding-top: 1.25rem; }}
[data-testid="stSidebarNav"] {{ display: none; }}

.rz-brand {{ display: flex; align-items: center; gap: 10px; padding: 2px 4px 14px; }}
.rz-brand-mark {{
  width: 34px; height: 34px; border-radius: 9px; flex: none;
  background: linear-gradient(135deg, var(--rz-accent), #8B5CF6);
  display: flex; align-items: center; justify-content: center;
  color: #fff; font-weight: 700; font-size: 15px; letter-spacing: -0.5px;
}}
.rz-brand-name {{ font-size: 15px; font-weight: 650; line-height: 1.15; color: var(--rz-text); }}
.rz-brand-sub {{ font-size: 11px; color: var(--rz-text-faint); letter-spacing: 0.02em; }}

.rz-nav-section {{
  font-size: 10.5px; font-weight: 600; letter-spacing: 0.09em;
  text-transform: uppercase; color: var(--rz-text-faint);
  margin: 14px 0 4px 6px;
}}
[data-testid="stSidebar"] [data-testid="stPageLink"] a {{
  border-radius: var(--rz-radius-sm); padding: 7px 10px; margin: 1px 0;
  color: var(--rz-text-muted); font-size: 13.5px; font-weight: 500;
  transition: background 120ms ease, color 120ms ease;
}}
[data-testid="stSidebar"] [data-testid="stPageLink"] a:hover {{
  background: var(--rz-surface-hover); color: var(--rz-text);
}}
[data-testid="stSidebar"] [data-testid="stPageLink"] a[aria-current="page"],
[data-testid="stSidebar"] [data-testid="stPageLink"] a.active {{
  background: var(--rz-accent-soft); color: var(--rz-accent); font-weight: 600;
}}

/* ---------- Page header ---------------------------------------------- */
.rz-page-head {{ margin-bottom: 1.35rem; }}
.rz-page-title {{
  font-size: 1.65rem; font-weight: 650; letter-spacing: -0.025em;
  color: var(--rz-text); margin: 0;
}}
.rz-page-sub {{ font-size: 0.9rem; color: var(--rz-text-muted); margin-top: 3px; }}
.rz-divider {{ height: 1px; background: var(--rz-border); margin: 1.1rem 0 1.35rem; border: 0; }}

/* ---------- Cards ----------------------------------------------------- */
.rz-card {{
  background: var(--rz-surface); border: 1px solid var(--rz-border);
  border-radius: var(--rz-radius); padding: 16px 18px;
}}
.rz-metric {{
  background: var(--rz-surface); border: 1px solid var(--rz-border);
  border-radius: var(--rz-radius); padding: 15px 17px 14px;
  display: flex; flex-direction: column; gap: 6px; height: 100%;
  transition: border-color 140ms ease, transform 140ms ease;
}}
.rz-metric:hover {{ border-color: var(--rz-border-strong); transform: translateY(-1px); }}
.rz-metric-top {{ display: flex; align-items: center; justify-content: space-between; }}
.rz-metric-label {{
  font-size: 11px; font-weight: 600; letter-spacing: 0.07em;
  text-transform: uppercase; color: var(--rz-text-faint);
}}
.rz-metric-icon {{
  width: 26px; height: 26px; border-radius: 7px; display: flex;
  align-items: center; justify-content: center; font-size: 13px;
  background: var(--rz-accent-soft); color: var(--rz-accent);
}}
.rz-metric-value {{
  font-size: 1.7rem; font-weight: 660; letter-spacing: -0.03em;
  line-height: 1.05; color: var(--rz-text);
}}
.rz-metric-foot {{ font-size: 11.5px; color: var(--rz-text-muted); display: flex; gap: 6px; align-items: center; }}
.rz-delta-up {{ color: var(--rz-success); font-weight: 600; }}
.rz-delta-down {{ color: var(--rz-danger); font-weight: 600; }}
.rz-delta-flat {{ color: var(--rz-text-faint); font-weight: 600; }}

/* ---------- Badges ---------------------------------------------------- */
.rz-badge {{
  display: inline-flex; align-items: center; gap: 5px;
  padding: 2px 9px; border-radius: 999px;
  font-size: 11.5px; font-weight: 600; line-height: 1.7;
  border: 1px solid transparent; white-space: nowrap;
}}
.rz-badge.success {{ background: var(--rz-success-soft); color: var(--rz-success); }}
.rz-badge.warning {{ background: var(--rz-warning-soft); color: var(--rz-warning); }}
.rz-badge.danger  {{ background: var(--rz-danger-soft);  color: var(--rz-danger);  }}
.rz-badge.info    {{ background: var(--rz-info-soft);    color: var(--rz-info);    }}
.rz-badge.neutral {{ background: var(--rz-neutral-soft); color: var(--rz-neutral); }}
.rz-dot {{ width: 6px; height: 6px; border-radius: 50%; background: currentColor; flex: none; }}

/* ---------- Live status ---------------------------------------------- */
.rz-live {{
  display: inline-flex; align-items: center; gap: 8px;
  font-size: 12.5px; font-weight: 550; color: var(--rz-text-muted);
}}
.rz-pulse {{
  width: 8px; height: 8px; border-radius: 50%; background: var(--rz-accent);
  box-shadow: 0 0 0 0 var(--rz-accent); animation: rz-pulse 1.6s infinite;
}}
@keyframes rz-pulse {{
  0%   {{ box-shadow: 0 0 0 0 var(--rz-accent-soft); opacity: 1; }}
  70%  {{ box-shadow: 0 0 0 9px rgba(0,0,0,0); opacity: 0.75; }}
  100% {{ box-shadow: 0 0 0 0 rgba(0,0,0,0); opacity: 1; }}
}}
.rz-shimmer {{
  background: linear-gradient(90deg, var(--rz-surface-alt) 25%, var(--rz-surface-hover) 37%, var(--rz-surface-alt) 63%);
  background-size: 400% 100%; animation: rz-shimmer 1.35s ease infinite;
  border-radius: var(--rz-radius-sm); height: 14px;
}}
@keyframes rz-shimmer {{ 0% {{ background-position: 100% 50%; }} 100% {{ background-position: 0 50%; }} }}

/* ---------- Log console ---------------------------------------------- */
.rz-console {{
  background: var(--rz-bg); border: 1px solid var(--rz-border);
  border-radius: var(--rz-radius-sm); padding: 12px 14px;
  font-family: var(--rz-mono); font-size: 11.5px; line-height: 1.65;
  max-height: 340px; overflow-y: auto; white-space: pre-wrap; word-break: break-word;
}}
.rz-log-time  {{ color: var(--rz-text-faint); }}
.rz-log-INFO    {{ color: var(--rz-text-muted); }}
.rz-log-DEBUG   {{ color: var(--rz-text-faint); }}
.rz-log-WARNING {{ color: var(--rz-warning); }}
.rz-log-ERROR   {{ color: var(--rz-danger); }}
.rz-log-SUCCESS {{ color: var(--rz-success); }}

/* ---------- Empty state ---------------------------------------------- */
.rz-empty {{
  border: 1px dashed var(--rz-border-strong); border-radius: var(--rz-radius);
  padding: 42px 24px; text-align: center; background: var(--rz-surface);
}}
.rz-empty-icon {{ font-size: 26px; opacity: 0.55; }}
.rz-empty-title {{ font-weight: 620; margin-top: 8px; color: var(--rz-text); }}
.rz-empty-body {{ font-size: 13px; color: var(--rz-text-muted); margin-top: 4px; }}

/* ---------- Streamlit widget polish ---------------------------------- */
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {{
  border-radius: var(--rz-radius-sm); border: 1px solid var(--rz-border-strong);
  font-weight: 550; font-size: 13.5px; transition: all 130ms ease;
}}
.stButton > button:hover, .stDownloadButton > button:hover {{
  border-color: var(--rz-accent); color: var(--rz-accent);
}}
.stButton > button[kind="primary"], .stFormSubmitButton > button {{
  background: var(--rz-accent); border-color: var(--rz-accent); color: var(--rz-accent-text);
}}
.stButton > button[kind="primary"]:hover, .stFormSubmitButton > button:hover {{
  filter: brightness(1.08); color: var(--rz-accent-text);
}}
[data-testid="stMetric"] {{
  background: var(--rz-surface); border: 1px solid var(--rz-border);
  border-radius: var(--rz-radius); padding: 14px 16px;
}}
[data-testid="stExpander"] {{
  border: 1px solid var(--rz-border); border-radius: var(--rz-radius);
  background: var(--rz-surface); overflow: hidden;
}}
[data-testid="stExpander"] summary {{ font-weight: 560; font-size: 13.5px; }}
[data-testid="stDataFrame"] {{ border: 1px solid var(--rz-border); border-radius: var(--rz-radius); }}
.stTabs [data-baseweb="tab-list"] {{ gap: 2px; border-bottom: 1px solid var(--rz-border); }}
.stTabs [data-baseweb="tab"] {{
  height: 38px; padding: 0 14px; font-size: 13.5px; font-weight: 550;
  color: var(--rz-text-muted); background: transparent;
}}
.stTabs [aria-selected="true"] {{ color: var(--rz-accent); }}
.stProgress > div > div > div > div {{ background: var(--rz-accent); }}
input, textarea, .stTextInput input, .stNumberInput input {{ font-size: 13.5px !important; }}
.stAlert {{ border-radius: var(--rz-radius); font-size: 13.5px; }}
hr {{ border-color: var(--rz-border); }}
code {{ font-family: var(--rz-mono); font-size: 12px; background: var(--rz-surface-alt);
        padding: 1px 5px; border-radius: 4px; color: var(--rz-accent); }}

/* ---------- Responsive ------------------------------------------------ */
@media (max-width: 900px) {{
  .block-container {{ padding-left: 1rem; padding-right: 1rem; }}
  .rz-metric-value {{ font-size: 1.45rem; }}
  .rz-page-title {{ font-size: 1.35rem; }}
}}
</style>
"""
