"""When Gerrit cannot be asked at all, every command says so once and never guesses.

Pins agreement *between* commands: ``ger log``, ``ger show``, ``ger edit -n`` and the push
preview meet an unreachable Gerrit (or one that rejects the credentials) through the same
seam, report the same one line, and show local state as unknown rather than "not pushed".
"""

from __future__ import annotations

import http.client
import io
import threading
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError

import pytest

from gerrit_workflow_tools.cli.commands.edit import main as edit_main
from gerrit_workflow_tools.cli.commands.log import main as log_main
from gerrit_workflow_tools.cli.commands.push import main as push_main
from gerrit_workflow_tools.cli.commands.show import main as show_main
from gerrit_workflow_tools.cli.common import ExitCode
from gerrit_workflow_tools.core.gerrit import http_rest
from gerrit_workflow_tools.core.gerrit.credentials import GerritAuth
from gerrit_workflow_tools.core.gerrit.http_rest import HttpGerritRest, Reachability
from gerrit_workflow_tools.core.gerrit.rest import GerritUnavailableError
from gerrit_workflow_tools.core.git.run import git
from gerrit_workflow_tools.server.api import PREFIX, GerApi
from tests.conftest import json_stdout, run_cli


UNREACHABLE = "Gerrit unreachable at g.example (connection refused)"


class _DownGerrit:
    """A ``GerritRest`` whose every call fails the way an unreachable host does."""

    web_base = "https://g.example"

    def __init__(self, message: str = UNREACHABLE) -> None:
        self.message = message
        self.calls = 0

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def _fail(*_args: object, **_kwargs: object) -> Any:
            self.calls += 1
            raise GerritUnavailableError(self.message)

        return _fail


def _configure(repo: Path) -> None:
    git("config", "ger.webUrl", "https://g.example", cwd=repo)


