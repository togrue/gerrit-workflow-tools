"""ChangeStore — a :class:`~gerrit_workflow_tools.core.gerrit.rest.GerritRest` backed by payloads.

Lives under ``tests/`` because no shipped code path constructs one: it exists so tests and
integration replay can substitute at the Gerrit seam. Conformance to ``GerritRest`` is
therefore not covered by mypy (which runs on ``src/``) and is asserted at runtime instead —
see ``test_change_store.py::test_change_store_implements_every_gerrit_rest_operation``.

Answers Gerrit questions from a dictionary of ChangeInfo payloads instead of HTTP. The
payloads can be authored by hand (unit tests) or recorded from a real server (integration
replay); the store does not care which, which is what makes it one adapter with two data
sources rather than two adapters.

It is **stateful**: ``set_topic``, ``set_wip``, ``set_private``, ``set_reviewers_batch`` and
``delete_reviewer`` mutate the stored payloads, so a subsequent read observes them. That is
what lets reviewer strategies be exercised through the seam rather than by asserting on mock
call records.

It also **records calls** (:attr:`calls`), for the few tests that care about *how* Gerrit was
asked rather than what came back — e.g. proving the stack overlay never falls back to
per-Change-Id queries. Core sends some requests concurrently (``parallel_map``), so the raw
:attr:`calls` order is not deterministic there: under the ``parallel_jobs`` fixture
:meth:`ChangeStore.ordered_calls` gives the order that is.

Freshness is deliberately not modelled: writes do not bump ``updated``. The store answers
questions; deciding what is stale is the cache's job, above the seam.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any

from gerrit_workflow_tools.core.gerrit import rest
from gerrit_workflow_tools.core.gerrit.rest import LOG_QUERY_OPTIONS, GerritApiError, change_path_id


DEFAULT_WEB_BASE = "https://gerrit.example"

_CHANGE_ID_SUFFIX_RE = re.compile(r"~(I[a-fA-F0-9]{40})$")
_PROJECT_SPLIT_RE = re.compile(r"(?=project:)")
_CONTEXT_FIELDS = frozenset({"context_lines", "source_content_type"})


def _without_comment_context(row: dict[str, Any]) -> dict[str, Any]:
    """Drop Gerrit context fields so a no-context fetch matches production REST."""
    if _CONTEXT_FIELDS.isdisjoint(row):
        return row
    return {key: value for key, value in row.items() if key not in _CONTEXT_FIELDS}


_ACCOUNT_DETAIL_FIELDS = ("name", "email", "username", "display_name", "avatars")


def _brief_account(account: Any) -> Any:
    """AccountInfo without ``DETAILED_ACCOUNTS``: just the id."""
    if not isinstance(account, dict) or "_account_id" not in account:
        return account
    return {key: value for key, value in account.items() if key not in _ACCOUNT_DETAIL_FIELDS}


def shape_change_info(row: dict[str, Any], options: list[str] | tuple[str, ...] | None) -> dict[str, Any]:  # noqa: C901
    """Return *row* with only the fields Gerrit sends for *options*.

    Seeded payloads carry every field; a real server sends optional ones only when asked
    (``rest-api-changes`` § Query Changes). Without this, a caller that forgets an option
    passes against the store and reads nothing from a real Gerrit.
    """
    opts = set(options or ())
    out = dict(row)
    labels_opt = opts & {"LABELS", "DETAILED_LABELS"}
    if not labels_opt:
        out.pop("labels", None)
        out.pop("permitted_labels", None)
    elif "DETAILED_LABELS" not in opts and isinstance(out.get("labels"), dict):
        out["labels"] = {
            name: {key: value for key, value in label.items() if key not in ("all", "values")}
            if isinstance(label, dict)
            else label
            for name, label in out["labels"].items()
        }
    if "DETAILED_LABELS" not in opts:
        out.pop("reviewers", None)
    if "SUBMITTABLE" not in opts:
        out.pop("submittable", None)
    if "MESSAGES" not in opts:
        out.pop("messages", None)
    if not opts & {"CURRENT_REVISION", "ALL_REVISIONS"}:
        out.pop("current_revision", None)
        out.pop("revisions", None)
    elif isinstance(out.get("revisions"), dict):
        revisions = out["revisions"]
        if "ALL_REVISIONS" not in opts:
            current = out.get("current_revision")
            revisions = {sha: rev for sha, rev in revisions.items() if sha == current}
        if not opts & {"CURRENT_COMMIT", "ALL_COMMITS"}:
            revisions = {
                sha: {key: value for key, value in rev.items() if key != "commit"} if isinstance(rev, dict) else rev
                for sha, rev in revisions.items()
            }
        out["revisions"] = revisions
    if "DETAILED_ACCOUNTS" not in opts:
        for key in ("owner", "submitter"):
            if key in out:
                out[key] = _brief_account(out[key])
    return out


def _row_account_id(row: dict[str, Any]) -> object:
    account = row.get("account")
    return account.get("_account_id") if isinstance(account, dict) else None


# --- Which parallel job made a call -----------------------------------------------------

JobPath = tuple[tuple[int, int], ...]
"""Where a call ran: one ``(batch, job)`` step per ``parallel_map`` it is nested in; ``()`` outside.

