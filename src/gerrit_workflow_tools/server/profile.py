"""``ger serve --profile FILE``: one JSON line per request served and per git, Gerrit or CI call.

Made to find where the service spends its time and its subprocesses, not to replay it: a line
holds timings, counts, exit codes and sizes, never a body or a command's output. A git command
line is cut at :data:`MAX_LABEL` characters (``argc`` keeps its length), so a call over a long
list of commits stays one short line. ``scripts/serve_profile_report.py`` sums a file up.

Lines (``ev``):

- ``start``: the service started (pid, repository, platform).
- ``req``: a request was answered: when it was received, began to run (after queueing behind
  the one before it) and was answered, its status and size, and how many calls it made.
- ``call``: one git, Gerrit or CI call; ``req`` names the request that made it, in its own
  thread or in a job it started in its context (``call_trace.submit_in_context``, as ``rest.parallel_map`` does),
  ``null`` for a background thread (the event stream, the reviewer catalog).
"""

from __future__ import annotations

import itertools
import json
import os
import platform
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from gerrit_workflow_tools.core.call_trace import CallRecord, set_call_observer


MAX_LABEL = 240
_MAX_QUERY_VALUE = 80
PROFILE_ENV = "GER_SERVE_PROFILE"
"""Names the profile file when ``--profile`` is not given: for a service an editor starts."""


_running: ContextVar[tuple[ServeProfile, RequestProfile] | None] = ContextVar("profiled_request", default=None)
"""The request running in this context, and the profile it belongs to: another profile's calls are not its."""


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


@dataclass
class RequestProfile:
    """One request as it is answered; the HTTP layer fills in what it learns."""

    id: int
    method: str
    path: str
    query: Mapping[str, list[str]]
    received: float = field(default_factory=time.time)
    started: float | None = None
    status: int | None = None
    size: int | None = None
    unlocked: bool = False
    dropped: bool = False
    calls: dict[str, list[float]] = field(default_factory=dict)

    def json(self, answered: float) -> dict[str, Any]:
        """The ``req`` line."""
        started = self.started if self.started is not None else self.received
        line: dict[str, Any] = {
            "ev": "req",
            "id": self.id,
            "method": self.method,
            "path": self.path,
            "query": {key: [_cut(v, _MAX_QUERY_VALUE) for v in values] for key, values in self.query.items()},
            "received": round(self.received, 4),
            "answered": round(answered, 4),
            "queued_ms": _ms(started - self.received),
            "run_ms": _ms(answered - started),
            "total_ms": _ms(answered - self.received),
            "status": self.status,
            "bytes": self.size,
        }
        if self.unlocked:
            line["unlocked"] = True
        if self.dropped:
            line["dropped"] = True
        for kind, times in sorted(self.calls.items()):
            line[kind] = len(times)
            line[f"{kind}_ms"] = _ms(sum(times))
        return line


class ServeProfile:
    """Writes the profile of one ``ger serve`` to *path*, appending; safe to call from any thread."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._out: IO[str] = path.open("a", encoding="utf-8", buffering=1)
        self._lock = threading.Lock()
        self._ids = itertools.count(1)

    def start(self, repo: Path) -> None:
        """Watch every call from now on, and write the ``start`` line."""
        self._write(
            {
                "ev": "start",
                "t": round(time.time(), 4),
                "pid": os.getpid(),
                "repo": str(repo),
                "platform": platform.platform(),
                "python": sys.version.split()[0],
            }
        )
        set_call_observer(self._on_call)

    def close(self) -> None:
        """Stop watching calls and close the file."""
        set_call_observer(None)
        with self._lock:
            self._out.close()

    def new_request(self, method: str, path: str, query: Mapping[str, list[str]]) -> RequestProfile:
        """A request just received."""
        return RequestProfile(next(self._ids), method, path, query)

    @contextmanager
    def running(self, request: RequestProfile) -> Iterator[None]:
        """*request* runs: the calls made inside, and in the jobs it starts, are its own."""
        request.started = time.time()
        token = _running.set((self, request))
        try:
            yield
        finally:
            _running.reset(token)

    def answered(self, request: RequestProfile) -> None:
        """Write *request*'s ``req`` line, now that its answer went out."""
        self._write(request.json(time.time()))

    def _on_call(self, call: CallRecord) -> None:
        running = _running.get()
        request = running[1] if running is not None and running[0] is self else None
        if request is not None:
            request.calls.setdefault(call.kind, []).append(call.seconds)
        line: dict[str, Any] = {
            "ev": "call",
            "req": request.id if request is not None else None,
            "thread": threading.current_thread().name,
            "kind": call.kind,
            "what": _cut(call.label, MAX_LABEL),
            "t": round(call.started, 4),
            "ms": _ms(call.seconds),
            "rc" if call.kind == "git" else "status": call.outcome,
            "bytes": call.size,
        }
        if call.kind == "git" and len(call.label) > MAX_LABEL:
            line["argc"] = call.label.count(" ")
        if call.detail:
            line["detail"] = _cut(call.detail, MAX_LABEL)
        self._write(line)

    def _write(self, line: dict[str, Any]) -> None:
        text = json.dumps(line, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            if not self._out.closed:
                self._out.write(text + "\n")