@pytest.mark.parametrize(("main_fn", "argv"), [(log_main, []), (show_main, ["HEAD"])])
def test_overlay_commands_show_local_state_and_report_gerrit_once(
    main_fn: Callable[..., int], argv: list[str], stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(stack_repo)
    code, out, err = run_cli(stack_repo, main_fn, argv, monkeypatch, gerrit=_DownGerrit())

    assert code == ExitCode.GERRIT
    assert err.strip().splitlines() == [f"gerrit error: {UNREACHABLE}"]
    assert "not-pushed" not in out
    assert "Gerrit state unknown" in out


def test_log_asks_a_down_gerrit_once_not_per_change(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure(stack_repo)
    down = _DownGerrit()
    run_cli(stack_repo, log_main, [], monkeypatch, gerrit=down)
    assert down.calls == 1


def test_log_json_marks_every_change_unknown(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure(stack_repo)
    code, out, _err = run_cli(stack_repo, log_main, ["--json"], monkeypatch, gerrit=_DownGerrit())

    assert code == ExitCode.GERRIT
    statuses = {c["patchset_status"] for c in json_stdout(out)["commits"] if c["change_id"]}
    assert statuses == {"unknown"}


def test_edit_walk_refuses_to_call_unknown_state_nothing_to_do(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(stack_repo)
    code, _out, err = run_cli(stack_repo, edit_main, ["-n"], monkeypatch, gerrit=_DownGerrit())

    assert code == ExitCode.GERRIT
    assert err.strip().splitlines() == [f"gerrit error: {UNREACHABLE}"]


def test_push_preview_warns_once_and_still_lists_the_commits(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure(stack_repo)
    code, out, err = run_cli(stack_repo, push_main, ["--dry-run"], monkeypatch, gerrit=_DownGerrit())

    assert code == ExitCode.OK
    assert err.count(UNREACHABLE) == 1
    assert "About to push" in out + err


def test_show_change_number_with_rejected_credentials_is_not_not_found(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(stack_repo)
    rejected = "Gerrit at g.example rejected the credentials (HTTP 401)"
    code, _out, err = run_cli(stack_repo, show_main, ["change:801"], monkeypatch, gerrit=_DownGerrit(rejected))

    assert code == ExitCode.GERRIT
    assert "not found" not in err
    assert rejected in err


@pytest.mark.parametrize(
    ("raised", "message"),
    [
        (
            URLError(ConnectionRefusedError(111, "localized prose")),
            "Gerrit unreachable at g.example:8081 (connection refused)",
        ),
        (
            HTTPError("https://g.example:8081/a/changes/", 401, "Unauthorized", {}, None),  # type: ignore[arg-type]
            "Gerrit at g.example:8081 rejected the credentials (HTTP 401); check ger.https://g.example:8081.user "
            "and ger.https://g.example:8081.token, or run `ger setup`",
        ),
    ],
)
def test_http_rest_names_a_down_or_refusing_gerrit(
    raised: Exception, message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _urlopen(*_args: object, **_kwargs: object) -> Any:
        raise raised

    monkeypatch.setattr(http_rest, "urlopen", _urlopen)
    rest = HttpGerritRest("https://g.example:8081", auth=GerritAuth("u", "s"))
    with pytest.raises(GerritUnavailableError) as caught:
        rest.query_changes("status:open")
    assert str(caught.value) == message


def test_unresolvable_revision_reads_the_same_in_every_command(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare number is a git rev first, then a change number; every command says so the same way."""
    from gerrit_workflow_tools.cli.commands.edit import main_reword
    from gerrit_workflow_tools.cli.commands.fix import main as fix_main
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main
    from gerrit_workflow_tools.cli.commands.resolve import main as resolve_main
    from tests.change_store import ChangeStore

    _configure(stack_repo)
    expected = "error: cannot resolve '801': no commit by that name, and Gerrit has no such change"
    for main_fn, argv in (
        (show_main, ["801"]),
        (edit_main, ["801"]),
        (main_reword, ["801"]),
        (fix_main, ["801"]),
        (rebase_main, ["801"]),
        (resolve_main, ["801"]),
        (push_main, ["--dry-run", "801"]),
    ):
        code, _out, err = run_cli(stack_repo, main_fn, argv, monkeypatch, gerrit=ChangeStore({}))
        assert (code, err.strip()) == (ExitCode.NOT_FOUND, expected), main_fn.__module__
    # A revision range is git's alone: no change to fall back to, so the hint stays.
    code, _out, err = run_cli(stack_repo, log_main, ["801"], monkeypatch)
    hint = "error: cannot resolve '801': no commit by that name; did you mean change:801?"
    assert (code, err.strip()) == (ExitCode.NOT_FOUND, hint)


def test_a_change_id_lookalike_says_what_a_change_id_is(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure(stack_repo)
    code, _out, err = run_cli(stack_repo, show_main, ["Inotachangeid"], monkeypatch)
    assert code == ExitCode.NOT_FOUND
    assert "no Change-Id either (I plus 40 hex digits)" in err


def test_a_host_that_does_not_answer_is_said_so_with_the_wait_and_not_asked_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wait that runs out names how long it waited; the rest of the run does not wait again (ADR-0014)."""
    calls: list[str] = []

    def _silent(request: Any, **_kwargs: object) -> Any:
        calls.append(request.full_url)
        raise URLError(TimeoutError("timed out"))

    monkeypatch.setattr(http_rest, "urlopen", _silent)
    rest = HttpGerritRest("https://g.example:8081", auth=GerritAuth("u", "s"))
    for _ in range(3):
        with pytest.raises(GerritUnavailableError) as caught:
            rest.query_changes("status:open")
        assert str(caught.value) == "Gerrit unreachable at g.example:8081 (no answer in 0 s)"
        assert caught.value.reason == "no-answer"
    assert len(calls) == 1
    # The next run builds its own client, and asks again.
    with pytest.raises(GerritUnavailableError):
        HttpGerritRest("https://g.example:8081", auth=GerritAuth("u", "s")).query_changes("status:open")
    assert len(calls) == 2


def test_connecting_waits_at_most_the_connect_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """A request's long read timeout does not make connecting to a silent host wait as long."""
    from gerrit_workflow_tools.core import http_connect

    limits: list[float | None] = []

    def _race(_infos: object, limit: float | None, _source: object) -> Any:
        limits.append(limit)
        raise TimeoutError("timed out")

    monkeypatch.setattr(http_connect, "_race", _race)
    resolve = lambda *_a: [(2, 1, 6, "", ("10.255.255.1", 8081))]  # noqa: E731
    with pytest.raises(TimeoutError):
        http_connect.connect(("silent.example", 8081), 120, resolve=resolve)
    assert limits == [http_connect.CONNECT_TIMEOUT]


class _Gerrit:
    """``urlopen`` for a Gerrit that is away until :attr:`back` is set, then answers ``[]``."""

    def __init__(self) -> None:
        self.back = threading.Event()
        self.asked: list[str] = []

    def __call__(self, request: Any, **_kwargs: object) -> Any:
        self.asked.append(request.full_url)
        if not self.back.is_set():
            raise URLError(ConnectionRefusedError("refused"))
        return _Answer()


class _Answer(io.BytesIO):
    status = 200

    def __init__(self) -> None:
        super().__init__(b")]}'\n[]")


def test_a_gerrit_away_fails_other_clients_at_once_until_the_background_try_finds_it_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``ger serve``'s :class:`Reachability` outlives a run: the next request's client does not wait
    for a Gerrit that was away; tries in the background find it back and say so."""
    gerrit, came_back = _Gerrit(), threading.Event()
    monkeypatch.setattr(http_rest, "urlopen", gerrit)
    reachability = Reachability(on_back=came_back.set, delays=(0.01, 0.02))
    client = partial(HttpGerritRest, "https://g.example:8081", auth=GerritAuth("u", "s"), reachability=reachability)
    with pytest.raises(GerritUnavailableError):
        client().query_changes("status:open")
    with pytest.raises(GerritUnavailableError, match="connection refused"):
        client().query_changes("status:open")
    assert gerrit.asked[0].endswith("/a/changes/?q=status%3Aopen&n=25")
    assert all(url.endswith("/a/config/server/version") for url in gerrit.asked[1:]), "only the background asked again"
    gerrit.back.set()
    assert came_back.wait(5)
    assert client().query_changes("status:open") == []
    reachability.close()


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")  # the probe broken on purpose
def test_a_background_try_cut_off_midway_counts_as_an_answer_and_a_failing_one_keeps_trying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A probe whose answer is cut off (``IncompleteRead``) heard Gerrit; one that fails unexpectedly
    is followed by another, so the host is never left away with nobody asking."""
    tries: list[str] = []
    came_back = threading.Event()

    def _gerrit(request: Any, **_kwargs: object) -> Any:
        tries.append(request.full_url)
        if len(tries) == 1:
            raise URLError(ConnectionRefusedError("refused"))
        if len(tries) == 2:
            raise RuntimeError("the probe broke")
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(http_rest, "urlopen", _gerrit)
    reachability = Reachability(on_back=came_back.set, delays=(0.01,))
    with pytest.raises(GerritUnavailableError):
        HttpGerritRest("https://g.example", auth=GerritAuth("u", "s"), reachability=reachability).get_account("self")
    assert came_back.wait(5)
    assert reachability.away("https://g.example") is None
    reachability.close()


def test_forgetting_a_gerrit_away_lets_the_next_request_ask_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """``refresh=1``: the request asks Gerrit itself, whatever was remembered."""
    gerrit = _Gerrit()
    monkeypatch.setattr(http_rest, "urlopen", gerrit)
    reachability = Reachability()
    client = partial(HttpGerritRest, "https://g.example:8081", auth=GerritAuth("u", "s"), reachability=reachability)
    with pytest.raises(GerritUnavailableError):
        client().query_changes("status:open")
    gerrit.back.set()
    with pytest.raises(GerritUnavailableError):
        client().query_changes("status:open")
    assert len(gerrit.asked) == 1, "no background tries without on_back"
    reachability.forget()
    assert client().query_changes("status:open") == []


def test_ger_serve_remembers_a_gerrit_away_across_requests_and_says_when_it_is_back(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first request waits for Gerrit; the next ones answer from git at once, until the
    background try finds Gerrit back and clients are told to look again (``/activity``)."""
    _configure(stack_repo)
    git("config", "ger.https://g.example.user", "u", cwd=stack_repo)
    git("config", "ger.https://g.example.token", "s", cwd=stack_repo)
    gerrit = _Gerrit()
    monkeypatch.setattr(http_rest, "urlopen", gerrit)
    monkeypatch.setattr(http_rest, "PROBE_DELAYS", (0.05,))
    api = GerApi(stack_repo)
    stack = f"{PREFIX}/stack"
    first = api.handle("GET", stack)
    assert first["gerrit_unavailable"]["reason"] == "unreachable"
    asked = len(_requests(gerrit))
    assert api.handle("GET", stack)["gerrit_unavailable"] == first["gerrit_unavailable"]
    assert len(_requests(gerrit)) == asked, "the second request did not ask Gerrit"

    def activity(query: dict[str, list[str]] | None = None) -> dict[str, Any]:
        answer = api.handle_unlocked("GET", f"{PREFIX}/activity", query)
        assert answer is not None
        return answer

    seen = activity()
    assert seen["gerrit_away"] is True, "a client keeps listening"
    gerrit.back.set()
    back = activity({"since": [str(seen["activity"])], "wait": ["5"]})
    assert (back["activity"] != seen["activity"], back["gerrit_away"]) == (True, False), "and is told to look again"
    api.handle("GET", stack)
    assert len(_requests(gerrit)) > asked, "and the next request asks Gerrit"
    api.reachability.close()


def _requests(gerrit: _Gerrit) -> list[str]:
    """What requests asked, without the background tries."""
    return [url for url in gerrit.asked if not url.endswith("/config/server/version")]
