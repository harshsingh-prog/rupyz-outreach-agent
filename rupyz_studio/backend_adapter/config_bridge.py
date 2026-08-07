"""
backend_adapter.config_bridge
=============================
Bridges UI-held credentials into the environment the backend already reads.

The agents resolve secrets through ``os.getenv`` and ``config_loader``, which
expands ``${ENV_VAR}`` placeholders in ``config.yaml``.  So the correct way to
supply keys from a UI — without editing a single backend line — is to set the
process environment *before* calling an agent, then invalidate the config
cache so the placeholders resolve again.

That is precisely what :func:`apply_credentials` does.
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Any, Iterator, Mapping

from backend_adapter import loader
from utils.errors import BackendUnavailableError

logger = logging.getLogger("rupyz_studio.adapter.config")

#: UI credential name → environment variable the backend reads.
ENV_KEYS: dict[str, str] = {
    "openai_api_key": "OPENAI_API_KEY",
    "openai_model": "OPENAI_MODEL",
    "serp_api_key": "SERP_API_KEY",
    "smtp_host": "SMTP_HOST",
    "smtp_port": "SMTP_PORT",
    "smtp_user": "SMTP_USER",
    "smtp_password": "SMTP_PASSWORD",
    "imap_user": "IMAP_USER",
    "imap_password": "IMAP_PASSWORD",
    "slack_webhook_url": "SLACK_WEBHOOK_URL",
    "crm_provider": "CRM_PROVIDER",
    "hubspot_api_key": "HUBSPOT_API_KEY",
}


def apply_credentials(credentials: Mapping[str, str]) -> list[str]:
    """
    Export non-empty credentials to ``os.environ`` and refresh the backend cache.

    Parameters
    ----------
    credentials : Mapping[str, str]
        Keys from :data:`ENV_KEYS`; unknown keys are ignored.

    Returns
    -------
    list[str]
        Names of the environment variables that were set.
    """
    applied: list[str] = []
    for name, env_var in ENV_KEYS.items():
        value = str(credentials.get(name) or "").strip()
        if value:
            os.environ[env_var] = value
            applied.append(env_var)
    if applied:
        invalidate_config_cache()
        logger.debug("Applied credentials to environment: %s", ", ".join(applied))
    return applied


@contextmanager
def credentials_scope(credentials: Mapping[str, str]) -> Iterator[None]:
    """
    Temporarily apply credentials, restoring the previous environment after.

    Useful for one-off connection tests that should not leak a key into the
    long-lived process environment.
    """
    previous = {env: os.environ.get(env) for env in ENV_KEYS.values()}
    try:
        apply_credentials(credentials)
        yield
    finally:
        for env, old in previous.items():
            if old is None:
                os.environ.pop(env, None)
            else:
                os.environ[env] = old
        invalidate_config_cache()


def invalidate_config_cache() -> None:
    """Ask ``config_loader`` to re-read ``config.yaml`` on the next access."""
    try:
        loader.attr("config_loader", "clear_cache")()
    except BackendUnavailableError:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not clear backend config cache: %s", exc)


# --------------------------------------------------------------------------- #
# Read-through accessors (thin wrappers over config_loader)
# --------------------------------------------------------------------------- #


def get_config() -> dict[str, Any]:
    """Return the backend's resolved ``config.yaml`` dict (``{}`` if absent)."""
    try:
        return dict(loader.attr("config_loader", "get_config")() or {})
    except BackendUnavailableError:
        return {}


def get_discovery_settings() -> dict[str, int]:
    """Return the backend's discovery settings, with the backend's own defaults."""
    try:
        return dict(loader.attr("config_loader", "get_discovery_settings")())
    except BackendUnavailableError:
        return {"max_results": 200, "serp_results_per_query": 10}


def get_scoring_thresholds() -> dict[str, int]:
    """Return the backend's scoring thresholds."""
    try:
        return dict(loader.attr("config_loader", "get_scoring_thresholds")())
    except BackendUnavailableError:
        return {"min_total_score": 30, "min_pain_score": 8, "handoff_pain_score": 18}


def get_smtp_settings() -> dict[str, Any]:
    """Return the backend's resolved SMTP settings."""
    try:
        return dict(loader.attr("config_loader", "get_smtp_settings")())
    except BackendUnavailableError:
        return {}


def get_db_path() -> str:
    """Return the backend lead-database path as a string (``""`` if unknown)."""
    try:
        return str(loader.attr("config_loader", "get_db_path")())
    except BackendUnavailableError:
        return ""


def missing_credentials(require_openai: bool = True, require_serp: bool = True) -> list[str]:
    """
    Report which required keys are absent from the environment.

    Returns
    -------
    list[str]
        Friendly names, e.g. ``["OpenAI API key"]``. Empty when all present.
    """
    missing: list[str] = []
    if require_openai and not os.getenv("OPENAI_API_KEY", "").strip():
        missing.append("OpenAI API key")
    if require_serp and not os.getenv("SERP_API_KEY", "").strip():
        missing.append("SERP API key")
    return missing


def effective_model() -> str:
    """Return the model the backend will actually use for OpenAI calls."""
    from_env = os.getenv("OPENAI_MODEL", "").strip()
    if from_env:
        return from_env
    config_model = ((get_config().get("openai") or {}).get("model") or "").strip()
    return config_model or "gpt-4o"
