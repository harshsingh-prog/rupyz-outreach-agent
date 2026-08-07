"""
utils.errors
============
One place that turns *any* exception into something a business user can act on.

The rule this module enforces: **a traceback never reaches the browser.**
Every failure is classified into a :class:`FriendlyError` carrying a short
title, a plain-language explanation, a concrete next step, and a severity —
while the original exception is preserved for the Logs page and log files.
"""

from __future__ import annotations

import logging
import re
import socket
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Final, Literal, TypeVar

logger = logging.getLogger("rupyz_studio.errors")

Severity = Literal["error", "warning", "info"]
T = TypeVar("T")


class StudioError(Exception):
    """Base class for errors raised by the Streamlit layer itself."""


class BackendUnavailableError(StudioError):
    """Raised when the ``rupyz_agent`` package cannot be imported."""


class CredentialsMissingError(StudioError):
    """Raised when a required API key is absent."""


class RunCancelledError(StudioError):
    """Raised inside a worker thread when the operator cancels a run."""


@dataclass(frozen=True, slots=True)
class FriendlyError:
    """
    A user-facing rendering of a failure.

    Attributes
    ----------
    title
        Short headline, e.g. ``"OpenAI key rejected"``.
    message
        One or two sentences explaining what happened, no jargon.
    action
        The single most useful next step for the operator.
    severity
        Controls which Streamlit callout is used.
    code
        Stable machine-readable identifier, handy for tests and analytics.
    detail
        Technical detail retained for the Logs page (never auto-displayed).
    """

    title: str
    message: str
    action: str
    severity: Severity = "error"
    code: str = "unexpected_error"
    detail: str = field(default="", repr=False)

    def as_dict(self) -> dict[str, str]:
        """Return a JSON-serialisable representation."""
        return {
            "title": self.title,
            "message": self.message,
            "action": self.action,
            "severity": self.severity,
            "code": self.code,
        }


# --------------------------------------------------------------------------- #
# Classification rules
# --------------------------------------------------------------------------- #

#: (regex over the lowercased text, FriendlyError factory args)
_PATTERNS: Final[tuple[tuple[str, dict[str, Any]], ...]] = (
    (
        r"serp_api_key environment variable not set",
        dict(
            code="missing_serp_key",
            title="SERP API key not configured",
            message="Company discovery needs a SerpAPI key and none is saved.",
            action="Add the key in API Settings and save it.",
        ),
    ),
    (
        r"openai_api_key environment variable not set",
        dict(
            code="missing_openai_key",
            title="OpenAI API key not configured",
            message="ICP extraction and message personalisation need an OpenAI key.",
            action="Add the key in API Settings and save it.",
        ),
    ),
    (
        r"invalid[_ ]api[_ ]key|incorrect api key|401|unauthorized|authentication",
        dict(
            code="invalid_api_key",
            title="API key was rejected",
            message="The provider refused the key that is currently saved. It may be "
                    "mistyped, revoked, or belong to a different organisation.",
            action="Open API Settings, re-paste the key, and press Test Connection.",
        ),
    ),
    (
        r"insufficient[_ ]quota|quota|billing|payment required|402|credit balance",
        dict(
            code="quota_exceeded",
            title="Account quota exhausted",
            message="The key is valid but the account has no remaining credit or has "
                    "hit its usage cap.",
            action="Top up the provider account, then re-run. Results collected so far "
                   "are already saved in Search History.",
        ),
    ),
    (
        r"rate[_ ]limit|429|too many requests",
        dict(
            code="rate_limited",
            severity="warning",
            title="Rate limit reached",
            message="The provider is asking us to slow down. This is temporary.",
            action="Wait a minute, lower Max Results or turn off parallel enrichment, "
                   "then run again.",
        ),
    ),
    (
        r"getaddrinfo|name or service not known|temporary failure in name resolution|"
        r"nodename nor servname|dns",
        dict(
            code="no_internet",
            title="No internet connection",
            message="The machine running this app could not reach the internet.",
            action="Check the network or VPN, then retry. Nothing was lost.",
        ),
    ),
    (
        r"connection (refused|reset|aborted|error)|max retries exceeded|"
        r"failed to establish a new connection|ssl|certificate",
        dict(
            code="network_error",
            title="Could not reach the service",
            message="The connection dropped before the provider replied. This is usually "
                    "a proxy, firewall or transient network issue.",
            action="Retry in a moment. If it persists, check corporate proxy settings.",
        ),
    ),
    (
        r"timed out|timeout",
        dict(
            code="timeout",
            severity="warning",
            title="The request timed out",
            message="The provider took too long to respond.",
            action="Retry with a smaller Max Results value.",
        ),
    ),
    (
        r"serpapi|serp_api|serp api",
        dict(
            code="serp_failure",
            title="Search provider failed",
            message="SerpAPI did not return usable results for this run.",
            action="Verify the SERP key in API Settings and confirm searches remain on "
                   "your plan for this month.",
        ),
    ),
    (
        r"openai|chat\.completions|model_not_found|gpt-",
        dict(
            code="openai_failure",
            title="OpenAI request failed",
            message="The language model call did not complete, so AI-generated fields "
                    "may be missing.",
            action="Check the OpenAI key and selected model in API Settings, then retry.",
        ),
    ),
    (
        r"no such file|filenotfound|not found on disk",
        dict(
            code="file_missing",
            title="A required file is missing",
            message="The file this step needed is no longer where it was expected.",
            action="Re-upload the file, or start a fresh run.",
        ),
    ),
    (
        r"malformed json|json decode|expecting value|invalid json",
        dict(
            code="bad_model_output",
            severity="warning",
            title="Unreadable response from the model",
            message="The AI returned something we could not parse. This happens "
                    "occasionally and is almost always fixed by retrying.",
            action="Run the step again.",
        ),
    ),
    (
        r"database is locked|sqlite",
        dict(
            code="database_busy",
            severity="warning",
            title="Database is busy",
            message="Another process is writing to the lead database right now.",
            action="Wait a few seconds and try again.",
        ),
    ),
    (
        r"permission denied|read-only file system|errno 13",
        dict(
            code="permission_denied",
            title="Permission denied",
            message="The app is not allowed to write where it needs to.",
            action="Grant write access to the app's data folder, or move the project "
                   "somewhere writable.",
        ),
    ),
)

