"""
utils.validators
================
Input validation for credentials and the search form.

Every validator returns a :class:`ValidationResult` rather than raising, so a
page can render several problems at once instead of failing on the first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Iterable

# --------------------------------------------------------------------------- #
# Result type
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class ValidationResult:
    """Outcome of validating one value or one form."""

    ok: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def fail(self, message: str) -> "ValidationResult":
        """Record a blocking problem."""
        self.ok = False
        self.errors.append(message)
        return self

    def warn(self, message: str) -> "ValidationResult":
        """Record a non-blocking advisory."""
        self.warnings.append(message)
        return self

    def merge(self, other: "ValidationResult") -> "ValidationResult":
        """Fold *other* into this result."""
        self.ok = self.ok and other.ok
        self.errors.extend(other.errors)
        self.warnings.extend(other.warnings)
        return self

    def __bool__(self) -> bool:
        return self.ok


# --------------------------------------------------------------------------- #
# Credentials
# --------------------------------------------------------------------------- #

_OPENAI_PREFIXES: Final[tuple[str, ...]] = ("sk-", "sess-")
_SERP_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9]{32,120}$")
_PLACEHOLDERS: Final[frozenset[str]] = frozenset(
    {"sk-...", "your-key", "changeme", "xxx", "...", "none", "todo", "<your key>"}
)


def validate_openai_key(key: str | None) -> ValidationResult:
    """
    Check the *shape* of an OpenAI key (no network call).

    A real check happens in :mod:`services.connection_test`; this catches the
    common paste mistakes before spending a request.
    """
    result = ValidationResult()
    value = (key or "").strip()
    if not value:
        return result.fail("OpenAI API key is empty.")
    if value.lower() in _PLACEHOLDERS:
        return result.fail("That looks like a placeholder, not a real key.")
    if any(ch.isspace() for ch in value):
        result.fail("The key contains a space or line break — re-copy it.")
    if not value.startswith(_OPENAI_PREFIXES):
        result.warn("OpenAI keys normally start with 'sk-'. Double-check the paste.")
    if len(value) < 20:
        result.fail("The key is too short to be valid.")
    return result


def validate_serp_key(key: str | None) -> ValidationResult:
    """Check the shape of a SerpAPI key (64-char lowercase hex, historically)."""
    result = ValidationResult()
    value = (key or "").strip()
    if not value:
        return result.fail("SERP API key is empty.")
    if value.lower() in _PLACEHOLDERS:
        return result.fail("That looks like a placeholder, not a real key.")
    if any(ch.isspace() for ch in value):
        result.fail("The key contains a space or line break — re-copy it.")
    if not _SERP_PATTERN.match(value):
        result.warn("SerpAPI keys are usually a single 64-character alphanumeric string.")
    return result


def mask_secret(value: str | None, visible: int = 4) -> str:
    """Return ``sk-a********wxyz`` style masking for display."""
    text = (value or "").strip()
    if not text:
        return "not set"
    if len(text) <= visible * 2:
        return "•" * len(text)
    return f"{text[:visible]}{'•' * 8}{text[-visible:]}"


# --------------------------------------------------------------------------- #
# Search form
# --------------------------------------------------------------------------- #

_PINCODE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^\d{6}$")

MIN_RESULTS: Final[int] = 1
MAX_RESULTS: Final[int] = 500
MAX_CONCURRENCY: Final[int] = 20


def validate_pincode(value: str | None) -> ValidationResult:
    """Validate an optional 6-digit Indian PIN code."""
    result = ValidationResult()
    text = (value or "").strip()
    if not text:
        return result
    if not _PINCODE_PATTERN.match(text):
        result.fail("PIN code must be exactly 6 digits.")
    return result


def validate_manual_search(
    *,
    industry: str,
    category: str,
    subcategory: str = "",
    state: str = "",
    city: str = "",
    pincode: str = "",
    radius_km: int = 0,
    max_results: int = 50,
    concurrency: int = 5,
) -> ValidationResult:
    """
    Validate the manual (form-driven) search inputs.

    Notes
    -----
    ``pincode`` and ``radius_km`` are accepted for completeness but the
    discovery agent searches the public web through SerpAPI, which has no
    radius parameter — they are folded into the query text as locality hints
    and a warning is surfaced so expectations stay honest.
    """
    result = ValidationResult()

    if not industry.strip():
        result.fail("Pick an industry — it seeds the discovery queries.")
    if not category.strip():
        result.fail("Pick at least one category.")
    if not (state.strip() or city.strip()):
        result.warn("No location given, so discovery will search all of India.")

    result.merge(validate_pincode(pincode))

    if radius_km and not city.strip():
        result.warn("Radius only has an effect when a city is supplied.")
    if radius_km:
        result.warn(
            "Radius is advisory: web discovery has no geo-radius filter, so it is "
            "used as a locality hint only."
        )

    if not MIN_RESULTS <= int(max_results) <= MAX_RESULTS:
        result.fail(f"Max results must be between {MIN_RESULTS} and {MAX_RESULTS}.")
    if int(max_results) > 200:
        result.warn("Large runs consume many SERP credits and take several minutes.")
    if not 1 <= int(concurrency) <= MAX_CONCURRENCY:
        result.fail(f"Concurrency must be between 1 and {MAX_CONCURRENCY}.")
    if int(concurrency) > 10:
        result.warn("High concurrency increases the chance of provider rate limits.")

    return result


#: Columns the ICP agent understands. Files missing all of them are rejected.
CLIENT_CSV_COLUMNS: Final[tuple[str, ...]] = (
    "brand_name", "category", "hq_city", "regions", "distributor_count",
    "retailer_count", "field_team_size", "erp_used", "buyer_title",
    "deal_reason", "roi_metrics",
)


def validate_clients_csv(path: str | Path, headers: Iterable[str] | None = None) -> ValidationResult:
    """
    Validate an uploaded existing-clients CSV against the ICP agent's schema.

    Parameters
    ----------
    path : str | Path
        Location of the saved upload.
    headers : Iterable[str] | None
        Pre-read header row; read from disk when omitted.
    """
    import csv

    result = ValidationResult()
    target = Path(path)
    if not target.exists():
        return result.fail("The uploaded file could not be found on disk.")
    if target.stat().st_size == 0:
        return result.fail("The uploaded file is empty.")

    try:
        if headers is None:
            with target.open(newline="", encoding="utf-8-sig") as handle:
                headers = next(csv.reader(handle), [])
    except (OSError, UnicodeDecodeError, StopIteration) as exc:
        return result.fail(f"The CSV could not be read: {exc}")

    normalised = {str(h).strip().lower() for h in (headers or [])}
    recognised = normalised & set(CLIENT_CSV_COLUMNS)
    if not recognised:
        return result.fail(
            "None of the expected columns were found. Include at least "
            "brand_name and category."
        )
    if "brand_name" not in normalised:
        result.warn("No 'brand_name' column — the ICP will be less precise.")
    if "category" not in normalised:
        result.warn("No 'category' column — discovery queries will be broad.")
    missing = [c for c in CLIENT_CSV_COLUMNS if c not in normalised]
    if len(missing) > 6:
        result.warn(f"{len(missing)} optional columns are absent; ICP quality may suffer.")
    return result


def coerce_int(value: Any, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    """Coerce *value* to int, clamped to ``[minimum, maximum]``."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number