*job* is the submission index, which ``parallel_map`` fixes from its input order. While the
store records, *batch* is an id unique to the executor; :meth:`ChangeStore.ordered_calls`
renumbers it to the batch's position among the batches its caller started.
"""

_job = threading.local()
_batch_ids = iter(range(1 << 62))


def _current_job() -> JobPath:
    return getattr(_job, "path", ())


class _JobTaggingExecutor(ThreadPoolExecutor):
    """A ``ThreadPoolExecutor`` that marks each submitted job's thread with its :data:`JobPath`."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._parent = _current_job()
        self._batch = next(_batch_ids)
        self._submitted = 0

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        path = (*self._parent, (self._batch, self._submitted))
        self._submitted += 1

        def run() -> Any:
            outer = _current_job()
            _job.path = path
            try:
                return fn(*args, **kwargs)
            finally:
                _job.path = outer

        return super().submit(run)


def tag_parallel_jobs(monkeypatch: Any) -> None:
    """Make every ``parallel_map`` job tag the calls it makes (the ``parallel_jobs`` fixture)."""
    monkeypatch.setattr(rest, "ThreadPoolExecutor", _JobTaggingExecutor)


@dataclass(frozen=True)
class RecordedCall:
    """One call made through the store.

    *job* says which ``parallel_map`` job made it and *thread* where it ran; neither is part
    of equality.
    """

    method: str
    args: tuple[Any, ...] = ()
    kwargs: dict[str, Any] = field(default_factory=dict)
    job: JobPath = field(default=(), compare=False)
    thread: str = field(default="", compare=False)


def _in_deterministic_order(calls: Sequence[RecordedCall], depth: int = 0) -> Iterator[RecordedCall]:
    """*calls* (all in one job at *depth*) with each nested batch's jobs in submission order.

    The job at *depth* runs sequentially, and it waits for a batch it starts, so its own calls
    and its batches keep their recorded order; only the calls of a batch's jobs interleave.
    """
    batches = 0
    i = 0
    while i < len(calls):
        job = calls[i].job
        if len(job) == depth:
            yield calls[i]
            i += 1
            continue
        batch = job[depth][0]
        end = i
        while end < len(calls) and len(calls[end].job) > depth and calls[end].job[depth][0] == batch:
            end += 1
        by_job: dict[int, list[RecordedCall]] = {}
        for call in calls[i:end]:
            by_job.setdefault(call.job[depth][1], []).append(call)
        for index in sorted(by_job):
            for call in _in_deterministic_order(by_job[index], depth + 1):
                path = call.job
                yield replace(call, job=(*path[:depth], (batches, path[depth][1]), *path[depth + 1 :]))
        batches += 1
        i = end


