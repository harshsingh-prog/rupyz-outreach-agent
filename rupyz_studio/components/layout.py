"""
components.layout
=================
The application shell: page config, stylesheet injection, sidebar and headers.

``bootstrap()`` is the single call every page makes first.  It is idempotent
and cheap on reruns, so pages stay free of setup boilerplate.
"""

from __future__ import annotations

import html
from typing import Sequence

import streamlit as st

from components import state
from config.constants import NAV_ITEMS, NAV_SECTIONS
from config.settings import get_settings
from config.theme import build_stylesheet
from utils.logging_utils import install_root_handler


def configure_page(title: str = "", icon: str = "◆") -> None:
    """
    Apply ``st.set_page_config`` once per session.

    Streamlit raises if this is called twice, so the call is guarded.
    """
    settings = get_settings()
    if st.session_state.get("_rz_page_configured"):
        return
    st.set_page_config(
        page_title=f"{title} · {settings.app_name}" if title else settings.app_name,
        page_icon=icon,
        layout="wide",
        initial_sidebar_state="expanded",
        menu_items={
            "About": f"{settings.app_name} {settings.app_version} — "
                     "a control surface for the rupyz multi-agent pipeline.",
        },
    )
    st.session_state["_rz_page_configured"] = True


def apply_theme() -> None:
    """Inject the stylesheet for the currently selected theme."""
    st.markdown(build_stylesheet(state.current_theme()), unsafe_allow_html=True)  # type: ignore[arg-type]


def bootstrap(title: str = "") -> None:
    """
    Prepare a page: config, session state, logging, theme, sidebar and toasts.

    Every page module calls this exactly once, before rendering anything.
    """
    configure_page(title)
    state.init()
    st.session_state[_NAV_COUNTER_KEY] = 0
    settings = get_settings()
    install_root_handler(capacity=settings.max_log_lines)
    apply_theme()
    _sidebar()
    from components.feedback import drain_toasts

    drain_toasts()


_NAV_COUNTER_KEY = "_rz_nav_counter"


def _next_nav_key(module_path: str) -> str:
    """Return a key that stays unique even when a page is linked twice."""
    index = int(st.session_state.get(_NAV_COUNTER_KEY, 0)) + 1
    st.session_state[_NAV_COUNTER_KEY] = index
    return f"nav_{module_path}_{index}"


def nav_link(module_path: str, label: str, icon: str = "") -> None:
    """
    Render a navigation link that works in every execution mode.

    ``st.page_link`` only resolves a path when that page belongs to the active
    navigation graph, which is not the case when a page module runs on its own
    (tests, or ``streamlit run pages/...``). This links by registered page
    object when possible, falls back to the path, and finally degrades to a
    button plus ``st.switch_page`` — so the shell can never crash on
    navigation.
    """
    target = state.page_object(module_path) or module_path
    try:
        st.page_link(target, label=label, icon=icon or None)
        return
    except Exception:  # noqa: BLE001 - unregistered page, older Streamlit, etc.
        pass
    if st.button(label, key=_next_nav_key(module_path), use_container_width=True):
        try:
            st.switch_page(target)
        except Exception:  # noqa: BLE001 - nothing to switch to in isolated mode
            st.info(f"Open **{label}** from the sidebar.")


