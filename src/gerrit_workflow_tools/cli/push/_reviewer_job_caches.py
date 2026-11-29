"""The push prompt's per-key caches of Gerrit answers and the bookkeeping that keeps stale answers out.

`ReviewerCatalog` owns one of each and calls them with its lock held; they do no locking
and no I/O (ADR-0006). A key is a lower-cased typed token or reviewer name. A request
bumps the key's generation; an answer for an older generation is not stored. A key has at
most one job queued or in flight.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Generic, TypeVar

from gerrit_workflow_tools.core.reviewers.validation import ReviewerStatus


T = TypeVar("T")


class _JobCache(Generic[T]):
    """Answers per key, the newest request's generation per key, and which keys have a job."""

    def __init__(self) -> None:
        self._results: dict[str, T] = {}
        self._generation: dict[str, int] = {}
        self._queued: set[str] = set()
        self._inflight: set[str] = set()

    def has(self, key: str) -> bool:
        return key in self._results

    @property
    def results(self) -> Mapping[str, T]:
        """The answers so far, read-only."""
        return self._results

    def store(self, key: str, value: T) -> None:
        self._results[key] = value

    def is_current(self, key: str, generation: int) -> bool:
        return self._generation.get(key) == generation

    def store_if_current(self, key: str, generation: int, value: T) -> bool:
        """Store *value* when *generation* is still the newest request for *key*; whether it was."""
        if not self.is_current(key, generation):
            return False
        self._results[key] = value
        return True

    def started(self, key: str) -> None:
        self._queued.discard(key)
        self._inflight.add(key)

    def finished(self, key: str) -> None:
        self._inflight.discard(key)

    def _pending(self, key: str) -> bool:
        return key in self._queued or key in self._inflight

    def _bump(self, key: str) -> int:
        gen = self._generation.get(key, 0) + 1
        self._generation[key] = gen
        return gen


class PrefixCompletionCache(_JobCache[list[str]]):
    """Prefix-completion results. A request while a job is pending still bumps the generation and
    keeps the newest token, so the pending job's answer is stale and `retry` asks again with it."""

    def __init__(self) -> None:
        super().__init__()
        self._tokens: dict[str, str] = {}

    def get(self, key: str) -> list[str] | None:
        """The cached matches for *key*, or ``None`` when Gerrit has not answered yet."""
        cached = self._results.get(key)
        return None if cached is None else list(cached)

    def request(self, key: str, token: str) -> int | None:
        """Note a new request for *key*; the generation to submit a job for, or ``None`` if one is pending."""
        gen = self._bump(key)
        self._tokens[key] = token
        if self._pending(key):
            return None
        self._queued.add(key)
        return gen

    def retry(self, key: str, *, allow_while_inflight: bool = False) -> tuple[int, str] | None:
        """The (generation, token) to submit again for an unanswered *key*, or ``None`` when no job is needed."""
        if key in self._results or key in self._queued:
            return None
        if key in self._inflight and not allow_while_inflight:
            return None
        token = self._tokens.get(key)
        if not token:
            return None
        self._queued.add(key)
        return self._generation.get(key, 0), token


class ReviewerStatusCache(_JobCache[ReviewerStatus]):
    """Soft-validation statuses per `reviewer_key`. A name's status does not depend on when it was
    asked, so a request while a job is pending is dropped rather than made newer."""

    def request(self, key: str) -> int | None:
        """The generation to submit a validate job for, or ``None`` when one is already pending."""
        if self._pending(key):
            return None
        gen = self._bump(key)
        self._queued.add(key)
        return gen
