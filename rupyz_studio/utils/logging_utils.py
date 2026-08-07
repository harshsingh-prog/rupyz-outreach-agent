"""
utils.logging_utils
===================
Capture agent logging without touching the agents.

The backend logs through the standard :mod:`logging` module.  Attaching a
handler to the root logger therefore gives the UI a live feed of exactly what
the agents emit — no polling of files, no changes to backend code.

:class:`RingBufferHandler` keeps a bounded, thread-safe deque of records so a
long run cannot exhaust memory, and :class:`RunLogCapture` scopes a capture to
a single run via a context manager.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Iterator, Literal

LogLevelName = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "SUCCESS"]

_LEVEL_ORDER: dict[str, int] = {
    "DEBUG": 10, "INFO": 20, "SUCCESS": 25,
    "WARNING": 30, "ERROR": 40, "CRITICAL": 50,
}


@dataclass(frozen=True, slots=True)
class LogEntry:
    """A single captured log line."""

    timestamp: datetime
    level: str
    logger_name: str
    message: str

    @property
    def clock(self) -> str:
        """``HH:MM:SS`` for compact console rendering."""
        return self.timestamp.strftime("%H:%M:%S")

    def format(self, *, with_logger: bool = True) -> str:
        """Return a single plain-text line."""
        source = f" {self.logger_name}" if with_logger else ""
        return f"{self.clock} {self.level:<8}{source}  {self.message}"

    def as_dict(self) -> dict[str, str]:
        """JSON-serialisable form, used when persisting a run's log."""
        return {
            "timestamp": self.timestamp.isoformat(timespec="seconds"),
            "level": self.level,
            "logger": self.logger_name,
            "message": self.message,
        }


class RingBufferHandler(logging.Handler):
    """
    Logging handler that retains the most recent *capacity* records.

    Thread-safe: agents are enriched concurrently, so records arrive from
    several worker threads at once.

    Parameters
    ----------
    capacity : int
        Maximum number of retained records.
    on_record : Callable[[LogEntry], None] | None
        Optional callback fired for every accepted record (used to mirror
        lines into a per-run buffer).
    """

    def __init__(self, capacity: int = 2_000, on_record: Callable[[LogEntry], None] | None = None):
        super().__init__()
        self._entries: deque[LogEntry] = deque(maxlen=capacity)
        self._lock = threading.RLock()
        self._on_record = on_record

    def emit(self, record: logging.LogRecord) -> None:  # noqa: D102 - stdlib contract
        try:
            entry = LogEntry(
                timestamp=datetime.fromtimestamp(record.created),
                level=record.levelname,
                logger_name=record.name,
                message=record.getMessage(),
            )
        except Exception:  # noqa: BLE001 - a broken log line must never crash a run
            return
        with self._lock:
            self._entries.append(entry)
        if self._on_record is not None:
            try:
                self._on_record(entry)
            except Exception:  # noqa: BLE001
                pass

    def snapshot(
        self,
        *,
        min_level: str = "DEBUG",
        contains: str = "",
        limit: int | None = None,
    ) -> list[LogEntry]:
        """
        Return a filtered copy of the buffer, oldest first.

        Parameters
        ----------
        min_level : str
            Drop records below this level.
        contains : str
            Case-insensitive substring filter over message and logger name.
        limit : int | None
            Keep only the newest *limit* entries after filtering.
        """
        threshold = _LEVEL_ORDER.get(min_level.upper(), 0)
        needle = contains.lower().strip()
        with self._lock:
            items: Iterable[LogEntry] = tuple(self._entries)
        result = [
            e for e in items
            if _LEVEL_ORDER.get(e.level, 20) >= threshold
            and (not needle or needle in e.message.lower() or needle in e.logger_name.lower())
        ]
        return result[-limit:] if limit else result

    def clear(self) -> None:
        """Drop every retained record."""
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def __iter__(self) -> Iterator[LogEntry]:
        return iter(self.snapshot())


_ROOT_HANDLER: RingBufferHandler | None = None
_ROOT_LOCK = threading.Lock()

