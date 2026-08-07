"""
backend_adapter.loader
======================
Locates and imports the existing ``rupyz_agent`` project — nothing more.

Why this exists
---------------
``rupyz_agent`` is a *flat* project: ``pipeline.py`` sits at the root and does
``sys.path.insert(0, PROJECT_ROOT)`` before importing ``config_loader`` and
``agents.*`` as top-level modules.  To import those same modules from an
external Streamlit app, the backend root must be on ``sys.path`` too.

This module does exactly that, once per process, and then hands back module
objects.  Every import is lazy and cached: a page that never runs a search
never pays the cost of importing ``openai``, and an operator without the
backend installed still gets a usable Settings page instead of a crash.

**No backend file is read, written, or patched here.**
"""

from __future__ import annotations

import importlib
import logging
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Final

from config.settings import discover_backend_root, get_settings
from utils.errors import BackendUnavailableError

logger = logging.getLogger("rupyz_studio.adapter")

_LOCK: Final[threading.RLock] = threading.RLock()
_MODULE_CACHE: dict[str, ModuleType] = {}
_PATH_INSTALLED: list[str] = []

#: Backend modules the UI is allowed to import, by dotted name.
BACKEND_MODULES: Final[tuple[str, ...]] = (
    "config_loader",
    "pipeline",
    "agents.icp_agent",
    "agents.discovery_agent",
    "agents.enrichment_agent",
    "agents.personalization_agent",
    "agents.engagement_agent",
    "agents.handoff_agent",
    "scoring.scoring_engine",
    "models.lead",
    "email_system",
    "email_system.validation",
    "email_system.generation",
)


@dataclass(frozen=True, slots=True)
class BackendStatus:
    """Result of probing the backend installation."""

    available: bool
    root: Path | None
    modules_ok: tuple[str, ...] = ()
    modules_failed: tuple[tuple[str, str], ...] = ()
    message: str = ""

    @property
    def healthy(self) -> bool:
        """True when the backend imported with no module failures."""
        return self.available and not self.modules_failed


def backend_root() -> Path:
    """
    Return the resolved backend directory.

    Raises
    ------
    BackendUnavailableError
        When ``rupyz_agent`` cannot be found.
    """
    root = get_settings().backend_root or discover_backend_root()
    if root is None:
        raise BackendUnavailableError(
            "The rupyz_agent project could not be found. Set RUPYZ_BACKEND_PATH "
            "or place this app next to the rupyz_agent folder."
        )
    return root


def ensure_on_path() -> Path:
    """
    Put the backend root (and its parent) on ``sys.path``.

    Idempotent and thread-safe.

    Returns
    -------
    pathlib.Path
        The backend root that was installed.
    """
    root = backend_root()
    with _LOCK:
        for entry in (str(root), str(root.parent)):
            if entry not in sys.path:
                sys.path.insert(0, entry)
                _PATH_INSTALLED.append(entry)
                logger.debug("sys.path += %s", entry)
    return root


def load(module_name: str) -> ModuleType:
    """
    Import a backend module by dotted name and cache it.

    Parameters
    ----------
    module_name : str
        One of :data:`BACKEND_MODULES`, e.g. ``"agents.discovery_agent"``.

    Returns
    -------
    types.ModuleType

    Raises
    ------
    BackendUnavailableError
        When the backend is missing or the module fails to import.
    """
    with _LOCK:
        cached = _MODULE_CACHE.get(module_name)
        if cached is not None:
            return cached

    ensure_on_path()
    try:
        module = importlib.import_module(module_name)
    except BackendUnavailableError:
        raise
    except Exception as exc:  # noqa: BLE001 - surfaced as a friendly error upstream
        logger.error("Could not import backend module %s: %s", module_name, exc)
        raise BackendUnavailableError(
            f"Backend module '{module_name}' failed to import: {exc}"
        ) from exc

    with _LOCK:
        _MODULE_CACHE[module_name] = module
    return module


def attr(module_name: str, attribute: str) -> Any:
    """
    Fetch a single attribute (usually a function) from a backend module.

    This is the *only* way the rest of the app reaches backend code, which
    keeps the coupling surface small and greppable.
    """
    module = load(module_name)
    try:
        return getattr(module, attribute)
    except AttributeError as exc:
        raise BackendUnavailableError(
            f"'{module_name}' has no attribute '{attribute}'. The backend version "
            f"may differ from the one this UI was built against."
        ) from exc


def try_load(module_name: str) -> ModuleType | None:
    """Import a module, returning ``None`` instead of raising."""
    try:
        return load(module_name)
    except BackendUnavailableError:
        return None


def probe(modules: tuple[str, ...] = BACKEND_MODULES) -> BackendStatus:
    """
    Import every backend module and report what worked.

    Used by the About and API Settings pages to show a health panel without
    ever letting an ImportError reach the browser.
    """
    try:
        root = backend_root()
    except BackendUnavailableError as exc:
        return BackendStatus(available=False, root=None, message=str(exc))

    ok: list[str] = []
    failed: list[tuple[str, str]] = []
    for name in modules:
        try:
            load(name)
            ok.append(name)
        except BackendUnavailableError as exc:
            failed.append((name, str(exc)))

    message = (
        f"{len(ok)}/{len(modules)} backend modules imported"
        if failed else f"All {len(ok)} backend modules imported"
    )
    return BackendStatus(
        available=True,
        root=root,
        modules_ok=tuple(ok),
        modules_failed=tuple(failed),
        message=message,
    )


def backend_version() -> str:
    """Best-effort backend version string, derived from the README heading."""
    try:
        readme = backend_root() / "README.md"
        if readme.exists():
            for line in readme.read_text(encoding="utf-8", errors="replace").splitlines()[:20]:
                if line.lower().startswith("# "):
                    return line[2:].strip()[:80]
    except Exception:  # noqa: BLE001
        pass
    return "rupyz_agent (version not declared)"


def clear_module_cache() -> None:
    """Forget cached module objects (used after the backend path changes)."""
    with _LOCK:
        _MODULE_CACHE.clear()
