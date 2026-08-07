"""
services.job_runner
===================
Background execution with progress, live logs and cooperative cancellation.

Why a thread
------------
The agents are synchronous and can run for minutes.  Executing them inside
Streamlit's script thread would freeze the page and make a Cancel button
impossible.  Instead a :class:`Job` owns a worker thread and a mutex-guarded
snapshot; the page polls that snapshot on each rerun.

Two rules keep this safe:

* the worker **never** calls a Streamlit API — it only mutates job state;
* cancellation is **cooperative** — the flag is an :class:`threading.Event`
  that the adapter checks between backend calls, so no thread is ever killed
  mid-write.
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Protocol

from config.constants import PIPELINE_STAGES
from utils.errors import FriendlyError, RunCancelledError, classify
from utils.logging_utils import LogEntry, RunLogCapture

logger = logging.getLogger("rupyz_studio.jobs")


class ProgressReporter(Protocol):
    """Interface the worker uses to publish progress."""

    def stage(self, key: str, detail: str = "") -> None: ...
    def advance(self, fraction: float, detail: str = "") -> None: ...
    def counter(self, **counters: int) -> None: ...
    def note(self, message: str, level: str = "INFO") -> None: ...
    @property
    def cancelled(self) -> bool: ...
    @property
    def cancel_event(self) -> threading.Event: ...


@dataclass(slots=True)
class JobSnapshot:
    """Immutable-by-convention view of a job, safe to read from the UI thread."""

    job_id: str
    status: str
    stage_key: str
    stage_label: str
    progress: float
    detail: str
    counters: dict[str, int]
    elapsed: float
    log_tail: list[LogEntry]
    result: Any = None
    error: FriendlyError | None = None

    @property
    def running(self) -> bool:
        """True while the worker is still executing."""
        return self.status in {"queued", "running"}

    @property
    def finished(self) -> bool:
        """True once the worker has stopped for any reason."""
        return not self.running


class Job:
    """
    A single background unit of work.

    Parameters
    ----------
    target : Callable[[ProgressReporter], Any]
        The work to perform. It receives a reporter and should check
        ``reporter.cancelled`` between expensive steps.
    name : str
        Thread name, useful when reading stack dumps.
    log_capacity : int
        How many log records to retain for the live console.
    """

    def __init__(
        self,
        target: Callable[[ProgressReporter], Any],
        *,
        name: str = "rupyz-job",
        log_capacity: int = 5_000,
    ):
        self.job_id: str = uuid.uuid4().hex[:10]
        self._target = target
        self._name = name
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._capture = RunLogCapture(capacity=log_capacity)

        self._status: str = "queued"
        self._stage_key: str = PIPELINE_STAGES[0].key
        self._stage_label: str = PIPELINE_STAGES[0].label
        self._progress: float = 0.0
        self._detail: str = ""
        self._counters: dict[str, int] = {}
        self._result: Any = None
        self._error: FriendlyError | None = None
        self._started_at: datetime | None = None
        self._finished_at: datetime | None = None

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    def start(self) -> "Job":
        """Launch the worker thread. Calling twice is a no-op."""
        with self._lock:
            if self._thread is not None:
                return self
            self._status = "running"
            self._started_at = datetime.now()
            self._thread = threading.Thread(target=self._run, name=self._name, daemon=True)
            self._thread.start()
        logger.info("Job %s started (%s)", self.job_id, self._name)
        return self

    def _run(self) -> None:
        """Worker body — owns all exception handling for the thread."""
        reporter = _Reporter(self)
        with self._capture:
            try:
                result = self._target(reporter)
                with self._lock:
                    self._result = result
                    self._status = "cancelled" if self._cancel.is_set() else "completed"
                    self._progress = 1.0 if self._status == "completed" else self._progress
            except RunCancelledError:
                with self._lock:
                    self._status = "cancelled"
                    self._error = classify(RunCancelledError("Run cancelled"))
                logger.info("Job %s cancelled", self.job_id)
            except BaseException as exc:  # noqa: BLE001 - boundary of the thread
                friendly = classify(exc)
                with self._lock:
                    self._status = "failed"
                    self._error = friendly
                logger.error("Job %s failed [%s]: %s", self.job_id, friendly.code, exc)
            finally:
                with self._lock:
                    self._finished_at = datetime.now()

    def cancel(self) -> None:
        """Request cancellation; the worker stops at its next checkpoint."""
        self._cancel.set()
        with self._lock:
            if self._status == "running":
                self._detail = "Cancelling — finishing the current step…"
        logger.info("Job %s cancellation requested", self.job_id)

    def join(self, timeout: float | None = None) -> None:
        """Block until the worker finishes (used by tests and CLI runs)."""
        if self._thread is not None:
            self._thread.join(timeout)

    # ------------------------------------------------------------------ #
    # State
    # ------------------------------------------------------------------ #

    @property
    def cancel_event(self) -> threading.Event:
        """The event passed down into adapter calls."""
        return self._cancel

    @property
    def status(self) -> str:
        """Current status string."""
        with self._lock:
            return self._status

    @property
    def elapsed_seconds(self) -> float:
        """Seconds since start (frozen once finished)."""
        with self._lock:
            if self._started_at is None:
                return 0.0
            end = self._finished_at or datetime.now()
            return max(0.0, (end - self._started_at).total_seconds())

    def snapshot(self, log_lines: int = 80) -> JobSnapshot:
        """Return a consistent view of the job for rendering."""
        with self._lock:
            return JobSnapshot(
                job_id=self.job_id,
                status=self._status,
                stage_key=self._stage_key,
                stage_label=self._stage_label,
                progress=min(1.0, max(0.0, self._progress)),
                detail=self._detail,
                counters=dict(self._counters),
                elapsed=self.elapsed_seconds,
                log_tail=self._capture.tail(log_lines),
                result=self._result,
                error=self._error,
            )

    @property
    def log_entries(self) -> list[LogEntry]:
        """Every log record captured during the run."""
        return self._capture.entries

    # ------------------------------------------------------------------ #
    # Mutators used by the reporter
    # ------------------------------------------------------------------ #

    def _set_stage(self, key: str, detail: str) -> None:
        stage = next((s for s in PIPELINE_STAGES if s.key == key), None)
        base = _stage_base_fraction(key)
        with self._lock:
            self._stage_key = key
            self._stage_label = stage.label if stage else key.replace("_", " ").title()
            self._detail = detail
            self._progress = max(self._progress, base)

    def _set_progress(self, fraction: float, detail: str) -> None:
        with self._lock:
            self._progress = min(1.0, max(self._progress, fraction))
            if detail:
                self._detail = detail

    def _set_counters(self, counters: dict[str, int]) -> None:
        with self._lock:
            self._counters.update(counters)


class _Reporter:
    """Concrete :class:`ProgressReporter` bound to a :class:`Job`."""

    __slots__ = ("_job",)

    def __init__(self, job: Job):
        self._job = job

    def stage(self, key: str, detail: str = "") -> None:
        """Move to a named pipeline stage."""
        self._job._set_stage(key, detail)  # noqa: SLF001 - same-module contract
        if detail:
            logger.info("%s", detail)

    def advance(self, fraction: float, detail: str = "") -> None:
        """
        Report progress *within* the current stage.

        *fraction* is 0-1 relative to the stage; it is mapped onto the stage's
        slice of the overall bar using the weights in
        :data:`config.constants.PIPELINE_STAGES`.
        """
        base = _stage_base_fraction(self._job._stage_key)  # noqa: SLF001
        weight = _stage_weight(self._job._stage_key)       # noqa: SLF001
        self._job._set_progress(base + weight * min(1.0, max(0.0, fraction)), detail)  # noqa: SLF001

    def counter(self, **counters: int) -> None:
        """Update named counters shown in the processing panel."""
        self._job._set_counters({k: int(v) for k, v in counters.items()})  # noqa: SLF001

    def note(self, message: str, level: str = "INFO") -> None:
        """Emit a log line that appears in the live console."""
        logger.log(logging.getLevelName(level.upper()) if isinstance(level, str) else level, message)

    @property
    def cancelled(self) -> bool:
        """True once cancellation has been requested."""
        return self._job.cancel_event.is_set()

    @property
    def cancel_event(self) -> threading.Event:
        """The job's cancel flag, passed straight into adapter calls."""
        return self._job.cancel_event

    def raise_if_cancelled(self) -> None:
        """Raise :class:`RunCancelledError` when cancellation was requested."""
        if self.cancelled:
            raise RunCancelledError("Run cancelled by operator")


def _stage_base_fraction(stage_key: str) -> float:
    """Cumulative weight of all stages before *stage_key*."""
    total = 0.0
    for stage in PIPELINE_STAGES:
        if stage.key == stage_key:
            return total
        total += stage.weight
    return total


def _stage_weight(stage_key: str) -> float:
    """Weight of a single stage (0 when unknown)."""
    return next((s.weight for s in PIPELINE_STAGES if s.key == stage_key), 0.0)
