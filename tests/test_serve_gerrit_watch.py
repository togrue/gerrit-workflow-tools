# Spec: docu/spec/commands/serve.md
"""``ger serve`` with a Gerrit that does not answer: the wait is paid once, not by every request.

Local work (the stack, a reword) must not queue for the connect timeout again and again, and the
service must notice by itself when Gerrit is back.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any
from urllib.error import URLError

import pytest

from gerrit_workflow_tools.core.gerrit import http_rest
from gerrit_workflow_tools.core.gerrit.reachability import Reachability, answers
from gerrit_workflow_tools.core.gerrit.rest import GerritUnavailableError
from gerrit_workflow_tools.core.git_run import git, git_out
from gerrit_workflow_tools.server.activity import Activity
from gerrit_workflow_tools.server.api import GerApi
from gerrit_workflow_tools.server.gerrit_watch import GerritWatch


WEB = "https://g.example"
V1 = "/api/v1"


@pytest.fixture
def silent_gerrit(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The real HTTP client against a host that never answers; the URLs it was asked."""
    git("config", "ger.webUrl", WEB, cwd=stack_repo)
    git("config", "ger.user", "u", cwd=stack_repo)
    git("config", f"ger.{WEB}.token", "t", cwd=stack_repo)
    asked: list[str] = []

    def _silent(request: Any, **_kwargs: object) -> Any:
        asked.append(request.full_url)
        raise URLError(TimeoutError("timed out"))

    monkeypatch.setattr(http_rest, "urlopen", _silent)
    return asked


def _get(api: GerApi, endpoint: str, **query: str) -> dict[str, Any]:
    return api.handle("GET", f"{V1}{endpoint}", {name: [value] for name, value in query.items()})


def test_requests_after_a_gerrit_that_did_not_answer_do_not_wait_for_it_again(
    stack_repo: Path, silent_gerrit: list[str]
) -> None:
    api = GerApi(stack_repo)
    first = _get(api, "/stack")
    assert first["gerrit_unavailable"]["reason"] == "no-answer"
    asked = len(silent_gerrit)
    assert asked >= 1

    # The next requests say the same, at once: Gerrit is not asked again.
    overview = _get(api, "/overview")
    assert overview["error"]["reason"] == "no-answer"
    head = git_out("rev-parse", "HEAD~1", cwd=stack_repo)
    reworded = api.handle("POST", f"{V1}/stack/reword", {}, {"rev": head, "message": "Offline", "keep_change_id": True})
    assert reworded["gerrit_unavailable"]["reason"] == "no-answer"
    assert git_out("log", "-1", "--format=%s", "HEAD~1", cwd=stack_repo) == "Offline"
    assert len(silent_gerrit) == asked

    # The user asked for Gerrit's answer: it is asked again.
    _get(api, "/overview", refresh="1")
    assert len(silent_gerrit) > asked


def test_without_gerrit_a_local_comment_is_written_and_gerrit_is_named_where_it_is_needed(
    stack_repo: Path, silent_gerrit: list[str]
) -> None:
    api = GerApi(stack_repo)
    head = git_out("rev-parse", "HEAD", cwd=stack_repo)
    path = git_out("diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD", cwd=stack_repo).splitlines()[0]

    def _new(**extra: str) -> dict[str, Any]:
        return api.handle("POST", f"{V1}/comments/new", {}, {"rev": head, "location": path, "message": "m", **extra})

    for state in ("local-draft", "note"):
        assert _new(state=state)["state"] == state
    # A draft is Gerrit's, and which one the default is depends on Gerrit: neither is guessed.
    for extra in ({"state": "draft"}, {}):
        with pytest.raises(GerritUnavailableError) as caught:
            _new(**extra)
        assert caught.value.reason == "no-answer"
    # Not "Gerrit has no such change": Gerrit was not asked.
    with pytest.raises(GerritUnavailableError):
        _get(api, "/patchsets", rev=head)


def test_each_request_gets_its_own_error_not_one_raised_again_and_again(
    stack_repo: Path, silent_gerrit: list[str]
) -> None:
    api = GerApi(stack_repo)
    _get(api, "/stack")
    raised = []
    for _ in range(2):
        with pytest.raises(GerritUnavailableError) as caught:
            _get(api, "/chains/1")
        raised.append(caught.value)
    assert raised[0] is not raised[1]
    assert str(raised[0]) == str(raised[1]) == "Gerrit at g.example does not answer (waited 0 s)"


def test_gerrit_back_raises_the_activity_sequence_and_is_asked_again() -> None:
    activity = Activity()
    answered = threading.Event()
    probes: list[str] = []

    def _probe(web_base: str) -> bool:
        probes.append(web_base)
        if len(probes) < 2:
            return False
        answered.set()
        return True

    watch = GerritWatch(activity, probe=_probe, interval=0.01)
    try:
        before = activity.sequence
        watch.reachability.failed(WEB, GerritUnavailableError("down", reason="no-answer"))
        assert activity.wait(before, 5) == before + 1
        assert answered.is_set()
        assert watch.reachability.down(WEB) is None
        assert probes[:2] == [WEB, WEB]
    finally:
        watch.stop()


def test_a_watch_never_down_never_probes() -> None:
    probes: list[str] = []

    def _probe(web_base: str) -> bool:
        probes.append(web_base)
        return True

    watch = GerritWatch(Activity(), probe=_probe, interval=0.01)
    threading.Event().wait(0.05)
    watch.stop()
    assert probes == []


def test_a_failure_is_about_its_own_host() -> None:
    downs: list[str] = []
    reachability = Reachability(on_down=downs.append)
    error = GerritUnavailableError("down", reason="unreachable")
    reachability.failed(WEB, error)
    reachability.failed(WEB, error)
    assert reachability.down(WEB) is error
    assert reachability.down("https://other.example") is None
    assert downs == [WEB]
    assert reachability.answered() is True
    assert reachability.answered() is False
    assert reachability.down(WEB) is None


def test_answers_says_whether_gerrit_answers_http_any_status_counting() -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen: list[tuple[str, str | None]] = []

    class _Gerrit(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append((self.path, self.headers.get("Authorization")))
            self.send_response(404)  # an error status is still Gerrit answering
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Gerrit)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert answers(f"http://127.0.0.1:{port}/")
    finally:
        server.shutdown()
        server.server_close()
    assert seen == [("/config/server/version", None)]  # no account needed, no credentials sent
    # Closed now: refused.
    assert not answers(f"http://127.0.0.1:{port}", timeout=1)
    assert not answers("not a url")


def test_answers_asks_the_way_every_rest_request_goes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Through the REST transport's own opener, so a proxy the requests take, the probe takes too."""
    from gerrit_workflow_tools.core import http_connect
    from gerrit_workflow_tools.core.gerrit import reachability

    # The one opener of the REST transport, with its proxy route: not a client of its own.
    assert vars(reachability)["urlopen"] is vars(http_rest)["urlopen"] is http_connect.urlopen
    asked: list[str] = []

    def _through_the_proxy(url: str, *, timeout: float) -> Any:
        asked.append(url)
        raise URLError(TimeoutError("timed out"))

    monkeypatch.setattr(reachability, "urlopen", _through_the_proxy)
    assert not answers(WEB)
    assert asked == [f"{WEB}/config/server/version"]