def _sidebar() -> None:
    """Render the brand block, grouped navigation, status and theme toggle."""
    settings = get_settings()
    with st.sidebar:
        st.markdown(
            f"""
            <div class="rz-brand">
              <div class="rz-brand-mark">R</div>
              <div>
                <div class="rz-brand-name">{html.escape(settings.app_name)}</div>
                <div class="rz-brand-sub">{html.escape(settings.app_tagline)}</div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        for section in NAV_SECTIONS:
            st.markdown(
                f'<div class="rz-nav-section">{html.escape(section)}</div>',
                unsafe_allow_html=True,
            )
            for item in NAV_ITEMS:
                if item.section != section:
                    continue
                nav_link(item.module, item.label, item.icon)

        st.markdown('<hr class="rz-divider"/>', unsafe_allow_html=True)
        _status_block()

        theme = state.current_theme()
        if st.button(
            "Light mode" if theme == "dark" else "Dark mode",
            key="rz_theme_toggle", use_container_width=True,
            icon=":material/light_mode:" if theme == "dark" else ":material/dark_mode:",
        ):
            state.toggle_theme()
            st.rerun()

        st.caption(f"v{settings.app_version}")


def _status_block() -> None:
    """Show credential and backend readiness without ever raising."""
    from services.credentials import get_store

    try:
        status = get_store().status_summary()
    except Exception:  # noqa: BLE001 - the sidebar must always render
        status = {"openai": False, "serp": False, "ready": False}

    backend_ok = get_settings().backend_available
    rows = (
        ("Agent backend", backend_ok),
        ("OpenAI key", bool(status.get("openai"))),
        ("SERP key", bool(status.get("serp"))),
    )
    chips = "".join(
        f'<div style="display:flex;align-items:center;gap:7px;font-size:12px;'
        f'color:var(--rz-text-muted);padding:2px 4px;">'
        f'<span class="rz-dot" style="color:var(--rz-{"success" if ok else "danger"});">'
        f"</span>{html.escape(label)}</div>"
        for label, ok in rows
    )
    st.markdown(chips, unsafe_allow_html=True)
    if not all(ok for _, ok in rows):
        nav_link("pages/11_api_settings.py", "Finish setup", ":material/settings:")


def page_header(
    title: str,
    subtitle: str = "",
    *,
    actions: Sequence[tuple[str, str]] = (),
) -> dict[str, bool]:
    """
    Render a page title block with optional right-aligned action buttons.

    Parameters
    ----------
    title : str
        Page title.
    subtitle : str
        One-line description under the title.
    actions : Sequence[tuple[str, str]]
        ``(key, label)`` pairs rendered as buttons.

    Returns
    -------
    dict[str, bool]
        ``{key: was_clicked}`` for each action.
    """
    clicked: dict[str, bool] = {}
    if actions:
        head, tail = st.columns([3, max(1, len(actions))])
    else:
        head, tail = st.container(), None

    with head:
        subtitle_html = (
            f'<div class="rz-page-sub">{html.escape(subtitle)}</div>' if subtitle else ""
        )
        st.markdown(
            f'<div class="rz-page-head">'
            f'<div class="rz-page-title">{html.escape(title)}</div>'
            f"{subtitle_html}</div>",
            unsafe_allow_html=True,
        )

    if actions and tail is not None:
        with tail:
            slots = st.columns(len(actions))
            for slot, (key, label) in zip(slots, actions):
                with slot:
                    clicked[key] = st.button(label, key=f"hdr_{key}", use_container_width=True)
    return clicked


def section(title: str, subtitle: str = "") -> None:
    """Render a section heading inside a page."""
    subtitle_html = (
        f'<div style="font-size:12.5px;color:var(--rz-text-muted);margin-top:2px;">'
        f"{html.escape(subtitle)}</div>" if subtitle else ""
    )
    st.markdown(
        f'<div style="margin:18px 0 10px;">'
        f'<div style="font-size:1.02rem;font-weight:620;">{html.escape(title)}</div>'
        f"{subtitle_html}</div>",
        unsafe_allow_html=True,
    )


def divider() -> None:
    """Render the app's thin horizontal rule."""
    st.markdown('<hr class="rz-divider"/>', unsafe_allow_html=True)


def card_open() -> None:
    """Open a surface card container (pair with :func:`card_close`)."""
    st.markdown('<div class="rz-card">', unsafe_allow_html=True)


def card_close() -> None:
    """Close a surface card container."""
    st.markdown("</div>", unsafe_allow_html=True)
