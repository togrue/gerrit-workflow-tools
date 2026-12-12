"""High-level git/Gerrit/CI call timing for ``--debug-log`` and per ``ger serve`` request, with the
size of each HTTP response, and the hook ``ger serve --profile`` listens on.

Two sinks, one recording point (:func:`record_call`): the process-wide list ``--debug-log``
prints at the end of a command, and the list :func:`collect_calls` opens for one piece of work
(a ``ger serve`` request), which sees only the calls made in its own context: a background
thread's calls stay out of it, and a job started with :func:`submit_in_context` counts to it.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Executor, Future
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
from typing import Any, ParamSpec, TypeVar
from urllib.parse import parse_qs, urlparse


_ENABLED = False
_Record = tuple[str, str, float, int | None]
_records: list[_Record] = []
_collected: ContextVar[list[_Record] | None] = ContextVar("ger_collected_calls", default=None)
_CHANGE_PATH_RE = re.compile(r"^(GET|POST|PUT|DELETE) changes/[^/]+/")


@dataclass(frozen=True)
class CallTraceEntry:
    """One traced subprocess or HTTP round trip."""

    kind: str
    label: str
    seconds: float
    size: int | None = None
    """Bytes of the response body, for an HTTP call that got one."""


@dataclass(frozen=True)
class CallRecord:
    """One finished call as an observer sees it: when it started, how long it took, how it ended.

    *outcome* is git's exit code or the HTTP status (``None`` when no answer came back);
    *size* the bytes of output or body read; *detail* what *label* leaves out (a CI path).
    """

    kind: str
    label: str
    started: float
    seconds: float
    outcome: int | None = None
    size: int | None = None
    detail: str | None = None


CallObserver = Callable[[CallRecord], None]
_observer: CallObserver | None = None


def set_call_observer(observer: CallObserver | None) -> None:
    """Hand every call from now on to *observer* (``None`` stops), whether or not tracing is on."""
    global _observer
    _observer = observer


def set_call_trace_enabled(enabled: bool) -> None:
    """Turn request tracing on or off for the current CLI run."""

    global _ENABLED
    _ENABLED = enabled
    if not enabled:
        reset_call_trace()


def reset_call_trace() -> None:
    """Drop collected records (mainly for tests)."""

    _records.clear()


def record_call(  # noqa: PLR0913
    kind: str,
    label: str,
    seconds: float,
    size: int | None = None,
    *,
    outcome: int | None = None,
    detail: str | None = None,
) -> None:
    """Record one call that just finished: in the trace when tracing is on, and to the observer.

    *size* is the bytes read: the response body, or git's output (which the trace leaves out).
    """

    observer = _observer
    if observer is not None:
        observer(CallRecord(kind, label, time.time() - seconds, seconds, outcome, size, detail))
    record = (kind, label, seconds, None if kind == "git" else size)
    collected = _collected.get()
    if collected is not None:
        collected.append(record)
    if _ENABLED:
        _records.append(record)


_P = ParamSpec("_P")
_T = TypeVar("_T")


def submit_in_context(pool: Executor, fn: Callable[_P, _T], /, *args: _P.args, **kwargs: _P.kwargs) -> Future[_T]:
    """Run *fn* on *pool* in a copy of this context: the calls it makes count to the caller's.

    To :func:`collect_calls`' list and to the request ``ger serve --profile`` attributes them to;
    a thread submitted to without it records into neither.
    """
    context = copy_context()

    def run() -> _T:
        return context.run(fn, *args, **kwargs)

    return pool.submit(run)


@contextmanager
def collect_calls() -> Iterator[list[CallTraceEntry]]:
    """Collect the calls made in this context into the list yielded, filled when the block ends.

    Jobs started with :func:`submit_in_context` (``rest.parallel_map``) record into it too.
    Costs one context lookup per call; nothing is recorded outside the block.
    """
    raw: list[_Record] = []
    entries: list[CallTraceEntry] = []
    token = _collected.set(raw)
    try:
        yield entries
    finally:
        _collected.reset(token)
        entries.extend(CallTraceEntry(*record) for record in raw)


TRACE_CALL_LIMIT = 40
"""At most this many calls are listed one by one in :func:`call_trace_json` (the slowest); the totals count them all."""


def call_trace_json(entries: Sequence[CallTraceEntry], *, limit: int = TRACE_CALL_LIMIT) -> dict[str, Any]:
    """Per kind (``git``, ``gerrit``) the count and milliseconds, and the slowest calls in the order made."""
    totals = {kind: {"count": 0, "ms": 0.0} for kind in ("git", "gerrit")}
    for entry in entries:
        total = totals.setdefault(entry.kind, {"count": 0, "ms": 0.0})
        total["count"] += 1
        total["ms"] += entry.seconds * 1000
    kept = set(sorted(range(len(entries)), key=lambda index: entries[index].seconds, reverse=True)[:limit])
    calls = [
        [entry.kind, entry.label[:200], round(entry.seconds * 1000, 1)]
        for index, entry in enumerate(entries)
        if index in kept
    ]
    for total in totals.values():
        total["ms"] = round(total["ms"], 1)
    return {**totals, "calls": calls, "calls_left_out": len(entries) - len(calls)}


def gerrit_request_label(
    method: str,
    path: str,
    *,
    params: dict[str, str] | list[tuple[str, str]] | None,
) -> str:
    """Compact label for a Gerrit REST request."""

    base = f"{method} {path}"
    if not params:
        return base
    items = list(params.items()) if isinstance(params, dict) else list(params)
    q_vals = [value for key, value in items if key == "q"]
    if not q_vals:
        return base
    query = q_vals[0]
    ref_count = query.count(" OR ") + 1
    n_vals = [value for key, value in items if key == "n"]
    opt_vals = [value for key, value in items if key == "o"]
    suffix = f" ({ref_count} refs)"
    if n_vals:
        suffix += f" n={n_vals[0]}"
    if opt_vals:
        suffix += f" o={','.join(opt_vals)}"
    return f"{base}?q=…{suffix}"


def gerrit_request_label_from_url(method: str, url: str) -> str:
    """Compact label derived from a fully built Gerrit URL."""

    parsed = urlparse(url)
    path = parsed.path
    prefix = "/a/"
    if path.startswith(prefix):
        path = path[len(prefix) :]
    query = parse_qs(parsed.query, keep_blank_values=True)
    params: list[tuple[str, str]] = []
    for key, values in query.items():
        for value in values:
            params.append((key, value))
    return gerrit_request_label(method, path, params=params)


def run_traced(trace_file: str, argv: Sequence[str], run: Callable[[], int]) -> int:
    """Run one command, then append how it went to *trace_file* as one JSON line (``kind: "cli"``).

    For ``GER_TRACE``: a ger command a terminal runs is measured beside what else writes to the
    same file (a client tracing its own actions). Only a command that returns is written;
    a file that cannot be written is skipped.
    """
    started = time.time()
    began = time.perf_counter()
    with collect_calls() as calls:
        code = run()
    took = time.perf_counter() - began
    record = {
        "kind": "cli",
        "t": round(started * 1000, 1),
        "argv": list(argv),
        "exit": code,
        "ms": round(took * 1000, 1),
    }
    record.update(call_trace_json(calls))
    try:
        with open(trace_file, "a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")
    except OSError:
        pass
    return code


def _aggregate_label(kind: str, label: str) -> str:
    if kind != "gerrit":
        return label
    return _CHANGE_PATH_RE.sub(r"\1 changes/{change}/", label)


def format_call_trace_summary(collected: Sequence[CallTraceEntry] | None = None) -> str:
    """A human-readable timing report of *collected*, else of what ``--debug-log`` recorded; ``""`` when empty."""

    entries = list(collected) if collected is not None else [CallTraceEntry(*record) for record in _records]
    if not entries:
        return ""
    total = sum(entry.seconds for entry in entries)
    lines = [f"request trace ({total * 1000:.0f}ms total):"]
    for kind in ("gerrit", "ci", "git"):
        group = [entry for entry in entries if entry.kind == kind]
        if not group:
            continue
        group_total = sum(entry.seconds for entry in group)
        lines.append(f"  {kind} {len(group)} call(s), {group_total * 1000:.0f}ms{_size_suffix(group)}")
        aggregated: dict[str, list[CallTraceEntry]] = {}
        for entry in group:
            aggregated.setdefault(_aggregate_label(kind, entry.label), []).append(entry)
        rows = sorted(aggregated.items(), key=lambda item: sum(e.seconds for e in item[1]), reverse=True)
        for label, same in rows:
            count_suffix = f" x{len(same)}" if len(same) > 1 else ""
            seconds = sum(e.seconds for e in same)
            lines.append(f"    {seconds * 1000:6.0f}ms{count_suffix}  {label}{_size_suffix(same)}")
    return "\n".join(lines)


def call_totals(collected: Sequence[CallTraceEntry] | None = None) -> dict[str, tuple[int, float]]:
    """Calls of *collected*, else traced so far, by kind (``git``, ``gerrit``): how many and how long in all."""

    entries = list(collected) if collected is not None else [CallTraceEntry(*record) for record in _records]
    totals: dict[str, tuple[int, float]] = {}
    for kind, seconds in ((entry.kind, entry.seconds) for entry in entries):
        count, spent = totals.get(kind, (0, 0.0))
        totals[kind] = (count + 1, spent + seconds)
    return totals


@dataclass
class _Window:
    requests: int = 0
    calls: dict[str, tuple[int, float]] = field(default_factory=dict)

    def add(self, totals: dict[str, tuple[int, float]]) -> None:
        self.requests += 1
        for kind, (count, seconds) in totals.items():
            had, spent = self.calls.get(kind, (0, 0.0))
            self.calls[kind] = (had + count, spent + seconds)

    def describe(self, *, timed: bool) -> str:
        parts = [f"{self.requests} request(s)"]
        for kind in ("git", "gerrit"):
            count, seconds = self.calls.get(kind, (0, 0.0))
            parts.append(f"{kind} {count} call(s), {seconds * 1000:.0f}ms" if timed else f"{kind} {count}")
        return ", ".join(parts)


class CallTally:
    """Calls of a long-running process, summed per request; a summary line about once a *period*.

    Each request's :func:`call_totals` is added with :meth:`add`, which returns the summary
    of the period just past once it is over (``None`` until then): there is no timer, so a
    quiet period says nothing.
    """

    def __init__(self, *, period: float = 60.0, clock: Callable[[], float] = time.monotonic) -> None:
        self._period = period
        self._clock = clock
        self._started = self._window_start = clock()
        self._window = _Window()
        self._all = _Window()

    def add(self, totals: dict[str, tuple[int, float]]) -> str | None:
        """Count one request's calls; the summary line when this request closes a period."""

        self._window.add(totals)
        self._all.add(totals)
        now = self._clock()
        if now - self._window_start < self._period:
            return None
        line = (
            f"calls in the last {now - self._window_start:.0f}s: {self._window.describe(timed=True)}"
            f" (since start {(now - self._started) / 60:.0f} min: {self._all.describe(timed=False)})"
        )
        self._window_start = now
        self._window = _Window()
        return line


def format_size(size: int) -> str:
    """Bytes as a short size: ``512 B``, ``14.2 kB``, ``3.1 MB``."""

    if size < 1000:
        return f"{size} B"
    if size < 999_950:  # what would round to 1000.0 kB reads as 1.0 MB
        return f"{size / 1000:.1f} kB"
    return f"{size / 1_000_000:.1f} MB"


def _size_suffix(entries: list[CallTraceEntry]) -> str:
    """``, 14.2 kB`` summed over the entries that got a response body; empty when none did."""

    sizes = [entry.size for entry in entries if entry.size is not None]
    return f", {format_size(sum(sizes))}" if sizes else ""