_FALLBACK: Final[dict[str, Any]] = dict(
    code="unexpected_error",
    title="Something went wrong",
    message="The step stopped before it finished. Your saved data is intact.",
    action="Try again. If it keeps happening, open the Logs page and share the latest "
           "entries with your engineering team.",
)

_TYPE_OVERRIDES: Final[dict[type, dict[str, Any]]] = {
    socket.gaierror: dict(
        code="no_internet",
        title="No internet connection",
        message="The machine running this app could not resolve the provider's address.",
        action="Check the network or VPN, then retry.",
    ),
    BackendUnavailableError: dict(
        code="backend_unavailable",
        title="Agent backend not found",
        message="The rupyz_agent project could not be located or imported, so no agent "
                "can run.",
        action="Set RUPYZ_BACKEND_PATH to the rupyz_agent folder, or place this app "
               "beside it, then restart.",
    ),
    CredentialsMissingError: dict(
        code="credentials_missing",
        title="Credentials not configured",
        message="This action needs an API key that has not been saved yet.",
        action="Add your keys on the API Settings page.",
    ),
    RunCancelledError: dict(
        code="cancelled",
        severity="info",
        title="Run cancelled",
        message="The run stopped because you asked it to.",
        action="Partial results up to the cancellation point were kept.",
    ),
    PermissionError: dict(
        code="permission_denied",
        title="Permission denied",
        message="The app is not allowed to write where it needs to.",
        action="Grant write access to the app's data folder.",
    ),
    FileNotFoundError: dict(
        code="file_missing",
        title="A required file is missing",
        message="The file this step needed is no longer where it was expected.",
        action="Re-upload the file, or start a fresh run.",
    ),
}


def classify(exc: BaseException) -> FriendlyError:
    """
    Convert an exception into a :class:`FriendlyError`.

    Matching is done first on exception type, then on a regex sweep of the
    exception text (including the class name, which is how provider SDKs
    usually signal ``RateLimitError`` / ``AuthenticationError``).

    Parameters
    ----------
    exc : BaseException
        The caught exception.

    Returns
    -------
    FriendlyError
        Never raises; always returns something displayable.
    """
    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))

    for exc_type, payload in _TYPE_OVERRIDES.items():
        if isinstance(exc, exc_type):
            return FriendlyError(detail=detail, **payload)

    # StudioError subclasses are raised by this app and already carry a message
    # written for the operator, so it is used verbatim.
    if isinstance(exc, StudioError):
        return FriendlyError(
            title="Setup problem",
            message=str(exc) or "The app could not complete this step.",
            action="Adjust the setting mentioned above, then try again.",
            code="studio_error",
            detail=detail,
        )

    haystack = f"{type(exc).__name__} {exc}".lower()
    for pattern, payload in _PATTERNS:
        if re.search(pattern, haystack):
            return FriendlyError(detail=detail, **payload)

    return FriendlyError(detail=detail, **_FALLBACK)


def safe_call(
    func: Callable[..., T],
    *args: Any,
    default: T | None = None,
    context: str = "",
    **kwargs: Any,
) -> tuple[T | None, FriendlyError | None]:
    """
    Invoke *func* and translate any failure instead of propagating it.

    Parameters
    ----------
    func : Callable
        Callable to invoke.
    *args, **kwargs
        Forwarded to *func*.
    default : T | None
        Value returned when *func* raises.
    context : str
        Short label used in the log line, e.g. ``"discovery"``.

    Returns
    -------
    tuple[T | None, FriendlyError | None]
        ``(result, None)`` on success, ``(default, FriendlyError)`` on failure.
    """
    try:
        return func(*args, **kwargs), None
    except Exception as exc:  # noqa: BLE001 - deliberate boundary
        friendly = classify(exc)
        logger.error(
            "%s failed [%s]: %s", context or getattr(func, "__name__", "call"),
            friendly.code, exc, exc_info=True,
        )
        return default, friendly


def summarise(exc: BaseException, limit: int = 220) -> str:
    """Return a single-line, truncated description of *exc* for compact logs."""
    text = f"{type(exc).__name__}: {exc}".replace("\n", " ").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"
