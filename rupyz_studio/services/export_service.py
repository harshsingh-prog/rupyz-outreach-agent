"""
services.export_service
=======================
Turns run results into downloadable files and registers them as artifacts.

Three formats, one code path:

* **xlsx** — the formatted workbook from :mod:`utils.excel` (cover sheet,
  autofilter, colour scales, hyperlinks).
* **csv** — flat, list columns joined, Excel-safe UTF-8 BOM.
* **json** — full fidelity, including the backend's nested ``score_breakdown``.

Files are written under ``data/runs/<run_id>/`` and recorded in the history
database so the Downloads page can list them long after the session ends.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from config.constants import RESULT_COLUMN_ORDER
from config.settings import get_settings
from database.repository import get_repository
from utils.excel import WorkbookMeta, build_workbook, workbook_bytes
from utils.formatting import join_list

logger = logging.getLogger("rupyz_studio.export")

#: Columns dropped from flat exports because they are large or internal.
_FLAT_EXCLUDE = frozenset({"score_breakdown", "website_text_preview", "_domain"})


@dataclass(frozen=True, slots=True)
class ExportResult:
    """A written export file."""

    kind: str
    path: Path
    filename: str
    size_bytes: int
    row_count: int

    @property
    def size_label(self) -> str:
        """Human-readable size, e.g. ``"242 KB"``."""
        size = float(self.size_bytes)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB":
                return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} GB"


def _flatten(rows: Sequence[Mapping[str, Any]], columns: Sequence[str] | None) -> tuple[list[str], list[dict[str, Any]]]:
    """Project rows onto export columns with list values joined."""
    if columns:
        headers = list(columns)
    else:
        present: set[str] = set()
        for row in rows:
            present.update(k for k in row if k not in _FLAT_EXCLUDE and not str(k).startswith("_"))
        ordered = [c for c in RESULT_COLUMN_ORDER if c in present]
        headers = ordered + sorted(present - set(ordered))

    flat: list[dict[str, Any]] = []
    for row in rows:
        record: dict[str, Any] = {}
        for column in headers:
            value = row.get(column)
            if isinstance(value, (list, tuple, set)):
                record[column] = join_list(list(value))
            elif isinstance(value, dict):
                record[column] = json.dumps(value, ensure_ascii=False)
            elif isinstance(value, bool):
                record[column] = "Yes" if value else "No"
            else:
                record[column] = "" if value is None else value
        flat.append(record)
    return headers, flat


def export_excel(
    rows: Sequence[Mapping[str, Any]],
    destination: Path,
    *,
    meta: WorkbookMeta | None = None,
    columns: Sequence[str] | None = None,
) -> ExportResult:
    """Write a formatted ``.xlsx`` workbook and return its descriptor."""
    path = build_workbook(rows, destination, meta=meta, columns=columns)
    return ExportResult("xlsx", path, path.name, path.stat().st_size, len(rows))


def export_csv(
    rows: Sequence[Mapping[str, Any]],
    destination: Path,
    *,
    columns: Sequence[str] | None = None,
) -> ExportResult:
    """Write a UTF-8-BOM CSV (opens cleanly in Excel) and return its descriptor."""
    headers, flat = _flatten(rows, columns)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(flat)
    return ExportResult("csv", destination, destination.name, destination.stat().st_size, len(rows))


def export_json(
    rows: Sequence[Mapping[str, Any]],
    destination: Path,
    *,
    meta: Mapping[str, Any] | None = None,
) -> ExportResult:
    """Write the full-fidelity JSON payload and return its descriptor."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "record_count": len(rows),
        **(dict(meta) if meta else {}),
        "records": list(rows),
    }
    destination.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return ExportResult("json", destination, destination.name, destination.stat().st_size, len(rows))


def export_run(
    run_id: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    formats: Sequence[str] = ("xlsx", "csv", "json"),
    columns: Sequence[str] | None = None,
    meta: WorkbookMeta | None = None,
    extra_meta: Mapping[str, Any] | None = None,
    filename_stem: str = "",
    register: bool = True,
) -> list[ExportResult]:
    """
    Export a run in one or more formats and register the artifacts.

    Parameters
    ----------
    run_id : str
        Owning run; also selects the output directory.
    rows : Sequence[Mapping[str, Any]]
        Records to export.
    formats : Sequence[str]
        Any of ``"xlsx"``, ``"csv"``, ``"json"``.
    columns : Sequence[str] | None
        Restrict and order the exported columns.
    meta : WorkbookMeta | None
        Cover-sheet provenance for the workbook.
    extra_meta : Mapping[str, Any] | None
        Extra keys embedded in the JSON export.
    filename_stem : str
        Base filename; defaults to ``rupyz_leads_<run_id>``.
    register : bool
        Record each file in the history database.

    Returns
    -------
    list[ExportResult]
        One entry per successfully written format.
    """
    settings = get_settings()
    run_dir = settings.run_dir(run_id)
    stem = filename_stem or f"rupyz_leads_{run_id}"
    repository = get_repository() if register else None
    written: list[ExportResult] = []

    for fmt in formats:
        try:
            if fmt == "xlsx":
                result = export_excel(rows, run_dir / f"{stem}.xlsx", meta=meta, columns=columns)
            elif fmt == "csv":
                result = export_csv(rows, run_dir / f"{stem}.csv", columns=columns)
            elif fmt == "json":
                result = export_json(rows, run_dir / f"{stem}.json", meta=extra_meta)
            else:
                logger.warning("Unknown export format requested: %s", fmt)
                continue
        except Exception as exc:  # noqa: BLE001 - one bad format must not kill the rest
            logger.error("Export to %s failed for run %s: %s", fmt, run_id, exc)
            continue

        written.append(result)
        if repository is not None:
            try:
                repository.add_artifact(
                    run_id, kind=result.kind, path=result.path, row_count=result.row_count
                )
            except Exception as exc:  # noqa: BLE001
                logger.error("Could not register artifact %s: %s", result.filename, exc)

    return written


# --------------------------------------------------------------------------- #
# In-memory variants for st.download_button
# --------------------------------------------------------------------------- #


def excel_bytes(
    rows: Sequence[Mapping[str, Any]],
    *,
    meta: WorkbookMeta | None = None,
    columns: Sequence[str] | None = None,
) -> bytes:
    """Return workbook bytes without touching disk."""
    return workbook_bytes(rows, meta=meta, columns=columns)


def csv_bytes(rows: Sequence[Mapping[str, Any]], *, columns: Sequence[str] | None = None) -> bytes:
    """Return CSV bytes without touching disk."""
    headers, flat = _flatten(rows, columns)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=headers, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(flat)
    return buffer.getvalue().encode("utf-8-sig")


def json_bytes(rows: Sequence[Mapping[str, Any]], *, meta: Mapping[str, Any] | None = None) -> bytes:
    """Return JSON bytes without touching disk."""
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "record_count": len(rows),
        **(dict(meta) if meta else {}),
        "records": list(rows),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False, default=str).encode("utf-8")


MIME_TYPES: dict[str, str] = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "json": "application/json",
    "log": "text/plain",
}
