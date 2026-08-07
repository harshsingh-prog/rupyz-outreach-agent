"""
config_loader.py
----------------
Single, shared entry-point for reading ``config.yaml``.

This module exists so that every part of the system (pipeline + agents)
resolves configuration the *same* way and stops relying on hard-coded
values.  It deliberately has **no dependency on any other project module**
(only the standard library + PyYAML) so it can be imported from anywhere
without creating circular imports.

Resolution rules
----------------
* ``${ENV_VAR}`` placeholders in the YAML are expanded from the
  environment (missing vars resolve to an empty string), exactly as the
  original ``pipeline.load_config`` did — so behaviour is unchanged.
* The database path is resolved with this precedence:
    1. ``RUPYZ_DB_PATH`` environment variable (absolute or relative)
    2. ``db_path`` key in config.yaml (relative paths are resolved
       against the project root)
    3. ``rupyz_leads.db`` in the project root (final fallback)

Author : rupyz engineering
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

# Project root = the directory this file lives in.
PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"

# Sensible fallbacks used whenever a key is absent or config.yaml is missing.
_DEFAULT_THRESHOLDS = {
    "min_total_score": 30,
    "min_pain_score": 8,
    "handoff_pain_score": 18,
}
_DEFAULT_DISCOVERY = {
    "max_results": 200,
    "serp_results_per_query": 10,
}

# Cache of resolved configs keyed by the (string) path that produced them,
# so repeated calls don't re-read/re-parse the file on every agent call.
_CONFIG_CACHE: dict[str, dict[str, Any]] = {}


def _resolve_env(val: Any) -> Any:
    """Recursively expand ``${ENV_VAR}`` placeholders in a YAML value."""
    if isinstance(val, str) and val.startswith("${") and val.endswith("}"):
        return os.getenv(val[2:-1], "")
    if isinstance(val, dict):
        return {k: _resolve_env(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_resolve_env(i) for i in val]
    return val


def get_config(config_path: str | Path | None = None, *, use_cache: bool = True) -> dict[str, Any]:
    """
    Load and return the resolved configuration dictionary.

    Parameters
    ----------
    config_path : str | Path | None
        Path to config.yaml.  Defaults to ``<project_root>/config.yaml``.
    use_cache : bool
        Reuse a previously parsed result for the same path.  Set False to
        force a re-read (e.g. after the file changes within one process).

    Returns
    -------
    dict[str, Any]
        Resolved config, or ``{}`` if the file is missing or unreadable.
    """
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    cache_key = str(path)

    if use_cache and cache_key in _CONFIG_CACHE:
        return _CONFIG_CACHE[cache_key]

    if not path.exists():
        logger.warning("config.yaml not found at %s — using defaults / env vars", path)
        result: dict[str, Any] = {}
    else:
        try:
            with path.open(encoding="utf-8") as fh:
                raw = yaml.safe_load(fh) or {}
            result = _resolve_env(raw)
            logger.debug("Config loaded from %s", path)
        except (OSError, yaml.YAMLError) as exc:
            logger.error("Failed to read config.yaml at %s: %s — using defaults", path, exc)
            result = {}

    if use_cache:
        _CONFIG_CACHE[cache_key] = result
    return result


def clear_cache() -> None:
    """Drop the cached config (primarily for tests)."""
    _CONFIG_CACHE.clear()


def get_db_path(config_path: str | Path | None = None) -> Path:
    """
    Resolve the SQLite database path (see module docstring for precedence).

    Returns
    -------
    pathlib.Path
        Absolute or relative path to the SQLite file.
    """
    env_path = os.getenv("RUPYZ_DB_PATH")
    if env_path:
        return Path(env_path)

    cfg = get_config(config_path)
    db_value = cfg.get("db_path") or "rupyz_leads.db"
    db_path = Path(db_value)
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path
    return db_path


def get_scoring_thresholds(config_path: str | Path | None = None) -> dict[str, int]:
    """
    Return scoring thresholds with safe integer coercion and defaults.

    Keys: ``min_total_score``, ``min_pain_score``, ``handoff_pain_score``.
    """
    cfg = get_config(config_path)
    raw = cfg.get("scoring_thresholds") or {}
    out: dict[str, int] = {}
    for key, default in _DEFAULT_THRESHOLDS.items():
        try:
            out[key] = int(raw.get(key, default))
        except (TypeError, ValueError):
            logger.warning(
                "Invalid scoring_thresholds.%s=%r in config — falling back to %d",
                key, raw.get(key), default,
            )
            out[key] = default
    return out


def get_discovery_settings(config_path: str | Path | None = None) -> dict[str, int]:
    """Return discovery settings (``max_results``, ``serp_results_per_query``)."""
    cfg = get_config(config_path)
    raw = cfg.get("discovery") or {}
    out: dict[str, int] = {}
    for key, default in _DEFAULT_DISCOVERY.items():
        try:
            out[key] = int(raw.get(key, default))
        except (TypeError, ValueError):
            logger.warning(
                "Invalid discovery.%s=%r in config — falling back to %d",
                key, raw.get(key), default,
            )
            out[key] = default
    return out


# Defaults for the outbound Email Management System (config `email:` block).
_DEFAULT_EMAIL_SETTINGS: dict[str, Any] = {
    "use_ssl": False,
    "use_tls": True,
    "timeout_seconds": 30,
    "max_retries": 3,
    "retry_backoff_seconds": 5,
    "retry_backoff_multiplier": 2.0,
    "dry_run": False,
    "batch_size": 50,
    "default_campaign": "default",
    "reject_disposable": True,
    "reject_role_based": False,
    "log_file": "logs/email.log",
    # When True, the engagement sequence's email steps are sent through the
    # Email Management System (validation, dedupe, scoring, queue, tracking,
    # retry).  Set False to fall back to the legacy direct-SMTP send path.
    "route_through_manager": True,
}


def _coerce(value: Any, default: Any) -> Any:
    """Coerce *value* to the type of *default*, falling back on failure."""
    if value is None or value == "":
        return default
    try:
        if isinstance(default, bool):
            if isinstance(value, str):
                return value.strip().lower() in {"1", "true", "yes", "on"}
            return bool(value)
        if isinstance(default, int):
            return int(value)
        if isinstance(default, float):
            return float(value)
        return value
    except (TypeError, ValueError):
        return default


def get_smtp_settings(config_path: str | Path | None = None) -> dict[str, Any]:
    """
    Resolve SMTP connection settings from the ``smtp:`` block, with env-var
    fallbacks so behaviour matches the existing engagement agent.

    Keys: ``host``, ``port`` (int), ``user``, ``password``, ``from_name``.
    """
    cfg = get_config(config_path)
    raw = cfg.get("smtp") or {}

    host = raw.get("host") or os.getenv("SMTP_HOST", "")
    user = raw.get("user") or os.getenv("SMTP_USER", "")
    password = raw.get("password") or os.getenv("SMTP_PASSWORD", "")
    from_name = raw.get("from_name") or "rupyz Team"

    port_raw = raw.get("port") or os.getenv("SMTP_PORT", "") or 587
    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        logger.warning("Invalid smtp.port=%r — falling back to 587", port_raw)
        port = 587

    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "from_name": from_name,
    }


def get_email_settings(config_path: str | Path | None = None) -> dict[str, Any]:
    """
    Return the outbound Email Management System settings (``email:`` block)
    merged over safe defaults, with each value coerced to the expected type.
    """
    cfg = get_config(config_path)
    raw = cfg.get("email") or {}
    out: dict[str, Any] = {}
    for key, default in _DEFAULT_EMAIL_SETTINGS.items():
        out[key] = _coerce(raw.get(key), default)
    return out


# ---------------------------------------------------------------------------
# Inbound email (IMAP ingestion) settings
# ---------------------------------------------------------------------------

_DEFAULT_INBOUND_SETTINGS: dict[str, Any] = {
    # Master switch for a long-running poller service (poll_once() always works
    # regardless — this only gates run()-style daemons wired to config).
    "enabled": False,
    # Seconds between polls when running the poller loop.
    "poll_interval_seconds": 120,
    # Mark fetched messages \Seen on the server after successful ingestion.
    "mark_seen": True,
    # Safety cap per mailbox per poll.
    "max_messages_per_poll": 50,
    # Reconnect attempts per account per poll before giving up (graceful retry).
    "connect_retries": 2,
    # Initial backoff between reconnect attempts (doubles each retry).
    "retry_backoff_seconds": 5,
}


def get_inbound_settings(config_path: str | Path | None = None) -> dict[str, Any]:
    """
    Return inbound-email (IMAP) settings from the ``inbound:`` block merged
    over safe defaults, plus the raw ``accounts`` list.

    Each account is a mapping with keys such as ``name``, ``provider``
    (gmail | outlook | generic), ``host``, ``port``, ``use_ssl``, ``user``,
    ``password`` and ``mailboxes``.  ``${ENV_VAR}`` placeholders are resolved
    by :func:`get_config`; provider presets and type coercion are applied by
    ``email_system.imap_client.IMAPConfig.from_account``.
    """
    cfg = get_config(config_path)
    raw = cfg.get("inbound") or {}
    out: dict[str, Any] = {}
    for key, default in _DEFAULT_INBOUND_SETTINGS.items():
        out[key] = _coerce(raw.get(key), default)
    accounts = raw.get("accounts") or []
    out["accounts"] = [dict(a) for a in accounts if isinstance(a, dict)]
    return out
