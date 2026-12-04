"""Trace IDs (Milestone 6): one id for one customer request, on every log line.

Before this, each agent run had its own `run=` id. A single customer question starts a
coordinator run and then one run per specialist, so reading the logs meant guessing which
lines belonged together. Now every log line carries `trace=<id>`, the same id for everything
that happened because of one customer message, however many agents were involved.

How it works, in three small pieces:
  * a context variable holds the current trace id. Our tools run in the calling thread, so
    the specialists (started from inside the coordinator's tool loop) see the same value.
  * a log-record factory stamps every log record with that id, so any format string can use
    %(trace)s, and lines logged outside a request show "-".
  * TraceCollector keeps recent lines per trace in memory, so a request can be replayed as a
    timeline. A real system would send the same records to a tracing backend (OpenTelemetry,
    Langfuse and the like) and group them by trace id in just the same way.

Privacy: this adds ids and timing only. What we log is unchanged (never inputs or results).
"""

import contextvars
import logging
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager

_current: contextvars.ContextVar = contextvars.ContextVar("bank_agents_trace", default="-")
_installed = False


def new_trace_id() -> str:
    return uuid.uuid4().hex[:8]


def current_trace_id() -> str:
    return _current.get()


@contextmanager
def trace_scope(trace_id: str):
    """Everything logged inside the `with` block carries this trace id."""
    token = _current.set(trace_id)
    try:
        yield trace_id
    finally:
        _current.reset(token)


def install() -> None:
    """Stamp every log record with .trace. Safe to call many times."""
    global _installed
    if _installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = previous(*args, **kwargs)
        record.trace = _current.get()
        return record

    logging.setLogRecordFactory(factory)
    _installed = True


class TraceCollector(logging.Handler):
    """Remembers our own log lines per trace id (the most recent `keep_traces` traces)."""

    def __init__(self, keep_traces: int = 50, logger_name: str = "bank_agents"):
        super().__init__(level=logging.INFO)
        install()
        self.keep_traces = keep_traces
        self.logger_name = logger_name
        self._traces: OrderedDict = OrderedDict()

    def attach(self) -> "TraceCollector":
        logger = logging.getLogger(self.logger_name)
        if logger.getEffectiveLevel() > logging.INFO:
            logger.setLevel(logging.INFO)
        logger.addHandler(self)
        return self

    def detach(self) -> None:
        logging.getLogger(self.logger_name).removeHandler(self)

    def emit(self, record: logging.LogRecord) -> None:
        trace = getattr(record, "trace", "-")
        if trace == "-":
            return
        lines = self._traces.setdefault(trace, [])
        lines.append((record.created, record.levelname, record.getMessage()))
        while len(self._traces) > self.keep_traces:
            self._traces.popitem(last=False)

    def trace_ids(self) -> list:
        return list(self._traces)

    def lines(self, trace_id: str) -> list:
        return [message for _, _, message in self._traces.get(trace_id, [])]

    def timeline(self, trace_id: str) -> str:
        """The request as a readable timeline: milliseconds since it began, level, message."""
        entries = self._traces.get(trace_id)
        if not entries:
            return f"(no lines recorded for trace {trace_id})"
        start = entries[0][0]
        out = [f"trace {trace_id}: {len(entries)} lines"]
        for created, level, message in entries:
            out.append(f"  +{(created - start) * 1000:7.1f} ms  {level:<7}  {message}")
        return "\n".join(out)

    def runs(self, trace_id: str) -> dict:
        """Which agent runs belong to this trace: {run_id: agent_name}."""
        found: dict = {}
        for message in self.lines(trace_id):
            if message.startswith("run=") and " agent=" in message:
                run = message.split()[0][4:]
                agent = message.split(" agent=")[1].split()[0]
                found.setdefault(run, agent)
        return found
