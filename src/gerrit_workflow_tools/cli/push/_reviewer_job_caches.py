"""The push prompt's per-key caches of Gerrit answers and the bookkeeping that keeps stale answers out.

`ReviewerCatalog` owns one of each and calls them with its lock held; they do no locking
and no I/O (ADR-0006). A key is a lower-cased typed token or reviewer name. A request
bumps the key's generation; an answer for an older generation is not stored.
"""

from __future__ import annotations

from gerrit_workflow_tools.core.reviewers.validation import ReviewerStatus


class PrefixCompletionCache:
    """Prefix-completion results; a stale answer re-asks with the newest token (`retry`)."""

    def __init__(self) -> None:
        self._results: dict[str, list[str]] = {}
        self._generation: dict[str, int] = {}
        self._tokens: dict[str, str] = {}
        self._queued: set[str] = set()
        self._inflight: set[str] = set()

    def get(self, key: str) -> list[str] | None:
        """The cached matches for *key*, or ``None`` when Gerrit has not answered yet."""
        cached = self._results.get(key)
        return None if cached is None else list(cached)

    def store(self, key: str, matches: list[str]) -> None:
        self._results[key] = matches

    def is_current(self, key: str, generation: int) -> bool:
        return self._generation.get(key) == generation

    def store_if_current(self, key: str, generation: int, matches: list[str]) -> bool:
        """Store *matches* when *generation* is still the newest request for *key*; whether it was."""
        if not self.is_current(key, generation):
            return False
        self._results[key] = matches
        return True

    def request(self, key: str, token: str) -> int | None:
        """Note a new request for *key*; the generation to submit a job for, or ``None`` if one is pending."""
        gen = self._generation.get(key, 0) + 1
        self._generation[key] = gen
        self._tokens[key] = token
        if key in self._queued or key in self._inflight:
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

    def started(self, key: str) -> None:
        self._queued.discard(key)
        self._inflight.add(key)

    def finished(self, key: str) -> None:
        self._inflight.discard(key)


class ReviewerStatusCache:
    """Soft-validation statuses per `reviewer_key`; a request while one is queued or in flight is dropped."""

    def __init__(self) -> None:
        self.statuses: dict[str, ReviewerStatus] = {}
        self._generation: dict[str, int] = {}
        self._queued: set[str] = set()
        self._inflight: set[str] = set()

    def request(self, key: str) -> int | None:
        """The generation to submit a validate job for, or ``None`` when one is already pending."""
        if key in self._queued or key in self._inflight:
            return None
        gen = self._generation.get(key, 0) + 1
        self._generation[key] = gen
        self._queued.add(key)
        return gen

    def store_if_current(self, key: str, generation: int, status: ReviewerStatus) -> bool:
        """Store *status* when *generation* is still the newest request for *key*; whether it was."""
        if self._generation.get(key) != generation:
            return False
        self.statuses[key] = status
        return True

    def started(self, key: str) -> None:
        self._queued.discard(key)
        self._inflight.add(key)

    def finished(self, key: str) -> None:
        self._inflight.discard(key)