#: Logger names whose records are worth surfacing in the UI console.
CAPTURED_LOGGERS: tuple[str, ...] = (
    "pipeline", "agents", "scoring", "email_system", "config_loader", "rupyz_studio",
)


class _NoiseFilter(logging.Filter):
    """Suppress chatty third-party libraries from the in-app console."""

    _MUTED = ("urllib3", "httpx", "httpcore", "openai._base_client", "watchdog",
              "PIL", "matplotlib", "asyncio", "streamlit")

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: D102
        return not record.name.startswith(self._MUTED)


def install_root_handler(capacity: int = 2_000, level: int = logging.INFO) -> RingBufferHandler:
    """
    Attach (once) a :class:`RingBufferHandler` to the root logger.

    Idempotent — safe to call on every Streamlit rerun.

    Parameters
    ----------
    capacity : int
        Ring-buffer size.
    level : int
        Minimum level the handler accepts.

    Returns
    -------
    RingBufferHandler
        The process-wide handler.
    """
    global _ROOT_HANDLER
    with _ROOT_LOCK:
        if _ROOT_HANDLER is not None:
            return _ROOT_HANDLER
        handler = RingBufferHandler(capacity=capacity)
        handler.setLevel(level)
        handler.addFilter(_NoiseFilter())
        root = logging.getLogger()
        root.addHandler(handler)
        if root.level > level or root.level == logging.NOTSET:
            root.setLevel(level)
        _ROOT_HANDLER = handler
        return handler


def get_root_handler() -> RingBufferHandler:
    """Return the installed handler, installing it on first use."""
    return _ROOT_HANDLER or install_root_handler()


class RunLogCapture:
    """
    Collect every log record emitted while a single run executes.

    Used as a context manager so the handler is always detached, even when the
    run raises or is cancelled::

        with RunLogCapture() as capture:
            ...
        entries = capture.entries
    """

    def __init__(self, capacity: int = 5_000, level: int = logging.INFO):
        self._handler = RingBufferHandler(capacity=capacity)
        self._handler.setLevel(level)
        self._handler.addFilter(_NoiseFilter())
        self._level = level
        self._attached = False
        self._previous_root_level: int | None = None

    def __enter__(self) -> "RunLogCapture":
        root = logging.getLogger()
        # A record is dropped at the logger before any handler sees it, so a
        # host process that configured WARNING would leave the live console
        # silently empty. Lower the threshold for the duration of the capture
        # and restore it afterwards.
        if root.level == logging.NOTSET or root.level > self._level:
            self._previous_root_level = root.level
            root.setLevel(self._level)
        root.addHandler(self._handler)
        self._attached = True
        return self

    def __exit__(self, *exc_info: object) -> Literal[False]:
        root = logging.getLogger()
        if self._attached:
            root.removeHandler(self._handler)
            self._attached = False
        if self._previous_root_level is not None:
            root.setLevel(self._previous_root_level)
            self._previous_root_level = None
        return False

    @property
    def entries(self) -> list[LogEntry]:
        """Every captured entry, oldest first."""
        return self._handler.snapshot()

    def tail(self, count: int = 60) -> list[LogEntry]:
        """The newest *count* entries."""
        return self._handler.snapshot(limit=count)

    def write(self, path: Path) -> Path:
        """Persist the capture as a plain-text log file and return the path."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "\n".join(e.format() for e in self.entries) or "(no output)",
            encoding="utf-8",
        )
        return path


def read_log_file(path: Path, max_lines: int = 500) -> list[str]:
    """
    Read the tail of a log file without loading the whole thing into memory.

    Parameters
    ----------
    path : Path
        File to read.
    max_lines : int
        Number of trailing lines to keep.

    Returns
    -------
    list[str]
        Trailing lines, or an explanatory single-item list when unreadable.
    """
    try:
        if not path.exists():
            return []
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return [line.rstrip("\n") for line in deque(handle, maxlen=max_lines)]
    except OSError as exc:
        return [f"(could not read {path.name}: {exc})"]
