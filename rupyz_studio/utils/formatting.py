"""
utils.formatting
================
Presentation helpers: numbers, durations, score bands, and the small HTML
fragments the components layer stamps out.

Pure functions only — nothing here touches Streamlit, so it is trivially
testable.
"""

from __future__ import annotations

import html
import json
import math
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from config.constants import SCORE_BANDS

_UNITS: tuple[tuple[int, str], ...] = ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K"))


def compact_number(value: float | int | None, precision: int = 1) -> str:
    """
    Render a number in compact form: ``1_240`` → ``"1.2K"``.

    Values below 1000 are shown as-is; ``None`` becomes ``"—"``.
    """
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if math.isnan(number) or math.isinf(number):
        return "—"
    sign = "-" if number < 0 else ""
    number = abs(number)
    for threshold, suffix in _UNITS:
        if number >= threshold:
            scaled = number / threshold
            text = f"{scaled:.{precision}f}".rstrip("0").rstrip(".")
            return f"{sign}{text}{suffix}"
    if number == int(number):
        return f"{sign}{int(number):,}"
    return f"{sign}{number:,.{precision}f}"


def percent(value: float | None, precision: int = 0, of: float | None = None) -> str:
    """
    Format a percentage.

    Pass *of* to compute ``value / of`` first; guards against division by zero.
    """
    if value is None:
        return "—"
    try:
        ratio = float(value) / float(of) * 100.0 if of else float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return "—"
    if math.isnan(ratio) or math.isinf(ratio):
        return "—"
    return f"{ratio:.{precision}f}%"


def duration(seconds: float | int | None) -> str:
    """Render a duration compactly: ``95`` → ``"1m 35s"``."""
    if seconds is None:
        return "—"
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return "—"
    if total < 60:
        return f"{total}s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def relative_time(moment: datetime | str | None) -> str:
    """Render a timestamp as ``"4 min ago"`` / ``"yesterday"`` / a date."""
    parsed = parse_timestamp(moment)
    if parsed is None:
        return "—"
    now = datetime.now(parsed.tzinfo) if parsed.tzinfo else datetime.now()
    delta = (now - parsed).total_seconds()
    if delta < 0:
        return "just now"
    if delta < 60:
        return "just now"
    if delta < 3_600:
        return f"{int(delta // 60)} min ago"
    if delta < 86_400:
        hours = int(delta // 3_600)
        return f"{hours} hr ago" if hours > 1 else "1 hr ago"
    if delta < 172_800:
        return "yesterday"
    if delta < 604_800:
        return f"{int(delta // 86_400)} days ago"
    return parsed.strftime("%d %b %Y")


def parse_timestamp(value: datetime | str | None) -> datetime | None:
    """Best-effort parse of a datetime or ISO-ish string; ``None`` on failure."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace("Z", "+00:00")
    for candidate in (text, text[:19], text[:10]):
        try:
            return datetime.fromisoformat(candidate)
        except ValueError:
            continue
    return None


def utc_now_iso() -> str:
    """Current UTC timestamp as an ISO-8601 string (second precision)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def score_band(score: int | float | None) -> tuple[str, str]:
    """
    Map a 0-100 score to ``(label, tone)``.

    Tone is one of ``success | info | warning | neutral`` and lines up with the
    badge classes defined in :mod:`config.theme`.
    """
    try:
        numeric = int(score or 0)
    except (TypeError, ValueError):
        numeric = 0
    for threshold, label, tone in SCORE_BANDS:
        if numeric >= threshold:
            return label, tone
    return "Cold", "neutral"


def badge(label: str, tone: str = "neutral", *, dot: bool = False) -> str:
    """Return the HTML for a pill badge."""
    marker = '<span class="rz-dot"></span>' if dot else ""
    return (
        f'<span class="rz-badge {html.escape(tone)}">{marker}'
        f"{html.escape(str(label))}</span>"
    )


def truncate(text: Any, limit: int = 60, suffix: str = "…") -> str:
    """Shorten *text* to *limit* characters, appending *suffix* when cut."""
    value = "" if text is None else str(text)
    return value if len(value) <= limit else value[: max(0, limit - len(suffix))] + suffix


def join_list(values: Any, separator: str = ", ", limit: int | None = None) -> str:
    """
    Flatten a list-ish value into a readable string.

    Handles the JSON-encoded lists the backend stores in SQLite columns.
    """
    if values is None or values == "":
        return ""
    if isinstance(values, str):
        stripped = values.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            try:
                values = json.loads(stripped)
            except json.JSONDecodeError:
                return stripped
        else:
            return stripped
    if isinstance(values, dict):
        values = list(values.values())
    if not isinstance(values, (list, tuple, set)):
        return str(values)
    items = [str(v).strip() for v in values if str(v).strip()]
    if limit is not None and len(items) > limit:
        return separator.join(items[:limit]) + f" +{len(items) - limit}"
    return separator.join(items)


def first_or_blank(values: Any) -> str:
    """Return the first element of a list-ish value, or ``""``."""
    if isinstance(values, str):
        try:
            values = json.loads(values) if values.strip().startswith("[") else [values]
        except json.JSONDecodeError:
            return values
    if isinstance(values, (list, tuple)) and values:
        return str(values[0])
    return ""


def humanise_key(key: str) -> str:
    """Turn ``pain_signals_detected`` into ``Pain signals detected``."""
    text = str(key).replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else ""


def delta_markup(current: float, previous: float, *, unit: str = "") -> str:
    """
    Render a period-over-period delta with direction styling.

    Returns an empty string when there is no meaningful comparison.
    """
    if previous in (0, None) and current in (0, None):
        return ""
    try:
        diff = float(current) - float(previous or 0)
    except (TypeError, ValueError):
        return ""
    if abs(diff) < 1e-9:
        return '<span class="rz-delta-flat">no change</span>'
    css = "rz-delta-up" if diff > 0 else "rz-delta-down"
    arrow = "▲" if diff > 0 else "▼"
    return f'<span class="{css}">{arrow} {compact_number(abs(diff))}{unit}</span>'


def safe_filename(text: str, fallback: str = "export", max_length: int = 60) -> str:
    """Sanitise *text* into a filesystem-safe base filename."""
    cleaned = "".join(c if c.isalnum() or c in "-_ " else "_" for c in str(text)).strip()
    cleaned = "_".join(cleaned.split())
    return (cleaned[:max_length] or fallback).strip("_") or fallback


def as_display_row(row: dict[str, Any], columns: Sequence[str]) -> dict[str, Any]:
    """Project *row* onto *columns*, flattening list values for display."""
    output: dict[str, Any] = {}
    for column in columns:
        value = row.get(column)
        output[column] = join_list(value) if isinstance(value, (list, tuple, set)) else value
    return output


def dedupe_preserve_order(values: Iterable[str]) -> list[str]:
    """Return *values* without duplicates, original order retained."""
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result
