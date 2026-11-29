"""The push prompt's per-key job caches: one job per key, stale answers kept out."""

from __future__ import annotations

from gerrit_workflow_tools.cli.push._reviewer_job_caches import PrefixCompletionCache, ReviewerStatusCache


def test_completion_request_while_pending_makes_the_running_answer_stale() -> None:
    cache = PrefixCompletionCache()
    first = cache.request("an", "an")
    assert first == 1
    cache.started("an")
    assert cache.request("an", "Ann") is None  # in flight: no second job, but generation 2
    cache.finished("an")
    assert cache.store_if_current("an", first, ["old"]) is False
    assert cache.get("an") is None
    assert cache.retry("an") == (2, "Ann")  # asks again with the newest token


def test_completion_retry_needs_no_job_when_answered_queued_or_tokenless() -> None:
    cache = PrefixCompletionCache()
    assert cache.retry("x") is None  # never asked: no token
    gen = cache.request("x", "x")
    assert cache.retry("x") is None  # already queued
    cache.started("x")
    assert cache.retry("x") is None
    assert cache.retry("x", allow_while_inflight=True) == (gen, "x")
    cache.store("x", ["xavier"])
    assert cache.retry("x") is None


def test_completion_get_returns_a_copy() -> None:
    cache = PrefixCompletionCache()
    cache.store("b", ["ben"])
    got = cache.get("b")
    assert got == ["ben"]
    assert got is not None
    got.append("bob")
    assert cache.get("b") == ["ben"]


def test_status_request_while_pending_is_dropped_without_a_newer_generation() -> None:
    cache = ReviewerStatusCache()
    gen = cache.request("ann")
    assert gen == 1
    cache.started("ann")
    assert cache.request("ann") is None
    cache.finished("ann")
    assert cache.store_if_current("ann", gen, "ok") is True  # still the newest request
    assert cache.has("ann")
    assert dict(cache.results) == {"ann": "ok"}
