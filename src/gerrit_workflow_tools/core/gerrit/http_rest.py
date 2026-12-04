"""``HttpGerritRest``: the :class:`GerritRest` seam over Gerrit's HTTP REST API."""

from __future__ import annotations

import http.client
import itertools
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request

from gerrit_workflow_tools.core.call_trace import gerrit_request_label_from_url, record_call
from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.gerrit.credentials import GerritAuth, credential_keys, gerrit_auth_from_settings
from gerrit_workflow_tools.core.gerrit.rest import (
    LOG_QUERY_OPTIONS,
    GerritApiError,
    GerritUnavailableError,
    change_path_id,
    encode_gerrit_path_segment,
    gerrit_error_reason,
    resolve_gerrit_web_base,
    strip_terminal_controls,
)
from gerrit_workflow_tools.core.http_connect import timed_out, urlopen, why_unreachable
from gerrit_workflow_tools.core.words import counted


logger = logging.getLogger(__name__)
READ_TIMEOUT = 60
"""Seconds Gerrit has to send the next part of an answer; connecting has less (``CONNECT_TIMEOUT``)."""

PROBE_DELAYS = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)
"""Seconds ``ger serve`` waits before each try of a Gerrit it could not reach; the last one repeats."""


class Reachability:
    """The Gerrit hosts that could not be reached, for as long as whoever holds this lives.

    A client built for one run has its own: once Gerrit did not answer, the run's later requests
    fail at once instead of each waiting out its own timeout, and the next run asks again.
    ``ger serve`` keeps one for its life and hands it to each request's run, so while Gerrit is
    away no request waits for it. Given *on_back*, it then asks the host in the background, after
    each of *delays* (:data:`PROBE_DELAYS`) in turn (the last repeating), until it answers: then the host is no longer
    away and *on_back* runs. Any answer counts, a refusal of the credentials too; only a request that
    does not connect, or gets no answer, leaves the host away. :meth:`forget` lets the next request
    ask itself (``refresh=1``).
    """

    def __init__(self, *, on_back: Callable[[], None] | None = None, delays: Sequence[float] | None = None) -> None:
        self._on_back = on_back
        self._delays = tuple(PROBE_DELAYS if delays is None else delays) if on_back is not None else ()
        self._away: dict[str, GerritUnavailableError] = {}
        self._watched: set[str] = set()
        self._lock = threading.Lock()
        self._closed = threading.Event()

    def away(self, web_base: str) -> GerritUnavailableError | None:
        """Why *web_base* could not be reached, while it still counts as away; else ``None``."""
        with self._lock:
            return self._away.get(web_base)

    def any_away(self) -> bool:
        """Whether some host counts as away: a client then waits to hear that it is back."""
        with self._lock:
            return bool(self._away)

    def failed(self, web_base: str, error: GerritUnavailableError, auth: GerritAuth | None) -> None:
        """*web_base* did not answer: it is away until it does, asked again with *auth* when there are delays."""
        with self._lock:
            self._away[web_base] = error
            if not self._delays or web_base in self._watched or self._closed.is_set():
                return
            self._watched.add(web_base)
        self._start(web_base, auth)

    def answered(self, web_base: str) -> None:
        """*web_base* answered: it is no longer away, and *on_back* runs when it was."""
        with self._lock:
            was_away = self._away.pop(web_base, None) is not None
        if was_away and self._on_back is not None:
            self._on_back()

    def forget(self) -> None:
        """Count no host as away: the next request asks Gerrit itself."""
        with self._lock:
            self._away.clear()

    def close(self) -> None:
        """Stop asking in the background."""
        self._closed.set()

    def _start(self, web_base: str, auth: GerritAuth | None) -> None:
        threading.Thread(target=self._watch, args=(web_base, auth), name="ger-gerrit-probe", daemon=True).start()

    def _watch(self, web_base: str, auth: GerritAuth | None) -> None:
        """Ask *web_base* until it answers. However this ends, a host still away gets a new watcher:
        :meth:`failed` starts none while this one is on record, so none may end and leave it away."""
        try:
            for delay in itertools.chain(self._delays, itertools.repeat(self._delays[-1])):
                if self._closed.wait(delay) or self.away(web_base) is None:  # stopped, forgotten, or answered
                    return
                if _answers(web_base, auth):
                    self.answered(web_base)
                    return
        finally:
            with self._lock:
                again = web_base in self._away and not self._closed.is_set()
                if not again:
                    self._watched.discard(web_base)
            if again:
                self._start(web_base, auth)


