"""Tests for high-level request tracing with ``--debug-log``."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from gerrit_workflow_tools.cli import main as cli_ger
from gerrit_workflow_tools.core.call_trace import (
    CallTally,
    CallTraceEntry,
    call_totals,
    call_trace_json,
    collect_calls,
    format_call_trace_summary,
    format_size,
    gerrit_request_label,
    gerrit_request_label_from_url,
    record_call,
    reset_call_trace,
    set_call_trace_enabled,
)
from gerrit_workflow_tools.core.gerrit.rest import parallel_map


def test_gerrit_request_label_summarizes_batch_query() -> None:
    label = gerrit_request_label(
        "GET",
        "changes/",
        params=[
            ("q", "project:demo (change:Iaaa OR change:Ibbb OR change:Iccc)"),
            ("n", "85"),
            ("o", "SKIP_DIFFSTAT"),
        ],
    )
    assert label == "GET changes/?q=… (3 refs) n=85 o=SKIP_DIFFSTAT"


def test_gerrit_request_label_from_url() -> None:
    label = gerrit_request_label_from_url(
        "GET",
        "http://gerrit/a/changes/?q=change%3AIabc+OR+change%3AIdef&n=25&o=DETAILED_LABELS",
    )
    assert label == "GET changes/?q=… (2 refs) n=25 o=DETAILED_LABELS"


def test_format_call_trace_summary_groups_and_sorts() -> None:
    set_call_trace_enabled(True)
    try:
        record_call("git", "git log --reverse", 0.010)
        record_call("git", "git config --list", 0.002)
        record_call("gerrit", "GET changes/?q=… (25 refs)", 0.500)
        record_call("gerrit", "GET changes/test~1/comments", 0.050)
        summary = format_call_trace_summary()
    finally:
        set_call_trace_enabled(False)
        reset_call_trace()

    assert "request trace (562ms total):" in summary
    assert "gerrit 2 call(s), 550ms" in summary
    assert "500ms  GET changes/?q=… (25 refs)" in summary
    assert "git 2 call(s), 12ms" in summary
    assert "git log --reverse" in summary
    assert "git config --list" in summary


def test_format_call_trace_summary_aggregates_repeated_labels() -> None:
    set_call_trace_enabled(True)
    try:
        record_call("gerrit", "GET changes/test~1/reviewers/", 0.020)
        record_call("gerrit", "GET changes/test~1/reviewers/", 0.015)
        summary = format_call_trace_summary()
    finally:
        set_call_trace_enabled(False)
        reset_call_trace()

    assert "35ms x2  GET changes/{change}/reviewers/" in summary


def test_format_call_trace_summary_normalizes_change_paths() -> None:
    set_call_trace_enabled(True)
    try:
        record_call("gerrit", "GET changes/test~1/reviewers/", 0.020)
        record_call("gerrit", "GET changes/test~2/reviewers/", 0.015)
        summary = format_call_trace_summary()
    finally:
        set_call_trace_enabled(False)
        reset_call_trace()

    assert "35ms x2  GET changes/{change}/reviewers/" in summary


def test_call_totals_sum_the_traced_calls_by_kind() -> None:
    set_call_trace_enabled(True)
    try:
        record_call("git", "git log", 0.010)
        record_call("git", "git rev-parse", 0.002)
        record_call("gerrit", "GET changes/", 0.300)
        assert call_totals() == {"git": (2, 0.012), "gerrit": (1, 0.300)}
    finally:
        set_call_trace_enabled(False)
    assert call_totals() == {}


def test_call_tally_says_once_a_period_what_its_requests_cost() -> None:
    """The line closes the period on the request that ends it; a quiet stretch says nothing."""
    clock = {"t": 0.0}
    tally = CallTally(period=60, clock=lambda: clock["t"])
    poll = {"git": (6, 0.030), "gerrit": (2, 0.200)}

    assert tally.add(poll) is None
    clock["t"] = 30
    assert tally.add({"git": (6, 0.030)}) is None
    clock["t"] = 61
    assert tally.add(poll) == (
        "calls in the last 61s: 3 request(s), git 18 call(s), 90ms, gerrit 4 call(s), 400ms"
        " (since start 1 min: 3 request(s), git 18, gerrit 4)"
    )

    clock["t"] = 600  # nothing asked for nine minutes: the next request closes one long period
    assert tally.add({}) == (
        "calls in the last 539s: 1 request(s), git 0 call(s), 0ms, gerrit 0 call(s), 0ms"
        " (since start 10 min: 4 request(s), git 18, gerrit 4)"
    )
    clock["t"] = 610
    assert tally.add(poll) is None


def test_the_trace_says_how_much_each_response_held_and_never_its_content() -> None:
    """``--debug-log`` logs the size of a Gerrit or CI answer, summed per kind and per request label."""
    set_call_trace_enabled(True)
    try:
        record_call("gerrit", "GET changes/?q=… (8 refs)", 0.200, 14_200)
        record_call("gerrit", "GET changes/test~1/comments", 0.020, 800)
        record_call("gerrit", "GET changes/test~2/comments", 0.030, 700)
        record_call("gerrit", "GET changes/test~3/detail", 0.010)  # failed: no body
        record_call("ci", "GET jenkins.example", 0.400, 2_500_000)
        record_call("git", "git log", 0.005)
        summary = format_call_trace_summary()
    finally:
        set_call_trace_enabled(False)
        reset_call_trace()

    assert "gerrit 4 call(s), 260ms, 15.7 kB" in summary
    assert "200ms  GET changes/?q=… (8 refs), 14.2 kB" in summary
    assert "50ms x2  GET changes/{change}/comments, 1.5 kB" in summary
    assert summary.rstrip().count("GET changes/{change}/detail\n") == 1, "no size where no body came"
    assert "ci 1 call(s), 400ms, 2.5 MB" in summary
    assert "git 1 call(s), 5ms\n" in summary


def test_format_size() -> None:
    assert [format_size(n) for n in (0, 999, 1000, 14_249, 999_999, 3_100_000)] == [
        "0 B",
        "999 B",
        "1.0 kB",
        "14.2 kB",
        "1.0 MB",
        "3.1 MB",
    ]


def test_collect_calls_sees_its_own_context_and_its_parallel_workers_only() -> None:
    """A ``ger serve`` request's calls: its own and its ``parallel_map`` workers', not a background thread's."""

    background = threading.Thread(target=lambda: record_call("git", "git fetch", 0.5))
    with collect_calls() as calls:
        record_call("git", "git status", 0.01)
        parallel_map(
            [
                lambda: record_call("gerrit", "GET changes/1/", 0.02),
                lambda: record_call("gerrit", "GET changes/2/", 0.03),
            ]
        )
        background.start()
        background.join()
        assert calls == [], "filled when the block ends"
    assert sorted(entry.label for entry in calls) == ["GET changes/1/", "GET changes/2/", "git status"]
    record_call("git", "git log", 0.01)
    assert len(calls) == 3, "nothing is recorded outside the block"
    assert format_call_trace_summary() == "", "collected calls do not reach the --debug-log list"


