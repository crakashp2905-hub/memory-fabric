"""Structured logs and metrics (checklist 8.4, NMO-192). Deterministic fixtures and schema
migration tests already exist elsewhere (capture/schema.py's and provenance/receipts.py's own
`migrate_v1_to_v2`, each with its own test) -- this module is the two sub-parts of that checklist
item that didn't yet: structured (JSON-serializable) log emission and simple in-process counters
and gauges. Both are pluggable collectors, not wired to stdout or any specific collector backend
-- this package has no long-running service to emit to yet, so records/metrics are captured
in-process and inspectable, exactly as much telemetry infrastructure as a library (not a
service) needs."""

from __future__ import annotations

import time
from dataclasses import dataclass

#: Checklist 8.4's own vocabulary; every record and filter call uses one of these.
LOG_LEVELS = ("debug", "info", "warning", "error")


@dataclass(frozen=True)
class LogRecord:
    """One structured log entry. `fields` must be JSON-serializable -- this is "structured
    logs", not a free-form string -- enforced by requiring only str/int/float/bool/None values,
    the same restriction `capture/schema.py`'s traces place on captured values."""

    level: str
    event: str
    fields: tuple[tuple[str, object], ...]
    timestamp: float

    def __post_init__(self) -> None:
        if self.level not in LOG_LEVELS:
            raise ValueError(f"unknown log level {self.level!r}; known: {LOG_LEVELS}")
        for key, value in self.fields:
            if not isinstance(value, (str, int, float, bool, type(None))):
                raise ValueError(
                    f"field {key!r} has non-JSON-serializable value of type {type(value)!r}"
                )

    def as_dict(self) -> dict[str, object]:
        return {"level": self.level, "event": self.event, "timestamp": self.timestamp,
                **dict(self.fields)}


class StructuredLogger:
    """An in-process, inspectable log sink. Not a replacement for a real logging backend --
    a real deployment would still forward these records to one -- but every call site in this
    package can depend on the same typed `log()` call regardless of what backend is wired up
    later, and tests can assert on exactly what was logged."""

    def __init__(self) -> None:
        self._records: list[LogRecord] = []

    def log(self, level: str, event: str, **fields: object) -> LogRecord:
        record = LogRecord(level, event, tuple(sorted(fields.items())), time.time())
        self._records.append(record)
        return record

    def records(self) -> tuple[LogRecord, ...]:
        return tuple(self._records)

    def filter(self, *, level: str | None = None, event: str | None = None) -> tuple[LogRecord, ...]:
        return tuple(r for r in self._records
                     if (level is None or r.level == level)
                     and (event is None or r.event == event))


class Metrics:
    """Simple in-process counters and gauges. Checklist: 'metrics' -- the operational-metrics
    half of NMO-261's 'extend doctor, health endpoints, operational metrics' is this collector's
    eventual consumer; a health endpoint reading these is product/deployment work this
    environment cannot build (no running service to expose one from), but the collector itself
    needs no service to exist and be tested."""

    def __init__(self) -> None:
        self._counters: dict[str, int] = {}
        self._gauges: dict[str, float] = {}

    def increment(self, name: str, by: int = 1) -> int:
        if by < 0:
            raise ValueError("increment() cannot decrease a counter; use a gauge for that")
        self._counters[name] = self._counters.get(name, 0) + by
        return self._counters[name]

    def set_gauge(self, name: str, value: float) -> None:
        self._gauges[name] = value

    def counters(self) -> dict[str, int]:
        return dict(self._counters)

    def gauges(self) -> dict[str, float]:
        return dict(self._gauges)
