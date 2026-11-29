"""``ger serve --profile``: one line per request and per call, timings and sizes, never a body."""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from gerrit_workflow_tools.server.api import GerApi
from gerrit_workflow_tools.server.httpd import GerHttpServer
from gerrit_workflow_tools.server.profile import MAX_LABEL, ServeProfile
from tests.change_store import ChangeStore


V1 = "/api/v1"


def _get(server: GerHttpServer, path: str) -> int:
    request = urllib.request.Request(server.url + path, headers={"Authorization": "Bearer t"})
    with urllib.request.urlopen(request, timeout=10) as response:
        response.read()
        return int(response.status)


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_profile_writes_each_request_with_the_calls_it_made(stack_repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "profile.jsonl"
    profile = ServeProfile(out)
    profile.start(stack_repo)
    server = GerHttpServer(GerApi(stack_repo, gerrit=ChangeStore({})), token="t", profile=profile)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert _get(server, f"{V1}/health?x=1") == 200
        assert _get(server, f"{V1}/health") == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        profile.close()

    lines = _lines(out)
    assert lines[0]["ev"] == "start"
    requests = [line for line in lines if line["ev"] == "req"]
    assert [(r["id"], r["path"], r["query"], r["status"]) for r in requests] == [
        (1, f"{V1}/health", {"x": ["1"]}, 200),
        (2, f"{V1}/health", {}, 200),
    ]
    first = requests[0]
    assert first["received"] <= first["answered"]
    assert first["total_ms"] >= first["run_ms"] >= 0
    assert first["bytes"] > 0
    calls = [line for line in lines if line["ev"] == "call" and line["req"] == 1]
    assert calls, "the request's git calls are tagged with it"
    assert first["git"] == len([c for c in calls if c["kind"] == "git"])
    assert {c["rc"] for c in calls if c["kind"] == "git"} <= {0, 1, 128}
    assert all("stdout" not in c and len(c["what"]) <= MAX_LABEL for c in calls)


def test_a_long_git_command_line_is_cut_but_counted(tmp_path: Path) -> None:
    from gerrit_workflow_tools.core.call_trace import record_call

    out = tmp_path / "p.jsonl"
    profile = ServeProfile(out)
    profile.start(tmp_path)
    try:
        record_call("git", "git log " + " ".join(f"{n:040x}" for n in range(50)), 0.01, outcome=0, size=12)
    finally:
        profile.close()
    [call] = [line for line in _lines(out) if line["ev"] == "call"]
    assert len(call["what"]) == MAX_LABEL and call["what"].endswith("…")
    assert (call["argc"], call["req"], call["rc"], call["bytes"]) == (51, None, 0, 12)


def test_a_job_the_request_starts_is_its_own_a_background_threads_call_is_not(
    stack_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``parallel_map`` job counts to the request that started it; the event stream's thread
    may call git while a request runs, and that call is nobody's request."""
    from gerrit_workflow_tools.core.call_trace import record_call
    from gerrit_workflow_tools.core.gerrit.rest import parallel_map

    out = tmp_path / "profile.jsonl"
    profile = ServeProfile(out)
    profile.start(stack_repo)
    api = GerApi(stack_repo, gerrit=ChangeStore({}))
    server = GerHttpServer(api, token="t", profile=profile)
    answer = api.handle

    def handle(*args: Any) -> Any:
        beside = threading.Thread(target=lambda: record_call("git", "git beside", 0.001, outcome=0), name="beside")
        beside.start()
        beside.join(timeout=5)
        parallel_map([lambda: record_call("gerrit", "GET job", 0.001, outcome=200)])
        return answer(*args)

    monkeypatch.setattr(api, "handle", handle)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert _get(server, f"{V1}/health") == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        profile.close()

    lines = _lines(out)
    [beside] = [line for line in lines if line["ev"] == "call" and line["what"] == "git beside"]
    assert (beside["req"], beside["thread"]) == (None, "beside")
    [request] = [line for line in lines if line["ev"] == "req"]
    [job] = [line for line in lines if line["ev"] == "call" and line["what"] == "GET job"]
    assert job["req"] == request["id"] and job["thread"] != "beside"
    assert request["gerrit"] == 1
    own = [line for line in lines if line["ev"] == "call" and line["req"] == request["id"]]
    assert own and request["git"] + request["gerrit"] == len(own), "the request counts its own calls only"


def test_a_request_is_only_its_own_profiles(tmp_path: Path) -> None:
    """The profile that listens now does not take a request another profile runs for one of its own."""
    from gerrit_workflow_tools.core.call_trace import record_call

    earlier, listening = ServeProfile(tmp_path / "a.jsonl"), ServeProfile(tmp_path / "b.jsonl")
    earlier.start(tmp_path)
    listening.start(tmp_path)
    try:
        with earlier.running(earlier.new_request("GET", "/x", {})):
            record_call("git", "git status", 0.001, outcome=0)
    finally:
        listening.close()
        earlier.close()
    [call] = [line for line in _lines(tmp_path / "b.jsonl") if line["ev"] == "call"]
    assert call["req"] is None