def test_call_trace_json_counts_all_and_lists_the_slowest_in_order() -> None:

    entries = [CallTraceEntry("git", f"git {n}", n / 1000) for n in (5, 1, 9, 3)]
    entries.append(CallTraceEntry("gerrit", "GET changes/", 0.1))
    shaped = call_trace_json(entries, limit=3)
    assert shaped["git"] == {"count": 4, "ms": 18.0}
    assert shaped["gerrit"] == {"count": 1, "ms": 100.0}
    assert shaped["calls"] == [["git", "git 5", 5.0], ["git", "git 9", 9.0], ["gerrit", "GET changes/", 100.0]]
    assert shaped["calls_left_out"] == 2


def test_ger_trace_appends_one_record_per_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``GER_TRACE``: a ger command run in a terminal is measured beside the extension's records."""
    trace = tmp_path / "trace.jsonl"
    trace.write_text('{"kind": "action"}\n', encoding="utf-8")
    monkeypatch.setenv("GER_TRACE", str(trace))

    def handler(_argv: list[str]) -> int:
        record_call("git", "git status", 0.004)
        return 3

    monkeypatch.setattr(cli_ger, "_load_handler", lambda _path: handler)
    cli_ger._HANDLER_CACHE.clear()
    try:
        assert cli_ger.main(["log", "-v"]) == 3
    finally:
        cli_ger._HANDLER_CACHE.clear()
    first, record = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert first == {"kind": "action"}, "appended"
    assert (record["kind"], record["argv"], record["exit"]) == ("cli", ["log", "-v"], 3)
    assert record["git"] == {"count": 1, "ms": 4.0}
    assert record["t"] > 0 and record["ms"] >= 0
