"""Thread-safe background job runner with structured event streaming for UIs."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional


@dataclass
class JobEvent:
    seq: int
    job_id: str
    tool: str
    kind: str  # "status" | "log" | "progress" | "done" | "error"
    message: str = ""
    level: str = "info"
    progress: Optional[float] = None
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class JobState:
    job_id: str
    tool: str
    running: bool = True
    cancelled: bool = False
    ok: Optional[bool] = None
    result: Any = None
    error: Optional[str] = None


class JobContext:
    """Passed to background job callables for logging, progress, and cancellation checks."""

    def __init__(self, runner: "JobRunner", job_id: str, tool: str, cancel_event: threading.Event):
        self._runner = runner
        self.job_id = job_id
        self.tool = tool
        self._cancel_event = cancel_event

    @property
    def cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

    def log(self, message: str, level: str = "info") -> None:
        self._runner.emit(self.job_id, self.tool, "log", message=str(message), level=level)

    def status(self, message: str) -> None:
        self._runner.emit(self.job_id, self.tool, "status", message=str(message))

    def progress(self, value: float, message: str = "") -> None:
        clamped = max(0.0, min(1.0, float(value)))
        self._runner.emit(self.job_id, self.tool, "progress", message=message, progress=clamped)


class JobLogHandler(logging.Handler):
    """Logging handler that forwards records from a Python logger into a JobContext."""

    def __init__(self, ctx: JobContext, level: int = logging.INFO):
        super().__init__(level)
        self._ctx = ctx

    def emit(self, record: logging.LogRecord) -> None:
        try:
            lvl = record.levelname.lower()
            if lvl not in ("debug", "info", "warning", "error", "critical"):
                lvl = "info"
            self._ctx.log(self.format(record), level=lvl)
        except Exception:
            pass


class JobRunner:
    """Manages background tool jobs with event history and optional push callbacks."""

    def __init__(self, max_events: int = 2000, on_event: Optional[Callable[[JobEvent], None]] = None):
        self._lock = threading.Lock()
        self._seq = 0
        self._job_counter = 0
        self._events: list[JobEvent] = []
        self._max_events = max_events
        self._jobs: dict[str, JobState] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._on_event = on_event

    def set_event_callback(self, callback: Optional[Callable[[JobEvent], None]]) -> None:
        with self._lock:
            self._on_event = callback

    def emit(
        self,
        job_id: str,
        tool: str,
        kind: str,
        message: str = "",
        level: str = "info",
        progress: Optional[float] = None,
        payload: Optional[dict[str, Any]] = None,
    ) -> JobEvent:
        with self._lock:
            self._seq += 1
            ev = JobEvent(
                seq=self._seq,
                job_id=job_id,
                tool=tool,
                kind=kind,
                message=message,
                level=level,
                progress=progress,
                payload=payload or {},
            )
            self._events.append(ev)
            if len(self._events) > self._max_events:
                self._events = self._events[-self._max_events :]
            cb = self._on_event
        if cb is not None:
            try:
                cb(ev)
            except Exception:
                pass
        return ev

    def start(self, tool: str, target: Callable[[JobContext], Any]) -> str:
        with self._lock:
            for existing in self._jobs.values():
                if existing.tool == tool and existing.running:
                    raise RuntimeError(f"A '{tool}' job is already running")
            self._job_counter += 1
            job_id = f"{tool}-{self._job_counter}"
            cancel_ev = threading.Event()
            state = JobState(job_id=job_id, tool=tool, running=True)
            self._jobs[job_id] = state
            self._cancel_events[job_id] = cancel_ev

        ctx = JobContext(self, job_id, tool, cancel_ev)

        def _worker() -> None:
            try:
                result = target(ctx)
                with self._lock:
                    state.running = False
                    state.ok = True
                    state.result = result
                payload = result if isinstance(result, dict) else {"result": result}
                self.emit(job_id, tool, "done", message="Complete.", payload=payload)
            except InterruptedError as exc:
                with self._lock:
                    state.running = False
                    state.cancelled = True
                    state.ok = False
                    state.error = str(exc)
                self.emit(job_id, tool, "error", message=str(exc), level="warning", payload={"cancelled": True})
            except Exception as exc:
                with self._lock:
                    state.running = False
                    state.ok = False
                    state.error = str(exc)
                self.emit(job_id, tool, "error", message=str(exc), level="error")

        thread = threading.Thread(target=_worker, name=f"stellar-job-{job_id}", daemon=True)
        with self._lock:
            self._threads[job_id] = thread
        thread.start()
        return job_id

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            ev = self._cancel_events.get(job_id)
            if ev is None:
                return False
            ev.set()
            return True

    def wait(self, job_id: str, timeout: Optional[float] = None) -> Optional[JobState]:
        with self._lock:
            thread = self._threads.get(job_id)
        if thread is not None:
            thread.join(timeout=timeout)
        with self._lock:
            return self._jobs.get(job_id)

    def get_events(self, since_seq: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            return [ev.to_dict() for ev in self._events if ev.seq > since_seq]

    def get_state(self, job_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            st = self._jobs.get(job_id)
            return asdict(st) if st else None