class ChangeStore:
    """A :class:`GerritRest` over ChangeInfo payloads keyed by Gerrit ``id``."""

    def __init__(
        self,
        changes: dict[str, dict[str, Any]] | None = None,
        *,
        web_base: str = DEFAULT_WEB_BASE,
        accounts: dict[int, dict[str, Any]] | None = None,
        comments: dict[str, dict[str, list[dict[str, Any]]]] | None = None,
        checks: dict[str, list[dict[str, Any]]] | None = None,
        messages: dict[str, list[dict[str, Any]]] | None = None,
        project_reviewers: dict[str, list[dict[str, Any]]] | None = None,
        self_account_id: int | None = None,
        groups: dict[str, list[int]] | None = None,
    ) -> None:
        self.web_base = web_base.rstrip("/")
        self._changes: dict[str, dict[str, Any]] = dict(changes or {})
        self._accounts: dict[int, dict[str, Any]] = dict(accounts or {})
        self._self_account_id = self_account_id
        self._groups = {name.casefold(): list(members) for name, members in (groups or {}).items()}
        self._comments: dict[str, dict[str, list[dict[str, Any]]]] = dict(comments or {})
        self._drafts: dict[str, dict[str, list[dict[str, Any]]]] = {}
        self._reviewed: dict[tuple[str, str], set[str]] = {}
        self._related: dict[str, list[dict[str, Any]]] = {}
        self._checks: dict[str, list[dict[str, Any]]] = dict(checks or {})
        self._messages: dict[str, list[dict[str, Any]]] = dict(messages or {})
        self._project_reviewers = dict(project_reviewers) if project_reviewers is not None else None
        self._stubbed_queries: dict[str, list[dict[str, Any]]] = {}
        self._next_account_id = 9000
        self.calls: list[RecordedCall] = []

    # -- seeding and inspection ------------------------------------------------

    def stub_query(self, query: str, rows: list[dict[str, Any]]) -> None:
        """Return *rows* verbatim for an exact *query* string.

        For searches the payload engine below does not model (arbitrary Gerrit search
        syntax such as ``status:open``). Prefer seeding payloads where possible.
        """
        self._stubbed_queries[query] = rows

    def add_change(self, payload: dict[str, Any]) -> None:
        """Seed one more ChangeInfo, keyed by its Gerrit ``id``."""
        self._changes[payload["id"]] = payload

    def set_comments(self, change_ref: str, file_map: dict[str, list[dict[str, Any]]]) -> None:
        """Seed inline comments for one change."""
        self._comments[self._payload_id(change_ref)] = file_map

    def set_drafts(self, change_ref: str, file_map: dict[str, list[dict[str, Any]]]) -> None:
        """Seed the caller's draft comments for one change (each row carries ``patch_set``)."""
        self._drafts[self._payload_id(change_ref)] = file_map

    def set_checks(self, change_ref: str, rows: list[dict[str, Any]]) -> None:
        """Seed Checks-plugin rows for one change."""
        self._checks[self._payload_id(change_ref)] = rows

    def set_messages(self, change_ref: str, rows: list[dict[str, Any]]) -> None:
        """Seed change message rows for one change."""
        self._messages[self._payload_id(change_ref)] = rows

    def calls_to(self, method: str) -> list[RecordedCall]:
        """Recorded calls to one method, in order."""
        return [call for call in self.calls if call.method == method]

    def queries(self) -> list[str]:
        """Every Gerrit search query string this store was asked, in order."""
        return [str(call.args[0]) for call in self.calls_to("query_changes") if call.args]

    def ordered_calls(self) -> list[RecordedCall]:
        """:attr:`calls` in the order that does not depend on thread timing, each with its *job*.

        Calls a caller makes itself keep their order; the jobs of a ``parallel_map`` it starts
        follow in submission order, each job's own calls in order. Two runs that asked Gerrit
        the same way give equal lists, *job* included. Needs the ``parallel_jobs`` fixture.
        """
        untagged = [call for call in self.calls if not call.job and call.thread.startswith("ThreadPoolExecutor")]
        if untagged:
            raise AssertionError(f"calls from an untagged pool thread; use the parallel_jobs fixture: {untagged}")
        return list(_in_deterministic_order(self.calls))

    # -- internals -------------------------------------------------------------

    def _record(self, method: str, *args: Any, **kwargs: Any) -> None:
        thread = threading.current_thread().name
        self.calls.append(RecordedCall(method, args, kwargs, job=_current_job(), thread=thread))

    def _lookup_rows(self, ref: str) -> list[dict[str, Any]]:
        """Rows matching a Gerrit id, numeric change id, triplet, or bare Change-Id."""
        if ref in self._changes:
            return [self._changes[ref]]
        if ref.isdigit():
            rows = [row for row in self._changes.values() if row.get("_number") == int(ref)]
            if rows:
                return rows
        match = _CHANGE_ID_SUFFIX_RE.search(ref)
        if match:
            suffix = match.group(1)
            rows = [row for row in self._changes.values() if row.get("change_id") == suffix]
            if rows:
                return rows
        return [row for row in self._changes.values() if row.get("change_id") == ref]

    def _row_or_raise(self, ref: str) -> dict[str, Any]:
        rows = self._lookup_rows(ref)
        if not rows:
            raise GerritApiError(f"Gerrit HTTP 404: no matching change {ref}", status=404)
        return rows[0]

    def _payload_id(self, ref: str) -> str:
        rows = self._lookup_rows(ref)
        if rows:
            payload_id = rows[0].get("id")
            if isinstance(payload_id, str) and payload_id:
                return payload_id
        return ref

    def _require_unique_change_ref(self, ref: str) -> str:
        """Resolve *ref*, the ``{id}`` of a ``/changes/{id}/…`` request, to one change id.

        Every per-change operation of the store goes through here. Like
        :class:`HttpGerritRest`'s URL seam (:func:`change_path_id`), a bare Change-Id raises
        :class:`BareChangeIdError` whether or not it is ambiguous: ger must never send one.
        """
        return self._payload_id(change_path_id(ref))

    def _unique_row_or_raise(self, ref: str) -> dict[str, Any]:
        """:meth:`_row_or_raise` for a ``/changes/{id}`` request: an ambiguous bare Change-Id 404s."""
        self._require_unique_change_ref(ref)
        return self._row_or_raise(ref)

    def _query_rows(self, query: str) -> list[dict[str, Any]]:  # noqa: C901, PLR0912, PLR0915
        """Evaluate the query shapes this project actually issues.

        Handles project-scoped ``Change-Id`` OR batches (the stack overlay), exact
        ``project:P branch:B change:I`` triplet scoping, bare ``change:`` lookups, and
        ``since:`` delta freshness queries. ``has:draft`` keeps the changes the caller has
        drafts on.
        """
        if "has:draft" in query:
            drafted = {key for key, file_map in self._drafts.items() if any(file_map.values())}
            rest = query.replace("has:draft", "").strip()
            rows = self._query_rows(rest) if rest else list(self._changes.values())
            return [row for row in rows if str(row.get("id")) in drafted]
        since_match = re.search(r'since:"([^"]+)"', query) or re.search(r"since:(\S+)", query)
        if since_match:
            since_val = since_match.group(1).rstrip(")")
            project_match = re.search(r"project:(\S+)", query)
            project = project_match.group(1) if project_match else None
            since_result: list[dict[str, Any]] = []
            seen: set[tuple[str, Any]] = set()
            for row in self._changes.values():
                if project is not None and row.get("project") != project:
                    continue
                updated = row.get("updated")
                if not isinstance(updated, str) or updated < since_val:
                    continue
                key = (str(row.get("id") or ""), row.get("_number"))
                if key in seen:
                    continue
                seen.add(key)
                since_result.append(row)
            since_result.sort(key=lambda row: str(row.get("updated") or ""))
            return since_result

        result: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, Any]] = set()

        def _add(row: dict[str, Any] | None) -> None:
            if row is None:
                return
            key = (str(row.get("id") or ""), row.get("_number"))
            if key in seen_keys:
                return
            seen_keys.add(key)
            result.append(row)

        for part in _PROJECT_SPLIT_RE.split(query):
            part = part.strip().rstrip(")")
            if not part.startswith("project:"):
                continue
            match = re.match(r"project:(\S+)\s+(.*)", part, flags=re.DOTALL)
            if not match:
                continue
            project, rest = match.group(1), match.group(2).strip()
            if re.match(r"branch:\S+\s+change:", rest) and "(" not in rest:
                for branch, change_id in re.findall(r"branch:(\S+)\s+change:(\S+)", rest):
                    _add(self._changes.get(f"{project}~{branch}~{change_id.rstrip(')')}"))
                continue
            for change_id in re.findall(r"change:(\S+)", rest):
                change_id = change_id.rstrip(")")
                for row in self._changes.values():
                    if row.get("project") == project and row.get("change_id") == change_id:
                        _add(row)

        if "project:" not in query:
            for change_ref in re.findall(r"change:(\S+)", query):
                for row in self._lookup_rows(change_ref.rstrip(")")):
                    _add(row)

        for sha in re.findall(r"commit:(\S+)", query):
            needle = sha.rstrip(")").lower()
            for row in self._changes.values():
                current = row.get("current_revision")
                if isinstance(current, str) and current.lower() == needle:
                    _add(row)
                    continue
                revisions = row.get("revisions")
                if isinstance(revisions, dict) and any(
                    isinstance(key, str) and key.lower() == needle for key in revisions
                ):
                    _add(row)

        return result

    def _reviewer_rows(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Normalize a payload's ``reviewers`` (list or role-bucket form) to ReviewerInfo rows."""
        reviewers = payload.get("reviewers")
        if isinstance(reviewers, list):
            return [row for row in reviewers if isinstance(row, dict)]
        out: list[dict[str, Any]] = []
        if isinstance(reviewers, dict):
            for role in ("REVIEWER", "CC"):
                bucket = reviewers.get(role)
                if isinstance(bucket, list):
                    out.extend({"account": account, "state": role} for account in bucket if isinstance(account, dict))
        return out

    def _find_account(self, ref: int | str) -> dict[str, Any] | None:
        """The seeded account *ref* names, as ``accounts/{ref}`` resolves it: id, username, email or full name."""
        if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
            return self._accounts.get(int(ref))
        needle = ref.strip().casefold()
        for field_name in ("username", "email", "name"):
            for row in self._accounts.values():
                value = row.get(field_name)
                if isinstance(value, str) and value.casefold() == needle:
                    return row
        return None

    def _accounts_named(self, name: str) -> list[dict[str, Any]]:
        """The accounts a reviewer input *name* adds: one account, or a seeded group's members."""
        members = self._groups.get(name.strip().casefold())
        if members is not None:
            return [self._accounts[account_id] for account_id in members]
        return [self._account_or_reject(name)]

    def _account_or_reject(self, name: str) -> dict[str, Any]:
        account = self._find_account(name)
        if account is None:
            raise GerritApiError(f"Gerrit HTTP 400: {name} does not identify a registered user or group", status=400)
        return account

    # -- GerritRest: reads -----------------------------------------------------

    def query_changes(self, query: str, *, n: int = 25, options: list[str] | None = None) -> list[dict[str, Any]]:
        """Return ChangeInfo rows matching a Gerrit search query."""
        self._record("query_changes", query, n=n, options=options)
        if query in self._stubbed_queries:
            return list(self._stubbed_queries[query])[:n]
        rows = [row for row in self._query_rows(query) if self._matches_self_terms(query, row)]
        return [shape_change_info(row, options) for row in rows[:n]]

    def _matches_self_terms(self, query: str, row: dict[str, Any]) -> bool:
        """Whether *row* passes the *to review* query's ``reviewer:self``, ``-owner:self`` and ``-is:wip``.

        The rest of such a query is not modelled; these decide whose review a change waits on.
        Terms are matched whole, so ``-reviewer:self`` is not ``reviewer:self``.
        """
        terms = set(re.split(r"[\s()]+", query))
        if "reviewer:self" in terms:
            reviewers = {
                entry["account"].get("_account_id")
                for entry in self._reviewer_rows(row)
                if entry["state"] == "REVIEWER"
            }
            if self._self_account_id is None or self._self_account_id not in reviewers:
                return False
        if "-owner:self" in terms and (row.get("owner") or {}).get("_account_id") == self._self_account_id:
            return False
        return not ("-is:wip" in terms and row.get("work_in_progress"))

    def query_accounts(self, query: str, *, n: int = 10) -> list[dict[str, Any]]:
        """Return AccountInfo rows whose username, email or name contains *query*."""
        self._record("query_accounts", query, n=n)
        needle = query.strip().lower()
        out = [
            payload
            for payload in self._accounts.values()
            if any(
                isinstance(payload.get(f), str) and needle in str(payload[f]).lower()
                for f in ("username", "email", "name")
            )
        ]
        return out[:n]

    def get_change(self, change_id: str) -> dict[str, Any]:
        """Return one ChangeInfo, shaped like :class:`HttpGerritRest`'s ``LOG_QUERY_OPTIONS`` fetch."""
        self._record("get_change", change_id)
        return shape_change_info(self._unique_row_or_raise(change_id), LOG_QUERY_OPTIONS)

    def get_account(self, account_id: int | str) -> dict[str, Any]:
        """Return AccountInfo detail for one account."""
        self._record("get_account", account_id)
        if isinstance(account_id, str) and account_id.lower() == "self":
            if self._self_account_id is not None:
                payload = self._accounts.get(self._self_account_id)
            else:
                payload = next(iter(self._accounts.values()), None)
            if payload is None:
                raise GerritApiError("Gerrit HTTP 404: no matching account self", status=404)
            return payload
        payload = self._find_account(account_id)
        if payload is None:
            raise GerritApiError(f"Gerrit HTTP 404: no matching account {account_id}", status=404)
        return payload

    def get_comments(
        self,
        change_id: str,
        *,
        enable_context: bool = False,
        context_padding: int | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Return inline comments grouped by file path."""
        del context_padding
        self._record("get_comments", change_id)
        payload = self._comments.get(self._require_unique_change_ref(change_id), {})
        if enable_context:
            return payload
        return {path: [_without_comment_context(row) for row in rows] for path, rows in payload.items()}

    def list_drafts(self, change_id: str, *, context_padding: int | None = None) -> dict[str, list[dict[str, Any]]]:
        """Return the caller's drafts grouped by file path, like ``GET changes/<id>/drafts``; their
        seeded ``context_lines`` only when asked with *context_padding*, as Gerrit sends them."""
        self._record("list_drafts", change_id, context_padding=context_padding)
        drop = set() if context_padding is not None else {"context_lines"}
        return {
            path: [{k: v for k, v in row.items() if k not in drop} for row in rows]
            for path, rows in self._drafts.get(self._require_unique_change_ref(change_id), {}).items()
        }

    def list_reviewed_files(self, change_id: str, revision: int | str) -> list[str]:
        """The paths marked reviewed on *revision*, sorted, as ``files?reviewed`` lists them."""
        self._record("list_reviewed_files", change_id, revision)
        return sorted(self._reviewed.get((self._require_unique_change_ref(change_id), str(revision)), set()))

    def set_file_reviewed(self, change_id: str, revision: int | str, path: str, reviewed: bool) -> None:
        """Mark *path* reviewed on *revision*, or clear it; Gerrit takes any path."""
        self._record("set_file_reviewed", change_id, revision, path, reviewed)
        marked = self._reviewed.setdefault((self._require_unique_change_ref(change_id), str(revision)), set())
        (marked.add if reviewed else marked.discard)(path)

    def put_draft(
        self, change_id: str, revision: int | str, comment: dict[str, Any], *, draft_id: str | None = None
    ) -> dict[str, Any]:
        """Create or update a draft the way Gerrit does: the reply lands on *revision*."""
        self._record("put_draft", change_id, revision, comment, draft_id=draft_id)
        file_map = self._drafts.setdefault(self._require_unique_change_ref(change_id), {})
        if draft_id is not None:
            for rows in file_map.values():
                rows[:] = [row for row in rows if row.get("id") != draft_id]
        row = {**comment, "id": draft_id or f"draft-{len(self.calls)}", "patch_set": int(revision)}
        file_map.setdefault(str(comment["path"]), []).append(row)
        return dict(row)

    def delete_draft(self, change_id: str, revision: int | str, draft_id: str) -> None:
        """Delete one draft."""
        self._record("delete_draft", change_id, revision, draft_id)
        for rows in self._drafts.get(self._require_unique_change_ref(change_id), {}).values():
            rows[:] = [row for row in rows if row.get("id") != draft_id]

    def publish_drafts(
        self,
        change_id: str,
        *,
        message: str | None = None,
        labels: Mapping[str, int] | None = None,
        draft_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Move the drafts (all, or *draft_ids*) into the published comments and apply *labels*, as Gerrit does."""
        self._record(
            "publish_drafts",
            change_id,
            message=message,
            labels=dict(labels) if labels else None,
            draft_ids=list(draft_ids) if draft_ids is not None else None,
        )
        key = self._require_unique_change_ref(change_id)
        payload_labels = self._unique_row_or_raise(change_id).setdefault("labels", {})
        voter = {"_account_id": self._self_account_id} if self._self_account_id is not None else {}
        for name, value in (labels or {}).items():
            payload_labels[name] = {"value": value, "all": [{"value": value, **voter}]}
        published = self._comments.setdefault(key, {})
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f000")
        if message:
            self._messages.setdefault(key, []).append({"message": message})
        drafts = self._drafts.pop(key, {})
        for path, rows in drafts.items():
            chosen = [row for row in rows if draft_ids is None or row.get("id") in draft_ids]
            kept = [row for row in rows if row not in chosen]
            if kept:
                self._drafts.setdefault(key, {})[path] = kept
            # Gerrit stamps publish time: a published draft becomes its chain's newest comment.
            published.setdefault(path, []).extend({**row, "updated": stamp} for row in chosen)
        return {}

    def upload_patchset(self, change_ref: str, sha: str, number: int, *, parent: str | None = None) -> None:
        """Make *sha* the change's new current patchset *number*, as a push from elsewhere would.

        *parent* is its parent commit, as ``CURRENT_COMMIT`` reports it (the relation chain's parent).
        """
        row = self._row_or_raise(change_ref)
        revision: dict[str, Any] = {"_number": number}
        if parent is not None:
            revision["commit"] = {"parents": [{"commit": parent}]}
        row["revisions"] = {**row.get("revisions", {}), sha: revision}
        row["current_revision"] = sha

    def set_related(self, change_ref: str, rows: list[dict[str, Any]]) -> None:
        """Seed ``GET …/related`` for one change: RelatedChangeAndCommitInfo rows, newest first."""
        self._related[self._payload_id(change_ref)] = rows

    def get_related(self, change_id: str, revision: int | str = "current") -> dict[str, Any]:
        """Return the seeded relation chain; a change with none seeded is alone (``changes: []``)."""
        self._record("get_related", change_id, revision)
        return {"changes": self._related.get(self._require_unique_change_ref(change_id), [])}

    def get_checks(self, change_id: str) -> list[dict[str, Any]]:
        """Return Checks-plugin rows for the current revision."""
        self._record("get_checks", change_id)
        return self._checks.get(self._require_unique_change_ref(change_id), [])

    def get_messages(self, change_id: str) -> list[dict[str, Any]]:
        """Return change message rows for one change."""
        self._record("get_messages", change_id)
        return self._messages.get(self._require_unique_change_ref(change_id), [])

    def list_change_reviewers(self, change_id: str) -> list[dict[str, Any]]:
        """Return reviewer rows for one change."""
        self._record("list_change_reviewers", change_id)
        return self._reviewer_rows(self._unique_row_or_raise(change_id))

    def suggest_change_reviewers(
        self,
        change_id: str,
        *,
        query: str | None = None,
        n: int = 20,
    ) -> list[dict[str, Any]]:
        """Return suggested reviewer rows for one change."""
        self._record("suggest_change_reviewers", change_id, query=query, n=n)
        self._unique_row_or_raise(change_id)
        accounts = self.query_accounts(query, n=n) if query else list(self._accounts.values())[:n]
        return [{"account": payload} for payload in accounts]

    def get_plugin_project_reviewers(self, project: str) -> list[dict[str, Any]] | None:
        """Return project-level reviewer defaults, or ``None`` when the plugin is absent."""
        self._record("get_plugin_project_reviewers", project)
        if self._project_reviewers is None:
            return None
        return self._project_reviewers.get(project, [])

    # -- GerritRest: writes ----------------------------------------------------

    def set_reviewers_batch(
        self,
        change_id: str,
        *,
        reviewers: list[str] | None = None,
        ccs: list[str] | None = None,
    ) -> dict[str, Any]:
        """Add reviewers and CCs to one change; later reads observe them.

        With seeded accounts every name must identify an account or a seeded group (else the
        whole request is a 400 and nothing changes); a group adds its members.
        """
        self._record("set_reviewers_batch", change_id, reviewers=reviewers, ccs=ccs)
        payload = self._unique_row_or_raise(change_id)
        rows = self._reviewer_rows(payload)
        # Like Gerrit: the change owner is never added as its reviewer or CC; the request
        # still succeeds.
        owner = payload.get("owner")
        owner_id = owner.get("_account_id") if isinstance(owner, dict) else None
        if self._accounts:
            # Like Gerrit: every name must identify an account; one already on the change is
            # re-asserted in the requested state, not added twice.
            # A group name adds its members; it is no account, so ``accounts/{name}`` 404s on it.
            wanted = [
                (account, state)
                for names, state in ((reviewers or [], "REVIEWER"), (ccs or [], "CC"))
                for name in names
                for account in self._accounts_named(name)
            ]
            for account, state in wanted:
                if account["_account_id"] == owner_id:
                    continue
                rows = [row for row in rows if _row_account_id(row) != account["_account_id"]]
                rows.append({"account": dict(account), "state": state})
            payload["reviewers"] = rows
            return {}
        existing = {str(row.get("account", {}).get("username")) for row in rows if isinstance(row.get("account"), dict)}
        if isinstance(owner, dict) and isinstance(owner.get("username"), str):
            existing.add(owner["username"])
        for names, state in ((reviewers or [], "REVIEWER"), (ccs or [], "CC")):
            for name in names:
                if name in existing:
                    continue
                existing.add(name)
                self._next_account_id += 1
                rows.append({"account": {"username": name, "_account_id": self._next_account_id}, "state": state})
        payload["reviewers"] = rows
        return {}

    def delete_reviewer(self, change_id: str, account_id: int) -> Any:
        """Remove one reviewer or CC from a change."""
        self._record("delete_reviewer", change_id, account_id)
        payload = self._unique_row_or_raise(change_id)
        rows = self._reviewer_rows(payload)
        if all(_row_account_id(row) != account_id for row in rows):
            raise GerritApiError(f"Gerrit HTTP 404: Not found: {account_id}", status=404)
        removable = payload.get("removable_reviewers")
        if isinstance(removable, list) and all(
            not isinstance(row, dict) or row.get("_account_id") != account_id for row in removable
        ):
            raise GerritApiError("Gerrit HTTP 403: remove reviewer not permitted", status=403)
        payload["reviewers"] = [row for row in rows if _row_account_id(row) != account_id]
        return None

    def set_topic(self, change_id: str, topic: str | None) -> None:
        """Set or clear the change topic."""
        self._record("set_topic", change_id, topic)
        self._unique_row_or_raise(change_id)["topic"] = topic or None

    def set_wip(self, change_id: str, on: bool) -> dict[str, Any]:
        """Mark a change work-in-progress or ready for review."""
        self._record("set_wip", change_id, on)
        payload = self._unique_row_or_raise(change_id)
        payload["work_in_progress"] = on
        return payload

    def set_private(self, change_id: str, on: bool) -> dict[str, Any]:
        """Set or clear the private flag on a change."""
        self._record("set_private", change_id, on)
        payload = self._unique_row_or_raise(change_id)
        payload["is_private"] = on
        return payload
