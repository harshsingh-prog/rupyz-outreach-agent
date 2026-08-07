"""
Rupyz Studio — Streamlit control surface for the rupyz multi-agent pipeline.

Run with::

    streamlit run app.py

This module is the router only.  It declares the page graph, hides Streamlit's
default navigation in favour of the custom sidebar in
:mod:`components.layout`, and hands control to the selected page module.

Architecture
------------
``pages/`` renders, ``services/`` orchestrates, ``backend_adapter/`` is the one
and only bridge to ``rupyz_agent``.  No page imports an agent directly.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import streamlit as st

# Ensure the app package is importable regardless of the working directory
# Streamlit was launched from.
APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from components import state  # noqa: E402
from components.layout import configure_page  # noqa: E402
from config.constants import NAV_ITEMS  # noqa: E402
from config.settings import get_settings  # noqa: E402
from utils.logging_utils import install_root_handler  # noqa: E402


def _build_navigation() -> "st.navigation":  # type: ignore[valid-type]
    """Declare the page graph with the built-in nav hidden."""
    pages = {
        item.module: st.Page(
            item.module, title=item.label, icon=item.icon, url_path=item.key,
            default=item.key == "dashboard",
        )
        for item in NAV_ITEMS
    }
    # Registered so components.layout can link by object rather than by path.
    state.init()
    state.register_pages(pages)
    return st.navigation(list(pages.values()), position="hidden")


def main() -> None:
    """Entry point: configure, log, route."""
    settings = get_settings()
    configure_page()
    install_root_handler(capacity=settings.max_log_lines)
    logging.getLogger("rupyz_studio").debug(
        "Studio starting — backend=%s", settings.backend_root or "not found"
    )
    _build_navigation().run()


main()
