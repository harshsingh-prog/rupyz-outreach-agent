"""
components.state
================
Typed access to ``st.session_state``.

Streamlit's session state is a bare dict, which invites typos and scattered
defaults.  Every key this app uses is declared once here, with a getter that
supplies the default, so no page ever writes ``st.session_state["theme"]``
directly.
"""

from __future__ import annotations

from typing import Any, Final, TypeVar

import streamlit as st

from config.constants import DEFAULT_VISIBLE_COLUMNS
from config.settings import get_settings

T = TypeVar("T")

# --------------------------------------------------------------------------- #
# Keys
# --------------------------------------------------------------------------- #

THEME: Final[str] = "rz_theme"
ACTIVE_JOB: Final[str] = "rz_active_job"
LAST_RESULT: Final[str] = "rz_last_result"
LOADED_RUN: Final[str] = "rz_loaded_run"
VISIBLE_COLUMNS: Final[str] = "rz_visible_columns"
SELECTED_ROWS: Final[str] = "rz_selected_rows"
FORM_DEFAULTS: Final[str] = "rz_form_defaults"
CREDENTIALS_DIRTY: Final[str] = "rz_credentials_dirty"
CONNECTION_RESULTS: Final[str] = "rz_connection_results"
TOASTS: Final[str] = "rz_toasts"
OUTREACH_JOB: Final[str] = "rz_outreach_job"
NAV_PAGES: Final[str] = "rz_nav_pages"

_DEFAULTS: Final[dict[str, Any]] = {
    THEME: "dark",
    ACTIVE_JOB: None,
    LAST_RESULT: None,
    LOADED_RUN: None,
    VISIBLE_COLUMNS: list(DEFAULT_VISIBLE_COLUMNS),
    SELECTED_ROWS: [],
    FORM_DEFAULTS: {},
    CREDENTIALS_DIRTY: False,
    CONNECTION_RESULTS: {},
    TOASTS: [],
    OUTREACH_JOB: None,
    NAV_PAGES: {},
}


def init() -> None:
    """Populate any missing session-state keys with their defaults."""
    for key, default in _DEFAULTS.items():
        if key not in st.session_state:
            st.session_state[key] = (
                list(default) if isinstance(default, list)
                else dict(default) if isinstance(default, dict)
                else default
            )


def get(key: str, default: T | None = None) -> Any:
    """Read a session value, falling back to its registered default."""
    if key in st.session_state:
        return st.session_state[key]
    return _DEFAULTS.get(key, default)


def set_value(key: str, value: Any) -> None:
    """Write a session value."""
    st.session_state[key] = value


def clear(*keys: str) -> None:
    """Reset the given keys to their defaults."""
    for key in keys:
        default = _DEFAULTS.get(key)
        st.session_state[key] = (
            list(default) if isinstance(default, list)
            else dict(default) if isinstance(default, dict)
            else default
        )


# --------------------------------------------------------------------------- #
# Theme
# --------------------------------------------------------------------------- #


def current_theme() -> str:
    """Return the active theme name."""
    return str(get(THEME, "dark"))


def toggle_theme() -> str:
    """Flip between dark and light, returning the new theme."""
    new_theme = "light" if current_theme() == "dark" else "dark"
    set_value(THEME, new_theme)
    return new_theme


# --------------------------------------------------------------------------- #
# Jobs
# --------------------------------------------------------------------------- #


def active_job() -> Any:
    """Return the running search job, if any."""
    return get(ACTIVE_JOB)


def set_active_job(job: Any) -> None:
    """Store the running search job."""
    set_value(ACTIVE_JOB, job)


def clear_active_job() -> None:
    """Forget the running search job."""
    set_value(ACTIVE_JOB, None)


def last_result() -> Any:
    """Return the most recent completed :class:`RunResult`."""
    return get(LAST_RESULT)


def set_last_result(result: Any) -> None:
    """Remember the most recent completed run so pages can render it."""
    set_value(LAST_RESULT, result)


# --------------------------------------------------------------------------- #
# Toasts
# --------------------------------------------------------------------------- #


def push_toast(message: str, icon: str = "✅") -> None:
    """Queue a toast to show after the next rerun."""
    toasts = list(get(TOASTS, []))
    toasts.append({"message": message, "icon": icon})
    set_value(TOASTS, toasts)


def drain_toasts() -> list[dict[str, str]]:
    """Return and clear queued toasts."""
    toasts = list(get(TOASTS, []))
    set_value(TOASTS, [])
    return toasts


# --------------------------------------------------------------------------- #
# Navigation
# --------------------------------------------------------------------------- #


def register_pages(pages: dict[str, Any]) -> None:
    """
    Record the ``StreamlitPage`` objects built by ``app.py``.

    Linking by object is more reliable than linking by path: a path only
    resolves when the page belongs to the active navigation graph, whereas an
    object always does.
    """
    set_value(NAV_PAGES, pages)


def page_object(module_path: str) -> Any:
    """Return the registered page for *module_path*, or ``None``."""
    return dict(get(NAV_PAGES, {})).get(module_path)


def settings() -> Any:
    """Convenience re-export so pages import one module for context."""
    return get_settings()
