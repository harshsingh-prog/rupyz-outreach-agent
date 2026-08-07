"""
services.connection_test
========================
"Test Connection" for each provider.

Both checks are deliberately the *cheapest* call that still proves the key
works end-to-end: a model listing for OpenAI, a one-result search for SerpAPI.
Failures are converted to :class:`~utils.errors.FriendlyError` so the settings
page never shows a traceback.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from config.settings import get_settings
from utils.errors import FriendlyError, classify

logger = logging.getLogger("rupyz_studio.connection")


@dataclass(frozen=True, slots=True)
class ConnectionResult:
    """Outcome of one provider check."""

    provider: str
    ok: bool
    message: str
    latency_ms: int = 0
    detail: dict[str, Any] | None = None
    error: FriendlyError | None = None

    @property
    def tone(self) -> str:
        """Badge tone for the settings page."""
        return "success" if self.ok else "danger"


def test_openai(api_key: str, model: str = "gpt-4o") -> ConnectionResult:
    """
    Verify an OpenAI key by listing models.

    Listing is used rather than a completion so the check costs no tokens and
    still fails loudly on a bad key, an exhausted quota or a blocked network.

    Parameters
    ----------
    api_key : str
        Key to verify.
    model : str
        Model the app intends to use; reported as available or not.
    """
    if not (api_key or "").strip():
        return ConnectionResult("openai", False, "No API key provided.")

    started = time.perf_counter()
    try:
        import openai

        client = openai.OpenAI(
            api_key=api_key.strip(), timeout=get_settings().request_timeout_seconds
        )
        listing = client.models.list()
        names = {getattr(item, "id", "") for item in getattr(listing, "data", [])[:400]}
        latency = int((time.perf_counter() - started) * 1000)
        has_model = model in names
        return ConnectionResult(
            provider="openai",
            ok=True,
            message=(
                f"Connected. {len(names)} models available."
                if has_model else
                f"Connected, but '{model}' is not in this account's model list."
            ),
            latency_ms=latency,
            detail={"model_count": len(names), "model_available": has_model, "model": model},
        )
    except ImportError:
        return ConnectionResult(
            "openai", False,
            "The openai package is not installed in this environment.",
            error=FriendlyError(
                title="OpenAI SDK missing",
                message="The 'openai' package is not installed, so the agents cannot run.",
                action="Install the backend requirements: pip install -r requirements.txt",
                code="openai_sdk_missing",
            ),
        )
    except Exception as exc:  # noqa: BLE001
        friendly = classify(exc)
        logger.warning("OpenAI connection test failed [%s]", friendly.code)
        return ConnectionResult("openai", False, friendly.message, error=friendly)


def test_serpapi(api_key: str) -> ConnectionResult:
    """
    Verify a SerpAPI key with a single one-result search.

    The response also carries the account's remaining searches when SerpAPI
    includes it, which is worth surfacing before a large run.
    """
    if not (api_key or "").strip():
        return ConnectionResult("serpapi", False, "No API key provided.")

    started = time.perf_counter()
    try:
        import requests

        response = requests.get(
            "https://serpapi.com/search",
            params={"engine": "google", "q": "rupyz connectivity check",
                    "api_key": api_key.strip(), "num": 1},
            timeout=get_settings().request_timeout_seconds,
        )
        latency = int((time.perf_counter() - started) * 1000)
        payload: dict[str, Any] = {}
        try:
            payload = response.json()
        except ValueError:
            payload = {}

        if response.status_code == 401 or "Invalid API key" in str(payload.get("error", "")):
            friendly = classify(ValueError("Invalid API key (401)"))
            return ConnectionResult("serpapi", False, friendly.message, latency, error=friendly)
        if payload.get("error"):
            friendly = classify(RuntimeError(f"serpapi: {payload['error']}"))
            return ConnectionResult("serpapi", False, str(payload["error"]), latency, error=friendly)
        response.raise_for_status()

        info = payload.get("search_metadata") or {}
        results = len(payload.get("organic_results") or [])
        return ConnectionResult(
            provider="serpapi",
            ok=True,
            message=f"Connected. Test search returned {results} result(s).",
            latency_ms=latency,
            detail={"status": info.get("status", "OK"), "results": results},
        )
    except ImportError:
        return ConnectionResult(
            "serpapi", False, "The requests package is not installed.",
            error=FriendlyError(
                title="HTTP client missing",
                message="The 'requests' package is not installed, so no web search can run.",
                action="Install the backend requirements: pip install -r requirements.txt",
                code="requests_missing",
            ),
        )
    except Exception as exc:  # noqa: BLE001
        friendly = classify(exc)
        logger.warning("SerpAPI connection test failed [%s]", friendly.code)
        return ConnectionResult("serpapi", False, friendly.message, error=friendly)


def test_all(openai_key: str, serp_key: str, model: str = "gpt-4o") -> dict[str, ConnectionResult]:
    """Run both provider checks and return them keyed by provider."""
    return {"openai": test_openai(openai_key, model), "serpapi": test_serpapi(serp_key)}
