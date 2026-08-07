"""
components.feedback
===================
Every way this app tells the operator something: errors, empty states,
loading skeletons and validation summaries.

The important rule lives here — :func:`show_error` accepts a
:class:`~utils.errors.FriendlyError` and renders title, message and next
action, keeping the traceback tucked inside a collapsed expander for whoever
needs it.
"""

from __future__ import annotations

import html
from typing import Iterable, Sequence

import streamlit as st

from utils.errors import FriendlyError
from utils.validators import ValidationResult


def show_error(error: FriendlyError, *, show_detail: bool = True) -> None:
    """
    Render a friendly failure.

    Parameters
    ----------
    error : FriendlyError
        The classified failure.
    show_detail : bool
        Offer the technical detail in a collapsed expander.
    """
    body = f"**{error.title}**\n\n{error.message}\n\n**What to do:** {error.action}"
    if error.severity == "warning":
        st.warning(body)
    elif error.severity == "info":
        st.info(body)
    else:
        st.error(body)

    if show_detail and error.detail:
        with st.expander("Technical detail (for your engineering team)", expanded=False):
            st.code(error.detail[-4_000:], language="text")


def show_validation(result: ValidationResult, *, show_warnings: bool = True) -> None:
    """Render a :class:`ValidationResult` as compact callouts."""
    for message in result.errors:
        st.error(message)
    if show_warnings:
        for message in result.warnings:
            st.warning(message)


def empty_state(
    title: str,
    body: str = "",
    icon: str = "📭",
    *,
    action_label: str = "",
    action_key: str = "",
    action_page: str = "",
) -> bool:
    """
    Render a dashed empty-state card with an optional call to action.

    Returns
    -------
    bool
        True when the action button was clicked this run.
    """
    st.markdown(
        f"""
        <div class="rz-empty">
          <div class="rz-empty-icon">{html.escape(icon)}</div>
          <div class="rz-empty-title">{html.escape(title)}</div>
          <div class="rz-empty-body">{html.escape(body)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if not action_label:
        return False

    left, middle, right = st.columns([1, 1, 1])
    with middle:
        if action_page:
            from components.layout import nav_link

            nav_link(action_page, action_label, ":material/arrow_forward:")
            return False
        return st.button(action_label, key=action_key or f"empty_{title}",
                         use_container_width=True, type="primary")


def skeleton(rows: int = 3, *, widths: Sequence[int] = (90, 70, 80)) -> None:
    """Render shimmering placeholder bars while data loads."""
    bars = "".join(
        f'<div class="rz-shimmer" style="width:{widths[i % len(widths)]}%;'
        f'margin-bottom:10px;"></div>'
        for i in range(rows)
    )
    st.markdown(bars, unsafe_allow_html=True)


def live_indicator(label: str) -> None:
    """Render a pulsing dot with a status label."""
    st.markdown(
        f'<div class="rz-live"><span class="rz-pulse"></span>{html.escape(label)}</div>',
        unsafe_allow_html=True,
    )


def notice_list(messages: Iterable[str], *, icon: str = "ℹ️") -> None:
    """Render a short list of advisory messages."""
    for message in messages:
        st.caption(f"{icon} {message}")


def confirm_button(
    label: str,
    *,
    key: str,
    confirm_label: str = "Confirm",
    help_text: str = "",
    danger: bool = True,
) -> bool:
    """
    A two-click destructive action.

    The first click arms the button; the second performs it.  Returns True only
    on the confirming click.
    """
    armed_key = f"{key}__armed"
    if st.session_state.get(armed_key):
        columns = st.columns([1, 1])
        with columns[0]:
            confirmed = st.button(
                confirm_label, key=f"{key}__yes", type="primary", use_container_width=True
            )
        with columns[1]:
            if st.button("Cancel", key=f"{key}__no", use_container_width=True):
                st.session_state[armed_key] = False
                st.rerun()
        if confirmed:
            st.session_state[armed_key] = False
            return True
        return False

    if st.button(label, key=key, help=help_text or None, use_container_width=True,
                 type="secondary" if danger else "primary"):
        st.session_state[armed_key] = True
        st.rerun()
    return False


def drain_toasts() -> None:
    """Display any toasts queued before the last rerun."""
    from components import state

    for toast in state.drain_toasts():
        st.toast(toast["message"], icon=toast.get("icon") or "✅")