def _answers(web_base: str, auth: GerritAuth | None) -> bool:
    """Whether Gerrit at *web_base* answers at all: its version, the lightest thing to ask."""
    try:
        HttpGerritRest(web_base, auth=auth).get_json("config/server/version")
    except GerritUnavailableError as error:
        return error.reason not in ("unreachable", "no-answer")
    except (GerritApiError, http.client.HTTPException):  # it answered, if badly: a cut-off body too
        return True
    return True


def _change_path(change_id: str, suffix: str = "") -> str:
    """``changes/<id><suffix>`` for a triplet, Gerrit id or number; a bare Change-Id raises (:func:`change_path_id`)."""
    return f"changes/{encode_gerrit_path_segment(change_path_id(change_id))}{suffix}"


def _draft_path(change_id: str, revision: int | str, draft_id: str | None) -> str:
    """``changes/<id>/revisions/<rev>/drafts[/<draft-id>]``; a patchset number is a valid revision id."""
    suffix = f"/revisions/{encode_gerrit_path_segment(revision)}/drafts"
    return _change_path(change_id, f"{suffix}/{encode_gerrit_path_segment(draft_id)}" if draft_id else suffix)


def _file_map(data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """A CommentInfo map by file path, keeping only well-formed rows."""
    return {path: [c for c in rows if isinstance(c, dict)] for path, rows in data.items() if isinstance(rows, list)}


def _strip_magic_json_prefix(raw: str) -> str:
    s = raw.lstrip()
    if s.startswith(")]}'"):
        nl = s.find("\n")
        if nl != -1:
            return s[nl + 1 :]
    return raw


def _error_body(error: HTTPError) -> str:
    try:
        return error.read().decode("utf-8", errors="replace")
    except (OSError, ValueError):
        return ""


class HttpGerritRest:
    """HTTP client for Gerrit REST ``/a/`` endpoints using git-config credentials."""

    def __init__(
        self, web_base: str, *, auth: GerritAuth | None = None, reachability: Reachability | None = None
    ) -> None:
        """Use *web_base* (HTTPS origin) with credentials already resolved.

        Credentials are a construction-time input, not something read from git config per
        request — that is what keeps ``cwd`` off :class:`GerritRest`. *reachability* is what
        a longer-lived caller knows of hosts that did not answer; by default this client's own.
        """
        self.web_base = web_base.rstrip("/")
        self.auth = auth
        self._reachability = reachability if reachability is not None else Reachability()

    @property
    def host(self) -> str:
        """``host[:port]`` of :attr:`web_base`, which is how a failure names the server."""
        return urlsplit(self.web_base).netloc or self.web_base

    @classmethod
    def from_settings(
        cls, settings: Settings, *, web_base: str | None = None, reachability: Reachability | None = None
    ) -> HttpGerritRest:
        """Build a client with credentials taken from *settings*.

        *web_base* defaults to ``ger.webUrl`` (:func:`resolve_gerrit_web_base`, which
        raises :class:`ConfigError` when it is unset).
        """
        base = web_base if web_base is not None else resolve_gerrit_web_base(settings)
        return cls(base, auth=gerrit_auth_from_settings(settings, base), reachability=reachability)

    def _auth_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"Accept": "*/*"}
        if self.auth is None:
            raise GerritApiError(
                f"missing Gerrit credentials for {self.web_base} in git config; set ger.{self.web_base}.user and "
                f"ger.{self.web_base}.token, or run `ger setup`"
            )
        headers["Authorization"] = self.auth.header()
        return headers

    def _url(self, path: str, *, params: dict[str, str] | list[tuple[str, str]] | None) -> str:
        if params is None:
            q = ""
        elif isinstance(params, list):
            q = f"?{urlencode(params, doseq=True)}"
        else:
            q = f"?{urlencode(params)}"
        return f"{self.web_base}/a/{path.lstrip('/')}{q}"

    def _request_json(
        self,
        path: str,
        *,
        method: str = "GET",
        params: dict[str, str] | list[tuple[str, str]] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        raw = self._request(self._url(path, params=params), method=method, json_body=json_body)
        if not raw.strip():
            return {}
        try:
            # The one place Gerrit text enters: cleaned here, the cache, every dataclass and
            # ``ger serve`` see only printable text.
            parsed = strip_terminal_controls(json.loads(_strip_magic_json_prefix(raw)))
        except json.JSONDecodeError as e:
            raise GerritApiError(f"invalid JSON from Gerrit: {e}") from e
        return parsed

    def _request(self, url: str, *, method: str = "GET", json_body: dict[str, Any] | None = None) -> str:
        """One request to *url* with the credentials; the answer's text. Every failure is a :class:`GerritApiError`."""
        if (away := self._reachability.away(self.web_base)) is not None:
            raise away
        headers = self._auth_headers()
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=UTF-8"
        logger.info("%s %s", method, url)
        req = Request(url, headers=headers, method=method, data=data)
        label = gerrit_request_label_from_url(method, url)
        t0 = time.perf_counter()
        status: int | None = None
        body: bytes | None = None
        try:
            with urlopen(req, timeout=READ_TIMEOUT) as resp:
                body = resp.read()
                status = getattr(resp, "status", None)
            raw = body.decode("utf-8", errors="replace")
        except HTTPError as e:
            status = e.code
            self._reachability.answered(self.web_base)
            if e.code == 401:
                raise GerritUnavailableError(
                    f"Gerrit at {self.host} rejected the credentials (HTTP 401); "
                    f"check {credential_keys(self.auth, self.web_base)}, or run `ger setup`",
                    status=e.code,
                    reason="credentials",
                ) from e
            reason = gerrit_error_reason(_error_body(e), str(e.reason))
            logger.info("%s %s -> HTTP %s: %s", method, url, e.code, reason)
            raise GerritApiError(f"Gerrit HTTP {e.code}: {reason}", status=e.code, reason=reason) from e
        except (URLError, OSError) as e:
            waited = time.perf_counter() - t0
            words = (
                f"Gerrit unreachable at {self.host} (no answer in {waited:.0f} s)"
                if timed_out(e)
                else f"Gerrit unreachable at {self.host} ({why_unreachable(e)})"
            )
            away = GerritUnavailableError(words, reason="no-answer" if timed_out(e) else "unreachable")
            self._reachability.failed(self.web_base, away, self.auth)
            raise away from e
        finally:
            record_call("gerrit", label, time.perf_counter() - t0, None if body is None else len(body), outcome=status)
        self._reachability.answered(self.web_base)
        return raw

    def get_json(
        self,
        path: str,
        *,
        params: dict[str, str] | list[tuple[str, str]] | None = None,
    ) -> Any:
        """GET any path under ``/a/`` and return parsed JSON (same credentials as other methods)."""
        return self._request_json(path, params=params)

    def _request_dict(self, what: str, path: str, **request: Any) -> dict[str, Any]:
        """One request whose answer must be a JSON object; *what* names it in the error."""
        data = self._request_json(path, **request)
        if not isinstance(data, dict):
            raise GerritApiError(f"unexpected {what} response")
        return data

    def _request_rows(self, what: str, path: str, **request: Any) -> list[dict[str, Any]]:
        """One request whose answer must be a JSON list; returns its object rows."""
        data = self._request_json(path, **request)
        if not isinstance(data, list):
            raise GerritApiError(f"unexpected {what} response")
        rows = [row for row in data if isinstance(row, dict)]
        logger.info("%s -> %s", what, counted(len(rows), "row"))
        return rows

    def query_changes(
        self,
        query: str,
        *,
        n: int = 25,
        options: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """GET ``changes/?q=...`` and return a list of change dicts.

        *options* are passed as repeated ``o=`` query parameters (e.g. ``DETAILED_LABELS``).
        """
        params = [("q", query), ("n", str(n)), *(("o", opt) for opt in options or ())]
        return self._request_rows("changes query", "changes/", params=params)

    def query_accounts(self, query: str, *, n: int = 10) -> list[dict[str, Any]]:
        """GET ``accounts/?q=...`` and return account rows."""
        return self._request_rows("accounts query", "accounts/", params=[("q", query), ("n", str(n))])

    def get_account(self, account_id: int | str) -> dict[str, Any]:
        """GET account detail by Gerrit account id, username, email, or ``self``."""
        return self._request_dict("account detail", f"accounts/{encode_gerrit_path_segment(account_id)}/detail")

    def suggest_change_reviewers(
        self,
        change_id: str,
        *,
        query: str | None = None,
        n: int = 20,
    ) -> list[dict[str, Any]]:
        """GET suggested reviewers for ``change_id`` via ``changes/<id>/suggest_reviewers``."""
        params = [*((("q", query),) if query else ()), ("n", str(n))]
        return self._request_rows("suggest reviewers", _change_path(change_id, "/suggest_reviewers"), params=params)

    def get_plugin_project_reviewers(self, project: str) -> list[dict[str, Any]] | None:
        """GET project-level reviewer defaults from reviewers plugin (if installed)."""
        try:
            return self._request_rows("project reviewers", f"projects/{encode_gerrit_path_segment(project)}/reviewers")
        except GerritApiError as e:
            if e.status == 404:
                return None
            raise

    def get_change(self, change_id: str) -> dict[str, Any]:
        """GET one ChangeInfo shaped like a batch row (not ``/detail``: no ``current_revision``)."""
        return self._request_dict(
            "change detail", _change_path(change_id), params=[("o", o) for o in LOG_QUERY_OPTIONS]
        )

    def list_change_reviewers(self, change_id: str) -> list[dict[str, Any]]:
        """GET ``changes/<id>/reviewers/`` (lighter than full ``/detail``)."""
        return self._request_rows("list reviewers", _change_path(change_id, "/reviewers/"))

    def set_reviewers_batch(
        self,
        change_id: str,
        *,
        reviewers: list[str] | None = None,
        ccs: list[str] | None = None,
    ) -> dict[str, Any]:
        """POST multiple reviewers/CCs onto *change_id* in one review request."""
        reviewer_inputs: list[dict[str, str | bool]] = []
        reviewer_inputs.extend({"reviewer": reviewer, "confirmed": True} for reviewer in reviewers or [])
        reviewer_inputs.extend({"reviewer": cc, "state": "CC", "confirmed": True} for cc in ccs or [])
        if not reviewer_inputs:
            return {}
        return self._request_dict(
            "set reviewers",
            _change_path(change_id, "/revisions/current/review"),
            method="POST",
            json_body={"reviewers": reviewer_inputs},
        )

    def delete_reviewer(self, change_id: str, account_id: int) -> Any:
        """Remove *account_id* from *change_id* (REVIEWER or CC)."""
        path = _change_path(change_id, f"/reviewers/{encode_gerrit_path_segment(account_id)}")
        return self._request_json(path, method="DELETE")

    def set_topic(self, change_id: str, topic: str | None) -> None:
        """Set or clear the topic on *change_id*.

        Gerrit ``PUT /changes/{id}/topic`` returns the new topic as a bare JSON
        string (e.g. ``"my-topic"``), not a JSON object.  Clearing the topic
        yields ``204 No Content`` (mapped to ``{}`` by ``_request_json``).
        Both are valid; neither needs further validation.
        """
        self._request_json(_change_path(change_id, "/topic"), method="PUT", json_body={"topic": topic or ""})

    def set_wip(self, change_id: str, on: bool) -> dict[str, Any]:
        """Mark *change_id* work-in-progress when *on*, otherwise ready for review.

        Gerrit answers ``200 OK`` with a bare JSON string or no body, not an object.
        """
        path = _change_path(change_id, "/wip" if on else "/ready")
        answer = self._request_json(path, method="POST", json_body={})
        return answer if isinstance(answer, dict) else {}

    def set_private(self, change_id: str, on: bool) -> dict[str, Any]:
        """Mark *change_id* private when *on*, otherwise remove the private flag (answers as for WIP)."""
        path = _change_path(change_id, "/private")
        answer = (
            self._request_json(path, method="POST", json_body={}) if on else self._request_json(path, method="DELETE")
        )
        return answer if isinstance(answer, dict) else {}

    def get_comments(
        self,
        change_id: str,
        *,
        enable_context: bool = False,
        context_padding: int | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """GET inline comments grouped by file path (or special keys) for *change_id*."""
        params: dict[str, str] | None = None
        if enable_context:
            params = {"enable-context": "true"}
            if context_padding is not None:
                params["context-padding"] = str(context_padding)
        return _file_map(self._request_dict("comments", _change_path(change_id, "/comments"), params=params))

    def list_drafts(self, change_id: str, *, context_padding: int | None = None) -> dict[str, list[dict[str, Any]]]:
        """GET ``changes/<id>/drafts``: the caller's drafts on every patchset, grouped by file path;
        with *context_padding*, each with its ``context_lines``."""
        params = (
            None if context_padding is None else {"enable-context": "true", "context-padding": str(context_padding)}
        )
        return _file_map(self._request_dict("drafts", _change_path(change_id, "/drafts"), params=params))

    def put_draft(
        self, change_id: str, revision: int | str, comment: dict[str, Any], *, draft_id: str | None = None
    ) -> dict[str, Any]:
        """PUT ``…/revisions/<rev>/drafts`` (create) or ``…/drafts/<id>`` (update)."""
        return self._request_dict("draft", _draft_path(change_id, revision, draft_id), method="PUT", json_body=comment)

    def delete_draft(self, change_id: str, revision: int | str, draft_id: str) -> None:
        """DELETE ``…/revisions/<rev>/drafts/<id>``."""
        self._request_json(_draft_path(change_id, revision, draft_id), method="DELETE")

    def publish_drafts(
        self,
        change_id: str,
        *,
        message: str | None = None,
        labels: Mapping[str, int] | None = None,
        draft_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """POST a review, as the web UI's Send: every draft (*draft_ids* ``None``), only those, or none."""
        # Gerrit honours draft_ids_to_publish only with a publishing mode: with KEEP it publishes
        # nothing at all (checked against 3.14). So: all, the named ones, or none.
        review: dict[str, Any] = {"drafts": "PUBLISH_ALL_REVISIONS" if draft_ids is None or draft_ids else "KEEP"}
        if draft_ids:
            review["draft_ids_to_publish"] = list(draft_ids)
        if message:
            review["message"] = message
        if labels:
            review.update(labels=dict(labels))
        path = _change_path(change_id, "/revisions/current/review")
        return self._request_dict("publish drafts", path, method="POST", json_body=review)

    def list_reviewed_files(self, change_id: str, revision: int | str) -> list[str]:
        """GET ``changes/<id>/revisions/<rev>/files?reviewed``: the paths, not FileInfo rows."""
        data = self._request_json(_change_path(change_id, f"/revisions/{revision}/files/"), params={"reviewed": "true"})
        if not isinstance(data, list):
            raise GerritApiError("unexpected reviewed files response")
        return [path for path in data if isinstance(path, str)]

    def set_file_reviewed(self, change_id: str, revision: int | str, path: str, reviewed: bool) -> None:
        """PUT (mark) or DELETE (clear) ``changes/<id>/revisions/<rev>/files/<path>/reviewed``."""
        suffix = f"/revisions/{revision}/files/{encode_gerrit_path_segment(path)}/reviewed"
        self._request_json(_change_path(change_id, suffix), method="PUT" if reviewed else "DELETE")

    def get_related(self, change_id: str, revision: int | str = "current") -> dict[str, Any]:
        """GET ``changes/<id>/revisions/<rev>/related``."""
        return self._request_dict("related changes", _change_path(change_id, f"/revisions/{revision}/related"))

    def get_checks(self, change_id: str) -> list[dict[str, Any]]:
        """GET ``changes/<id>/revisions/current/checks`` (Checks plugin) and return raw rows.

        Rows are returned verbatim; deciding which states count as a failure is the
        caller's job (see ``GerritService._fetch_ci_result``).
        """
        return self._request_rows("checks", _change_path(change_id, "/revisions/current/checks"))

    def get_messages(self, change_id: str) -> list[dict[str, Any]]:
        """GET ``changes/<id>/messages`` and return raw ChangeMessageInfo rows."""
        return self._request_rows("messages", _change_path(change_id, "/messages"))
