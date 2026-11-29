# Spec: docu/spec/commands/serve.md (Requests are serialised; Gerrit's event stream)
"""``ger serve`` under requests that overlap: what must stay true however requests are run.

Today one request runs at a time, so these hold by construction. They are the net for
running requests side by side: a read answers as the repository was before or after a
rewrite, never something in between, and an event that arrives while a request is reading
Gerrit still drops what that request then stores.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.server.activity import follow_events
from gerrit_workflow_tools.server.httpd import GerHttpServer
from tests.event_fakes import Pushed, ScriptedEventSource
from tests.serve_golden import World, comparable
from tests.test_serve import V1


TOKEN = "t0ken"


@pytest.fixture
def served(serve_world: World) -> Iterator[GerHttpServer]:
    server = GerHttpServer(serve_world.api, token=TOKEN)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.api.activity.close()
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _http(server: GerHttpServer, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    headers = {"Authorization": f"Bearer {TOKEN}"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    request = urllib.request.Request(server.url + path, headers=headers, data=data)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


# --- Reads beside rewrites ------------------------------------------------------------------

READS = (
    "/stack",
    "/overview",
    "/show?rev=HEAD&comments=all",
    "/show?stack=1&ci=1",
    "/diff?rev=HEAD",
    "/stack/moves",
    "/agent/runbook",
)
READERS = 4
ROUNDS = 3
SWAPS = 4


def _settled(answer: Any, repo: Path) -> Any:
    """:func:`comparable`, and without ``cached``: whether CI content came from the cache depends on order."""

    def drop(item: Any) -> Any:
        if isinstance(item, dict):
            return {k: drop(v) for k, v in item.items() if k != "cached"}
        return [drop(v) for v in item] if isinstance(item, list) else item

    return drop(comparable(answer, repo))


def _read_rounds(
    served: GerHttpServer, repo: Path, stacks: tuple[dict[str, Any], dict[str, Any]], failures: list[str]
) -> None:
    """Ask every read :data:`ROUNDS` times; an answer that is neither of *stacks*' is a failure."""
    for _ in range(ROUNDS):
        for path in READS:
            status, body = _http(served, f"{V1}{path}")
            if status != 200:
                failures.append(f"{path}: {status} {body}")
            elif _settled(body, repo) not in (stacks[0][path], stacks[1][path]):
                failures.append(f"{path}: an answer that is neither stack's")


def _swap_back_and_forth(served: GerHttpServer, steps: tuple[list[str], list[str]], failures: list[str]) -> None:
    for n in range(SWAPS):
        status, body = _http(served, f"{V1}/stack/rewrite", {"steps": steps[n % 2]})
        if status != 200:
            failures.append(f"rewrite {n}: {status} {body}")


def test_reads_beside_rewrites_answer_as_the_stack_was_before_or_after_each(
    serve_world: World, served: GerHttpServer
) -> None:
    """Readers ask while a writer swaps two commits back and forth: each answer is one of the two stacks'."""
    order = [row.sha for row in serve_world.rows]
    swapped_steps = [order[1], order[0], *order[2:]]

    def answers() -> dict[str, Any]:
        out = {}
        for path in READS:
            status, body = _http(served, f"{V1}{path}")
            assert status == 200, (path, body)
            out[path] = _settled(body, serve_world.repo)
        return out

    as_built = answers()
    status, swap = _http(served, f"{V1}/stack/rewrite", {"steps": swapped_steps})
    assert status == 200, swap
    swapped_order = [commit["sha"] for commit in _http(served, f"{V1}/stack")[1]["commits"]]
    as_swapped = answers()
    back_steps = [swapped_order[1], swapped_order[0], *swapped_order[2:]]
    status, back = _http(served, f"{V1}/stack/rewrite", {"steps": back_steps})
    assert status == 200, back
    assert answers() == as_built, "the fixed dates make swapping back give the same commits and answers"
    assert as_swapped != as_built

    failures: list[str] = []
    stacks = (as_built, as_swapped)
    threads = [
        threading.Thread(target=_read_rounds, args=(served, serve_world.repo, stacks, failures)) for _ in range(READERS)
    ]
    threads.append(threading.Thread(target=_swap_back_and_forth, args=(served, (swapped_steps, back_steps), failures)))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not any(thread.is_alive() for thread in threads), "a request never came back"
    assert failures == []
    assert _http(served, f"{V1}/stack")[1]["commits"][0]["sha"] == order[0], "an even number of swaps"


