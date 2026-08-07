"""
config.settings
===============
Central application settings for Rupyz Studio.

Everything the UI layer needs to know about *where things live* and *how the
app behaves* is resolved here — exactly once — and exposed through the cached
:func:`get_settings` accessor.  No module outside this file should compute a
path or read an environment variable directly.

The backend (``rupyz_agent``) is never modified: settings only *locate* it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

# --------------------------------------------------------------------------- #
# Path anchors
# --------------------------------------------------------------------------- #

#: Directory containing ``app.py`` (the Streamlit entry-point).
APP_ROOT: Path = Path(__file__).resolve().parent.parent

#: Environment variable that lets an operator pin the backend location.
BACKEND_PATH_ENV: str = "RUPYZ_BACKEND_PATH"

#: Environment variable that relocates the writable data directory. Useful when
#: the project itself lives on a synced or read-only volume.
DATA_DIR_ENV: str = "RUPYZ_STUDIO_DATA_DIR"


def _data_root() -> Path:
    """Return the writable data root, honouring :data:`DATA_DIR_ENV`."""
    override = os.getenv(DATA_DIR_ENV)
    return Path(override).expanduser().resolve() if override else APP_ROOT / "data"

#: Candidate locations searched (in order) for the ``rupyz_agent`` package.
_BACKEND_CANDIDATES: tuple[str, ...] = (
    "rupyz_agent",
    "../rupyz_agent",
    "../../rupyz_agent",
    ".",
    "..",
)


def _looks_like_backend(path: Path) -> bool:
    """Return True when *path* contains the rupyz agent package markers."""
    return (path / "agents").is_dir() and (path / "config_loader.py").is_file()


def discover_backend_root(explicit: str | os.PathLike[str] | None = None) -> Path | None:
    """
    Locate the ``rupyz_agent`` project root.

    Resolution order
    ----------------
    1. *explicit* argument, when supplied.
    2. ``$RUPYZ_BACKEND_PATH`` environment variable.
    3. Conventional locations relative to the Streamlit app (see
       :data:`_BACKEND_CANDIDATES`).

    Parameters
    ----------
    explicit : str | os.PathLike[str] | None
        Caller-supplied override, typically from a settings form.

    Returns
    -------
    pathlib.Path | None
        Absolute path to the backend root, or ``None`` when not found.
    """
    if explicit:
        candidate = Path(explicit).expanduser().resolve()
        return candidate if _looks_like_backend(candidate) else None

    env_value = os.getenv(BACKEND_PATH_ENV)
    if env_value:
        candidate = Path(env_value).expanduser().resolve()
        if _looks_like_backend(candidate):
            return candidate

    for rel in _BACKEND_CANDIDATES:
        candidate = (APP_ROOT / rel).resolve()
        if _looks_like_backend(candidate):
            return candidate
    return None


# --------------------------------------------------------------------------- #
# Settings object
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class AppSettings:
    """
    Immutable, process-wide application settings.

    Attributes
    ----------
    app_name, app_tagline, app_version
        Branding shown in the sidebar, page titles and the About page.
    app_root
        Directory containing ``app.py``.
    backend_root
        Resolved ``rupyz_agent`` directory, or ``None`` when unavailable.
    data_dir, runs_dir, exports_dir, logs_dir
        Writable working directories, created eagerly on first access.
    history_db_path
        SQLite file backing search history (separate from the backend's
        ``rupyz_leads.db`` so the two never contend).
    vault_path, vault_key_path
        Encrypted credential store and its local key file.
    max_log_lines
        Ring-buffer size for the in-app log console.
    default_max_results, default_batch_size, default_concurrency
        Form defaults, overridable per run.
    poll_interval_seconds
        UI refresh cadence while a job is running.
    """

    app_name: str = "Rupyz Studio"
    app_tagline: str = "Agentic lead intelligence"
    app_version: str = "1.0.0"

    app_root: Path = APP_ROOT
    backend_root: Path | None = None

    data_dir: Path = field(default_factory=_data_root)
    runs_dir: Path = field(default_factory=lambda: _data_root() / "runs")
    exports_dir: Path = field(default_factory=lambda: _data_root() / "exports")
    logs_dir: Path = field(default_factory=lambda: _data_root() / "logs")
    uploads_dir: Path = field(default_factory=lambda: _data_root() / "uploads")

    history_db_path: Path = field(default_factory=lambda: _data_root() / "studio_history.db")
    vault_path: Path = field(default_factory=lambda: _data_root() / ".credentials.enc")
    vault_key_path: Path = field(default_factory=lambda: _data_root() / ".vault.key")

    max_log_lines: int = 2_000
    default_max_results: int = 50
    default_batch_size: int = 50
    default_concurrency: int = 5
    poll_interval_seconds: float = 1.0
    request_timeout_seconds: int = 20

    def ensure_directories(self) -> None:
        """Create every writable directory this app depends on."""
        for directory in (
            self.data_dir,
            self.runs_dir,
            self.exports_dir,
            self.logs_dir,
            self.uploads_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    def run_dir(self, run_id: str) -> Path:
        """Return (and create) the artifact directory for a single run."""
        target = self.runs_dir / run_id
        target.mkdir(parents=True, exist_ok=True)
        return target

    @property
    def backend_available(self) -> bool:
        """True when the rupyz_agent backend was located on disk."""
        return self.backend_root is not None


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """
    Return the cached :class:`AppSettings` singleton.

    Directories are created on first call, so callers can assume every path
    on the returned object is writable.
    """
    settings = AppSettings(backend_root=discover_backend_root())
    settings.ensure_directories()
    return settings


def reset_settings_cache() -> None:
    """Drop the cached settings (used after the backend path is changed)."""
    get_settings.cache_clear()
