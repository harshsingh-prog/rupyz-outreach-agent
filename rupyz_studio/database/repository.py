"""
database.repository
===================
Persistence for everything the *UI* owns: run history, export artifacts and
API-usage counters.

Design notes
------------
* Backed by its own SQLite file (see :mod:`config.settings`), so the backend's
  ``rupyz_leads.db`` is never written to by this app.
* Connections are per-call and short-lived, which is the safe pattern under
  Streamlit's threaded rerun model.
* Every method returns plain dicts — no ORM objects leak into the UI.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from config.settings import get_settings
from utils.errors import StudioError
from utils.formatting import utc_now_iso

logger = logging.getLogger("rupyz_studio.db")

_SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
_INIT_LOCK = threading.Lock()
_INITIALISED: set[str] = set()


class HistoryRepository:
    """
    Data-access object for the Studio history database.

    Parameters
    ----------
    db_path : Path | None
        Override the configured location (used by tests).
    """

    def __init__(self, db_path: Path | None = None):
        self._path = Path(db_path or get_settings().history_db_path)
        self._ensure_schema()

    # ------------------------------------------------------------------ #
    # Connection management
    # ------------------------------------------------------------------ #

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a configured connection, committing on clean exit."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            # WAL is faster but unsupported on some network/synced filesystems
            # (OneDrive, SMB shares). Fall back silently to the default journal.
            try:
                conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.OperationalError:
                logger.debug("WAL unavailable at %s; using default journal", self._path)
            yield conn
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _ensure_schema(self) -> None:
        """Create tables once per process, per database file."""
        key = str(self._path)
        with _INIT_LOCK:
            if key in _INITIALISED:
                return
            script = _SCHEMA_PATH.read_text(encoding="utf-8")
            try:
                with self._connect() as conn:
                    conn.executescript(script)
            except sqlite3.OperationalError as exc:
                # Most often a filesystem that cannot host SQLite: a network
                # share, a synced folder, or a read-only volume.
                raise StudioError(
                    f"The history database could not be created at {self._path}. "
                    "Set RUPYZ_STUDIO_DATA_DIR to a local, writable folder."
                ) from exc
            _INITIALISED.add(key)
            logger.debug("History schema ready at %s", self._path)

    # ------------------------------------------------------------------ #
    # Runs
    # ------------------------------------------------------------------ #

    def create_run(
        self,
        run_id: str,
        *,
        label: str,
        mode: str,
        params: Mapping[str, Any],
        status: str = "running",
    ) -> None:
        """Insert a run row at the moment execution starts."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO search_runs
                    (run_id, label, mode, status, params_json, started_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, label, mode, status,
                 json.dumps(dict(params), default=str), utc_now_iso(), utc_now_iso()),
            )

    def complete_run(
        self,
        run_id: str,
        *,
        status: str,
        stats: Mapping[str, Any] | None = None,
        icp: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
        results_path: str = "",
        log_path: str = "",
        leads_inserted: int = 0,
    ) -> None:
        """Update a run row when execution finishes, succeeds or fails."""
        payload = dict(stats or {})
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE search_runs SET
                    status = ?, icp_json = ?, error_json = ?,
                    total_found = ?, enriched_count = ?, qualified_count = ?,
                    average_score = ?, leads_inserted = ?, duration_secs = ?,
                    results_path = ?, log_path = ?, finished_at = ?
                WHERE run_id = ?
                """,
                (
                    status,
                    json.dumps(dict(icp or {}), default=str)[:400_000],
                    json.dumps(dict(error or {}), default=str) if error else "",
                    int(payload.get("total_leads") or 0),
                    int(payload.get("enriched_leads") or 0),
                    int(payload.get("qualified_leads") or 0),
                    float(payload.get("average_score") or 0.0),
                    int(leads_inserted),
                    float(payload.get("duration") or 0.0),
                    results_path, log_path, utc_now_iso(), run_id,
                ),
            )

    def set_status(self, run_id: str, status: str) -> None:
        """Update only the status column."""
        with self._connect() as conn:
            conn.execute("UPDATE search_runs SET status = ? WHERE run_id = ?", (status, run_id))

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        """Fetch one run with its artifacts attached."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM search_runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            run = dict(row)
            run["artifacts"] = [
                dict(r) for r in conn.execute(
                    "SELECT * FROM run_artifacts WHERE run_id = ? ORDER BY created_at",
                    (run_id,),
                ).fetchall()
            ]
        run["params"] = _safe_json(run.get("params_json"), {})
        run["icp"] = _safe_json(run.get("icp_json"), {})
        run["error"] = _safe_json(run.get("error_json"), None)
        return run

    def list_runs(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        search: str = "",
        status: str = "",
        since: date | None = None,
    ) -> list[dict[str, Any]]:
        """
        List runs, newest first, with optional filters.

        Parameters
        ----------
        limit, offset : int
            Pagination window.
        search : str
            Substring match on label or run id.
        status : str
            Exact status filter; empty means all.
        since : date | None
            Only runs started on or after this date.
        """
        clauses = ["1=1"]
        params: list[Any] = []
        if search.strip():
            clauses.append("(LOWER(label) LIKE ? OR LOWER(run_id) LIKE ?)")
            needle = f"%{search.strip().lower()}%"
            params += [needle, needle]
        if status:
            clauses.append("status = ?")
            params.append(status)
        if since:
            clauses.append("date(started_at) >= ?")
            params.append(since.isoformat())
        params += [int(limit), int(offset)]

        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM search_runs WHERE {' AND '.join(clauses)} "  # noqa: S608
                "ORDER BY started_at DESC LIMIT ? OFFSET ?",
                params,
            ).fetchall()
        runs = [dict(r) for r in rows]
        for run in runs:
            run["params"] = _safe_json(run.get("params_json"), {})
            run["error"] = _safe_json(run.get("error_json"), None)
        return runs

    def delete_run(self, run_id: str, *, remove_files: bool = True) -> bool:
        """
        Delete a run, its artifact rows and (optionally) the files on disk.

        Returns
        -------
        bool
            True when a row was removed.
        """
        run = self.get_run(run_id)
        if run is None:
            return False
        if remove_files:
            for artifact in run.get("artifacts", []):
                _unlink(Path(artifact.get("path", "")))
            _unlink(Path(run.get("results_path") or ""))
            _unlink(Path(run.get("log_path") or ""))
            run_dir = get_settings().runs_dir / run_id
            if run_dir.is_dir():
                for child in sorted(run_dir.rglob("*"), reverse=True):
                    _unlink(child)
                try:
                    run_dir.rmdir()
                except OSError:
                    pass
        with self._connect() as conn:
            conn.execute("DELETE FROM run_artifacts WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM api_usage WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM app_events WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM search_runs WHERE run_id = ?", (run_id,))
        logger.info("Deleted run %s", run_id)
        return True

    def clear_history(self, *, remove_files: bool = True) -> int:
        """Delete every run. Returns the number removed."""
        runs = self.list_runs(limit=10_000)
        for run in runs:
            self.delete_run(run["run_id"], remove_files=remove_files)
        return len(runs)

    # ------------------------------------------------------------------ #
    # Artifacts
    # ------------------------------------------------------------------ #

    def add_artifact(
        self, run_id: str, *, kind: str, path: str | Path, row_count: int = 0
    ) -> dict[str, Any]:
        """Register an exported file against a run."""
        target = Path(path)
        size = target.stat().st_size if target.exists() else 0
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO run_artifacts (run_id, kind, filename, path, size_bytes, row_count)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, kind, target.name, str(target), size, int(row_count)),
            )
            artifact_id = cursor.lastrowid
        return {
            "id": artifact_id, "run_id": run_id, "kind": kind,
            "filename": target.name, "path": str(target),
            "size_bytes": size, "row_count": row_count,
        }

    def list_artifacts(self, *, kind: str = "", limit: int = 200) -> list[dict[str, Any]]:
        """List artifacts across all runs, newest first, joined to run labels."""
        clauses = ["1=1"]
        params: list[Any] = []
        if kind:
            clauses.append("a.kind = ?")
            params.append(kind)
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT a.*, r.label, r.started_at AS run_started, r.status AS run_status
                FROM run_artifacts a
                LEFT JOIN search_runs r ON r.run_id = a.run_id
                WHERE {' AND '.join(clauses)}
                ORDER BY a.created_at DESC LIMIT ?
                """,  # noqa: S608 - whitelisted clauses
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_artifact(self, artifact_id: int, *, remove_file: bool = True) -> bool:
        """Remove one artifact row and optionally its file."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT path FROM run_artifacts WHERE id = ?", (artifact_id,)
            ).fetchone()
            if row is None:
                return False
            if remove_file:
                _unlink(Path(row["path"]))
            conn.execute("DELETE FROM run_artifacts WHERE id = ?", (artifact_id,))
        return True

    # ------------------------------------------------------------------ #
    # API usage
    # ------------------------------------------------------------------ #

    def record_usage(
        self, provider: str, *, operation: str = "", calls: int = 1,
        ok: bool = True, run_id: str | None = None,
    ) -> None:
        """Record provider calls so the Dashboard can show API usage."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO api_usage (run_id, provider, operation, calls, ok)
                VALUES (?, ?, ?, ?, ?)
                """,
                (run_id, provider, operation, int(calls), 1 if ok else 0),
            )

    def usage_summary(self, days: int = 30) -> dict[str, Any]:
        """
        Aggregate API usage over the trailing *days* window.

        Returns
        -------
        dict[str, Any]
            ``{"by_provider": {...}, "failures": int, "total": int, "daily": [...]}``
        """
        cutoff = (datetime.now() - timedelta(days=days)).date().isoformat()
        with self._connect() as conn:
            by_provider = conn.execute(
                "SELECT provider, SUM(calls) AS calls, "
                "SUM(CASE WHEN ok = 0 THEN calls ELSE 0 END) AS failed "
                "FROM api_usage WHERE date(recorded_at) >= ? GROUP BY provider",
                (cutoff,),
            ).fetchall()
            daily = conn.execute(
                "SELECT date(recorded_at) AS day, provider, SUM(calls) AS calls "
                "FROM api_usage WHERE date(recorded_at) >= ? GROUP BY day, provider "
                "ORDER BY day",
                (cutoff,),
            ).fetchall()
        providers = {r["provider"]: {"calls": int(r["calls"] or 0),
                                     "failed": int(r["failed"] or 0)} for r in by_provider}
        return {
            "by_provider": providers,
            "total": sum(v["calls"] for v in providers.values()),
            "failures": sum(v["failed"] for v in providers.values()),
            "daily": [dict(r) for r in daily],
        }

    # ------------------------------------------------------------------ #
    # Dashboard aggregates
    # ------------------------------------------------------------------ #

    def dashboard_stats(self, *, trend_days: int = 14) -> dict[str, Any]:
        """
        Compute every KPI shown on the Dashboard in a single round-trip.

        Returns
        -------
        dict[str, Any]
            Totals, today's counts, success rate, average runtime and a daily
            trend series suitable for Plotly.
        """
        today = date.today().isoformat()
        cutoff = (date.today() - timedelta(days=trend_days)).isoformat()
        with self._connect() as conn:
            totals = conn.execute(
                """
                SELECT
                    COUNT(*)                                                   AS runs,
                    SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END)        AS completed,
                    SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END)           AS failed,
                    SUM(CASE WHEN status='cancelled' THEN 1 ELSE 0 END)        AS cancelled,
                    SUM(total_found)                                           AS leads,
                    SUM(enriched_count)                                        AS enriched,
                    SUM(qualified_count)                                       AS qualified,
                    AVG(NULLIF(duration_secs, 0))                              AS avg_runtime,
                    AVG(NULLIF(average_score, 0))                              AS avg_score
                FROM search_runs
                """
            ).fetchone()
            today_row = conn.execute(
                "SELECT COUNT(*) AS runs, IFNULL(SUM(total_found),0) AS leads "
                "FROM search_runs WHERE date(started_at) = ?",
                (today,),
            ).fetchone()
            trend = conn.execute(
                """
                SELECT date(started_at) AS day, COUNT(*) AS runs,
                       IFNULL(SUM(total_found), 0)     AS leads,
                       IFNULL(SUM(enriched_count), 0)  AS enriched
                FROM search_runs WHERE date(started_at) >= ?
                GROUP BY day ORDER BY day
                """,
                (cutoff,),
            ).fetchall()
            recent = conn.execute(
                "SELECT run_id, label, status, total_found, average_score, started_at "
                "FROM search_runs ORDER BY started_at DESC LIMIT 8"
            ).fetchall()

        data = dict(totals) if totals else {}
        runs = int(data.get("runs") or 0)
        completed = int(data.get("completed") or 0)
        return {
            "total_searches": runs,
            "completed_searches": completed,
            "failed_searches": int(data.get("failed") or 0),
            "cancelled_searches": int(data.get("cancelled") or 0),
            "today_searches": int((today_row or {})["runs"] or 0) if today_row else 0,
            "today_leads": int((today_row or {})["leads"] or 0) if today_row else 0,
            "total_leads": int(data.get("leads") or 0),
            "enriched_leads": int(data.get("enriched") or 0),
            "qualified_leads": int(data.get("qualified") or 0),
            "success_rate": (completed / runs * 100.0) if runs else 0.0,
            "avg_runtime": float(data.get("avg_runtime") or 0.0),
            "avg_score": float(data.get("avg_score") or 0.0),
            "trend": [dict(r) for r in trend],
            "recent": [dict(r) for r in recent],
        }

    def log_event(self, message: str, *, level: str = "INFO",
                  source: str = "app", run_id: str | None = None) -> None:
        """Append an application-level event (not agent logging)."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO app_events (run_id, level, source, message) VALUES (?, ?, ?, ?)",
                (run_id, level, source, message[:2000]),
            )

    def recent_events(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return the newest application events."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM app_events ORDER BY created_at DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _safe_json(raw: Any, default: Any) -> Any:
    """Parse a JSON column, returning *default* when empty or malformed."""
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _unlink(path: Path) -> None:
    """Delete a file if it exists, ignoring errors."""
    try:
        if path and path.is_file():
            path.unlink()
    except OSError as exc:
        logger.debug("Could not delete %s: %s", path, exc)


_REPOSITORY: HistoryRepository | None = None


def get_repository() -> HistoryRepository:
    """Return the process-wide repository singleton."""
    global _REPOSITORY
    if _REPOSITORY is None:
        _REPOSITORY = HistoryRepository()
    return _REPOSITORY