# --- An event while a request reads Gerrit --------------------------------------------------


class _WatchedLock:
    """The service's lock, telling when the event stream's thread asks for it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.event_thread_waits = threading.Event()

    def __enter__(self) -> bool:
        if threading.current_thread().name == "ger-events":
            self.event_thread_waits.set()
        return self._lock.__enter__()

    def __exit__(self, *exc: Any) -> None:
        self._lock.__exit__(*exc)


def test_an_event_while_a_request_reads_gerrit_still_drops_what_that_request_stores(
    serve_world: World, served: GerHttpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0012: a request that read Gerrit before an event cannot store its answer after the event.

    The request is held right after Gerrit answered it, before it stores the answer; the event
    arrives then. However requests and events are kept apart (one lock today), the next read
    asks Gerrit again about the change the event named.
    """
    lock = _WatchedLock()
    monkeypatch.setattr(served, "api_lock", lock)
    connection = Pushed()
    activity = served.api.activity
    stream = follow_events(
        serve_world.repo,
        Settings.from_cwd(serve_world.repo),
        activity=activity,
        lock=served.api_lock,
        gerrit=serve_world.store,
        source=ScriptedEventSource(connection),
    )
    stream.start()
    try:
        connection.push(json.dumps({"type": "dropped-output"}))  # live at once, without the grace period
        deadline = time.monotonic() + 5
        while activity.sequence < 2 and time.monotonic() < deadline:
            activity.wait(activity.sequence, 1)
        live = activity.sequence
        assert live == 2, "live, then dropped-output"

        answered, release = threading.Event(), threading.Event()
        ask = serve_world.store.query_changes

        def held_after_gerrit_answers(*args: Any, **kwargs: Any) -> Any:
            rows = ask(*args, **kwargs)
            answered.set()
            assert release.wait(timeout=10)
            return rows

        monkeypatch.setattr(serve_world.store, "query_changes", held_after_gerrit_answers)
        first: list[tuple[int, Any]] = []
        reader = threading.Thread(target=lambda: first.append(_http(served, f"{V1}/stack")))
        reader.start()
        assert answered.wait(timeout=10)

        payload = serve_world.store.get_change(serve_world.keys[1])
        change = {"project": payload["project"], "branch": "main", "id": payload["change_id"], "number": 101}
        connection.push(json.dumps({"type": "comment-added", "change": change, "author": {"username": "alice"}}))
        # The event is either waiting for the request (one lock) or already applied (anything else).
        deadline = time.monotonic() + 5
        while not lock.event_thread_waits.is_set() and activity.sequence == live and time.monotonic() < deadline:
            time.sleep(0.01)
        assert lock.event_thread_waits.is_set() or activity.sequence > live

        monkeypatch.setattr(serve_world.store, "query_changes", ask)
        release.set()
        reader.join(timeout=10)
        assert first and first[0][0] == 200
        deadline = time.monotonic() + 5
        while activity.sequence == live and time.monotonic() < deadline:
            activity.wait(live, 1)
        assert activity.sequence > live, "the event was applied"

        asked = len(serve_world.store.queries())
        assert _http(served, f"{V1}/stack")[0] == 200
        again = serve_world.store.queries()[asked:]
        assert any(payload["change_id"] in query for query in again), "101 is asked for again, not served stale"
    finally:
        stream.stop()
