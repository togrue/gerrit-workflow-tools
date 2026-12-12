"""Call-budget tests: git subprocesses and Gerrit REST must stay O(1)/O(chunks), not O(N).

Protects the cache-first / batch-overlay principle in
``docu/adr/0013-gerrit-is-asked-lightly-and-only-for-what-moved.md``.
Counts are calibrated on ``stack_repo`` (and a larger synthetic stack for scaling).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from gerrit_workflow_tools.cli.commands.edit import main as edit_main
from gerrit_workflow_tools.cli.commands.fix import main as fix_main
from gerrit_workflow_tools.cli.commands.log import main as log_main
from gerrit_workflow_tools.cli.commands.resolve import main as resolve_main
from gerrit_workflow_tools.cli.commands.show import main as show_main
from gerrit_workflow_tools.core.gerrit.rest import LIGHT_QUERY_OPTIONS, LOG_QUERY_OPTIONS
from gerrit_workflow_tools.core.git.run import _run_git, git, git_out
from gerrit_workflow_tools.core.rewrite.rebase_state import rebase_in_progress
from gerrit_workflow_tools.server.api import GerApi
from tests.change_store import ChangeStore, RecordedCall
from tests.cli_gerrit_mocks import at_older_patchsets, build_details_by_change_id, stack_rows_mb_to_head
from tests.conftest import run_cli
from tests.fixtures import configure_gerrit_target
from tests.test_serve import _gerrit, _get


# Ceilings calibrated on cold ``ger log`` / ``ger show`` / ``ger resolve`` (Aug 2026);
# ``ger fix`` and ``ger edit`` are exact.
# Leave modest headroom for small refactors; fail hard on O(N) storms.
_LOG_GIT_BUDGET = 6
_SHOW_GIT_BUDGET = 9  # the shown commit is read once: resolution hands its row on
_RESOLVE_GIT_BUDGET = 10
# One request of the editor's poll (`ger serve`: /overview, /stack), calibrated Nov 2026 at 6 each.
_POLL_GIT_BUDGET = 8


def _git_subcommand_counts(run: MagicMock) -> dict[str, int]:
    counts: dict[str, int] = {}
    for call in run.call_args_list:
        git_args = call.args  # what follows ``git``: the seam is handed no program name
        if not git_args:
            continue
        if git_args[0] == "remote" and len(git_args) >= 2 and git_args[1] == "get-url":
            key = "remote get-url"
        elif git_args[0] == "branch" and "--show-current" in git_args:
            key = "branch --show-current"
        elif git_args[0] == "rev-parse" and "--show-toplevel" in git_args:
            key = "rev-parse --show-toplevel"
        else:
            key = git_args[0]
        counts[key] = counts.get(key, 0) + 1
    return counts


def _assert_log_git_budget(run: MagicMock) -> None:
    counts = _git_subcommand_counts(run)
    assert run.call_count <= _LOG_GIT_BUDGET, (
        f"git subprocesses={run.call_count} budget={_LOG_GIT_BUDGET}; counts={counts}; "
        f"args={[c.args[:5] for c in run.call_args_list]}"
    )
    assert counts.get("remote get-url", 0) == 0, counts
    assert counts.get("branch --show-current", 0) == 0, counts
    assert counts.get("rev-parse --show-toplevel", 0) <= 1, counts


def _configure_web(repo: Path) -> None:
    git("config", "ger.webUrl", "https://g.example", cwd=repo)


@contextmanager
def _count_git() -> Iterator[MagicMock]:
    """Wrap the git subprocess seam for the duration of one CLI invocation."""
    with patch("gerrit_workflow_tools.core.git.run._run_git", wraps=_run_git) as run:
        yield run


def _make_linear_stack(root: Path, n: int) -> Path:
    """``main`` + ``feature`` with *n* Change-Id commits (oldest → newest)."""
    root.mkdir(parents=True, exist_ok=True)
    repo = root / "repo"
    repo.mkdir()
    git("init", "-b", "main", cwd=repo)
    (repo / "f.txt").write_text("base\n", encoding="utf-8")
    git("add", "f.txt", cwd=repo)
    git("commit", "-m", "base\n\nChange-Id: I0000000000000000000000000000000000000000", cwd=repo)
    git("checkout", "-b", "feature", cwd=repo)
    for i in range(1, n + 1):
        (repo / "f.txt").write_text(f"c{i}\n", encoding="utf-8")
        git("add", "f.txt", cwd=repo)
        git("commit", "-m", f"commit {i}\n\nChange-Id: I{i:040d}", cwd=repo)
    git("remote", "add", "origin", repo.as_uri(), cwd=repo)
    git("update-ref", "refs/remotes/origin/main", "main", cwd=repo)
    configure_gerrit_target(repo, "main")
    git("config", "ger.project", "testproj", cwd=repo, check=False)
    _configure_web(repo)
    return repo


def test_log_call_budget_on_stack_repo(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cold ``ger log``: one project-scoped batch query, no bare change:I, ≪ N git calls."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    assert len(rows) >= 3
    store = ChangeStore(build_details_by_change_id(rows))

    with _count_git() as run:
        code, _out, err = run_cli(web_stack_repo, log_main, ["--color=never"], monkeypatch, gerrit=store)

    assert code in (0, 1), err
    assert len(store.queries()) == 1, store.queries()
    assert all("project:" in q for q in store.queries()), store.queries()
    assert not any(q.startswith("change:") for q in store.queries()), store.queries()
    assert store.calls_to("list_change_reviewers") == [], "reviewers already on ChangeInfo"
    assert store.calls_to("get_change") == []
    _assert_log_git_budget(run)


def test_log_git_and_rest_do_not_scale_with_stack_size(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Doubling the stack must not double git or REST round-trips."""
    counts: list[tuple[int, int, int]] = []
    for n in (5, 20):
        # Both stacks share Change-Ids and the web base, so a shared cache would hand the
        # second run the first run's rows. Those name the first repo's commits, which differ
        # whenever the two stacks were committed in different seconds: ger log then checks
        # each one locally. Each run gets a cold cache of its own.
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / f"cache{n}"))
        repo = _make_linear_stack(tmp_path / f"n{n}", n)
        rows = stack_rows_mb_to_head(repo)
        assert len(rows) == n
        store = ChangeStore(build_details_by_change_id(rows))
        with _count_git() as run:
            code, _out, err = run_cli(repo, log_main, ["--color=never"], monkeypatch, gerrit=store)
        assert code in (0, 1), err
        counts.append((n, run.call_count, len(store.calls)))
        assert len(store.queries()) == 1
        assert not any(q.startswith("change:") for q in store.queries())

    (_n_small, git_small, rest_small), (_n_large, git_large, rest_large) = counts
    assert git_large <= git_small + 2, f"git scaled with N: {counts}"
    assert rest_large == rest_small == 1, f"REST scaled with N: {counts}"
    _assert_log_git_budget(run)


def test_log_ahead_of_gerrit_does_not_scale_with_stack_size(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every commit rebased past its patch set: whether its code is the same is asked in one batch
    (three calls), and whether Gerrit's patch set is in its history in another (three: ADR-0015)."""
    counts: list[int] = []
    for n in (5, 20):
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / f"cache{n}"))
        repo = _make_linear_stack(tmp_path / f"n{n}", n)
        store = ChangeStore(build_details_by_change_id(stack_rows_mb_to_head(repo)))
        git("rebase", "--force-rebase", "main", cwd=repo, env={"GIT_COMMITTER_DATE": "2001-01-01T00:00:00"})
        with _count_git() as run:
            code, out, err = run_cli(repo, log_main, ["--color=never"], monkeypatch, gerrit=store)
        assert code in (0, 1), err
        assert "commit 1" in out
        counts.append(run.call_count)
    assert counts[1] == counts[0] <= _LOG_GIT_BUDGET + 6, counts


def test_log_during_a_rebase_does_not_scale_with_stack_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stopped on a conflict at the first commit, the rest still to replay: one more ``git log`` for
    the todo and one ``git diff`` for the unmerged paths, however many commits it holds."""
    counts: list[int] = []
    for n in (5, 20):
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / f"cache{n}"))
        repo = _make_linear_stack(tmp_path / f"n{n}", n)
        store = ChangeStore(build_details_by_change_id(stack_rows_mb_to_head(repo)))
        git("checkout", "-q", "main", cwd=repo)
        (repo / "f.txt").write_text("upstream\n", encoding="utf-8")
        git("commit", "-q", "-am", "upstream", cwd=repo)
        git("update-ref", "refs/remotes/origin/main", "main", cwd=repo)
        git("checkout", "-q", "feature", cwd=repo)
        git("rebase", "-q", "origin/main", cwd=repo, check=False)
        with _count_git() as run:
            code, out, err = run_cli(repo, log_main, ["--color=never"], monkeypatch, gerrit=store)
        assert code in (0, 1), err
        assert f"commit {n}" in out and "stopped on a conflict" in err
        assert len(store.queries()) == 1
        counts.append(run.call_count)
    assert counts[1] == counts[0] <= _LOG_GIT_BUDGET + 2, counts


def _rev_parse_calls(run: MagicMock) -> list[tuple[str, ...]]:
    return [call.args for call in run.call_args_list if call.args[:1] == ("rev-parse",)]


def _all_merged(details: dict[str, dict[str, Any]], _repo: Path) -> dict[str, dict[str, Any]]:
    for detail in details.values():
        detail["status"] = "MERGED"
    return details


@pytest.mark.parametrize(
    ("argv", "gerrit_state"),
    [
        pytest.param([], None, id="pushed"),
        pytest.param(["-vv", "--show-change-id"], None, id="verbose"),
        pytest.param(["--json"], None, id="json"),
        pytest.param([], at_older_patchsets, id="ahead-of-gerrit"),
        pytest.param([], _all_merged, id="merged"),
        pytest.param(["main..feature"], None, id="explicit-range"),
        pytest.param(["--follow-merges"], None, id="follow-merges"),
    ],
)
def test_log_rev_parse_does_not_scale_with_stack_size(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    gerrit_state: Callable[[dict[str, dict[str, Any]], Path], dict[str, dict[str, Any]]] | None,
) -> None:
    """``ger log`` resolves its range and upstream with the same ``git rev-parse`` calls on any stack.

    Nothing about a commit is looked up with a ``rev-parse`` of its own: the stack's rows come
    from one ``git log``, and what the overlay asks about them is asked in batches.
    """
    rev_parses: list[list[tuple[str, ...]]] = []
    for n in (3, 12):
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / f"cache{n}"))
        repo = _make_linear_stack(tmp_path / f"n{n}", n)
        details = build_details_by_change_id(stack_rows_mb_to_head(repo))
        store = ChangeStore(gerrit_state(details, repo) if gerrit_state else details)
        with _count_git() as run:
            code, out, err = run_cli(repo, log_main, ["--color=never", *argv], monkeypatch, gerrit=store)
        assert code in (0, 1), err
        assert "commit 1" in out
        rev_parses.append(_rev_parse_calls(run))
    small, large = rev_parses
    assert len(large) == len(small) <= 2, rev_parses


def test_show_call_budget_on_head(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``ger show HEAD`` resolves one change — a handful of git + REST calls, not a stack storm."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    store = ChangeStore(
        build_details_by_change_id(rows),
        accounts={1000: {"_account_id": 1000, "username": "me", "name": "me"}},
        self_account_id=1000,
    )

    with _count_git() as run:
        code, _out, err = run_cli(web_stack_repo, show_main, ["HEAD", "--color=never"], monkeypatch, gerrit=store)

    assert code == 0, err
    # Resolution probe + detail query; no CI fetch without -v when Verified passes. Who you are is
    # asked once per user and host (the change has a reviewer, so whether it waits on you could
    # matter), then remembered: a second show does not ask it.
    assert len(store.calls_to("get_account")) == 1
    assert len(store.calls) <= 5, [c.method for c in store.calls]
    assert len(store.queries()) <= 2, store.queries()
    assert store.calls_to("list_change_reviewers") == []
    assert len(store.calls_to("get_change")) == 0
    assert run.call_count <= _SHOW_GIT_BUDGET, (
        f"git subprocesses={run.call_count} budget={_SHOW_GIT_BUDGET}; args={[c.args[:4] for c in run.call_args_list]}"
    )
    before = len(store.calls)
    code, _out, err = run_cli(web_stack_repo, show_main, ["HEAD", "--color=never"], monkeypatch, gerrit=store)
    assert code == 0, err
    assert [c.method for c in store.calls[before:] if c.method == "get_account"] == []
    # Your own change does not list you as a reviewer: the to-review query is not asked.
    assert not [q for q in store.queries() if "reviewer:self" in q]


def test_resolve_call_budget_for_change_id(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``ger resolve`` for one Change-Id: one query, O(1) git."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    cid = rows[0].change_id
    assert cid
    store = ChangeStore(build_details_by_change_id(rows))

    with _count_git() as run:
        code, _out, err = run_cli(web_stack_repo, resolve_main, [cid, "--json"], monkeypatch, gerrit=store)

    assert code == 0, err
    assert len(store.queries()) == 1
    assert len(store.calls) == 1
    assert run.call_count <= _RESOLVE_GIT_BUDGET, f"git subprocesses={run.call_count} budget={_RESOLVE_GIT_BUDGET}"


def test_no_request_asks_gerrit_for_the_diffstat(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every changes query says ``SKIP_DIFFSTAT``: nothing reads Gerrit's line counts.

    Without it Gerrit opens the commits of every row to count inserted and deleted lines.
    """
    from gerrit_workflow_tools.core.gerrit.rest import LOG_QUERY_OPTIONS

    _configure_web(stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    cid = rows[0].change_id
    assert cid
    store = ChangeStore(build_details_by_change_id(rows))

    for main, argv in ((log_main, ["--color=never"]), (show_main, ["HEAD", "--color=never"]), (resolve_main, [cid])):
        code, _out, err = run_cli(stack_repo, main, argv, monkeypatch, gerrit=store)
        assert code in (0, 1), err

    queries = store.calls_to("query_changes")
    assert len(queries) >= 3
    assert [q.args[0] for q in queries if "SKIP_DIFFSTAT" not in (q.kwargs.get("options") or [])] == []
    assert "SKIP_DIFFSTAT" in LOG_QUERY_OPTIONS  # what GET changes/<id> sends


# ``ger fix``, exactly: the config, the worktree (``rev-parse``), the index's tree (``write-tree``: it
# refuses unresolved conflicts, says whether anything is staged, and is the fixup the fold check
# replays), the upstream's tip, the stack's ``log`` (its rows carry trees and parents), one
# ``merge-tree --stdin`` for the whole fold check (git 2.49+; the fixup goes in as its trees, so no
# scratch commit), and ``git commit`` itself (its hooks run; its summary line is the closing line).
# The first run on a machine asks ``git version`` once more; ger keeps the answer.
def _fix_twice(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch, store: ChangeStore, target: str, *, git_calls: tuple[int, int]
) -> list[int]:
    """Run ``ger fix TARGET`` cold, then warm, in exactly *git_calls* git calls each; the Gerrit calls each run made."""
    made: list[int] = []
    for attempt, calls in zip(("cold", "warm"), git_calls, strict=True):
        (stack_repo / "a.txt").write_text(f"fix budget {attempt}\n", encoding="utf-8")
        git("add", "a.txt", cwd=stack_repo)
        before = len(store.calls)
        with _count_git() as run:
            code, _out, err = run_cli(stack_repo, fix_main, [target], monkeypatch, gerrit=store)
        assert code == 0, err
        assert run.call_count == calls, (
            f"{attempt}: git subprocesses={run.call_count} budget={calls}; "
            f"args={[c.args[:4] for c in run.call_args_list]}"
        )
        assert git_out("log", "-1", "--format=%s", cwd=stack_repo).startswith("fixup! ")
        made.append(len(store.calls) - before)
    return made


@pytest.mark.parametrize("by_change_id", [False, True], ids=["local-ref", "change-id"])
def test_fix_asks_gerrit_at_most_once_and_not_at_all_when_warm(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch, by_change_id: bool
) -> None:
    """``ger fix`` resolves on the local stack (ADR-0003); only whether Gerrit closed the change is asked.

    One request with a cold cache, none inside the trust window.
    """
    rows = stack_rows_mb_to_head(web_stack_repo)
    cid = rows[1].change_id
    assert cid
    store = ChangeStore(build_details_by_change_id(rows))

    # A full SHA and a Change-Id are both found among the stack's rows: neither is asked of git.
    made = _fix_twice(
        web_stack_repo,
        monkeypatch,
        store,
        cid if by_change_id else rows[1].sha,
        git_calls=(8, 7),  # cold: `git version` is asked once, then kept
    )

    assert made == [1, 0], store.calls
    assert [call.method for call in store.calls] == ["query_changes"]


# Exact git calls of ``ger edit`` on ``web_stack_repo`` (4 commits), the rebase itself included. Each
# one either reads what nothing in the run has read yet or changes the repository; pinned exactly so
# a reader that asks git again for what the run already knows shows up here. The attention cursor
# costs none: ger keeps it in a file of its own, not git config. A stack with a merge is rewritten
# from that merge up; which commits are merges, and the commit the rewrite starts from, come with the
# stack's rows (their parents), so neither costs a call. The checked-out branch's upstream is read
# from the config the run loaded: no ``show-ref`` and no ``@{upstream}``.
# Past the rebase, ger says where it stopped and what was staged there: one ``status`` (what is
# unmerged, staged and not) and the rebasing stack (its ``log``, and a ``log --no-walk`` of the
# stopped commit and the todo, which also names the commit in ``stopped at``). A reword rebases
# nothing: it recreates the commits above with ``commit-tree``, from the stack and the message the
# target was found with (here the message stays, so nothing is written).
_EDIT_GIT_CALLS = {
    "walk": 10,
    "rev": 11,
    "reword": 5,
    "next": 18,
    "next-after": 19,
}


@pytest.mark.parametrize(
    ("case", "argv"),
    [
        ("walk", []),
        ("rev", ["HEAD~1"]),
        ("reword", ["--reword", "HEAD~1"]),
        ("next", ["--next"]),
        ("next-after", ["--next", "HEAD~3"]),
    ],
)
def test_edit_git_calls(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch, case: str, argv: list[str]) -> None:
    """``ger edit`` asks git once for each thing it needs: the budget is exact, not a ceiling."""
    monkeypatch.setenv("GIT_EDITOR", "true")  # ``--reword`` keeps the message as it is
    rows = stack_rows_mb_to_head(web_stack_repo)
    store = ChangeStore(
        build_details_by_change_id(rows, per_index_overrides=[{"unresolved_comment_count": 1}] * len(rows))
    )

    with _count_git() as run:
        code, _out, err = run_cli(web_stack_repo, edit_main, argv, monkeypatch, gerrit=store)

    assert code == 0, err
    assert rebase_in_progress(web_stack_repo) is (case != "reword"), err
    assert run.call_count == _EDIT_GIT_CALLS[case], (
        f"git subprocesses={run.call_count} budget={_EDIT_GIT_CALLS[case]}; counts={_git_subcommand_counts(run)}; "
        f"args={[c.args[:4] for c in run.call_args_list]}"
    )


# ``ger show --next-attention AFTER`` (and ``ger sha``) reads the stack once, like ``ger edit -n AFTER``.
_SHOW_NEXT_AFTER_GIT_CALLS = 13


def test_show_next_attention_after_git_calls(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    store = ChangeStore(
        build_details_by_change_id(rows, per_index_overrides=[{"unresolved_comment_count": 1}] * len(rows))
    )

    with _count_git() as run:
        code, out, err = run_cli(
            web_stack_repo, show_main, ["--next-attention", "HEAD~3", "--color=never"], monkeypatch, gerrit=store
        )

    assert code == 0, err
    assert rows[1].sha[:7] in out
    assert run.call_count == _SHOW_NEXT_AFTER_GIT_CALLS, (
        f"git subprocesses={run.call_count}; counts={_git_subcommand_counts(run)}; "
        f"args={[c.args[:4] for c in run.call_args_list]}"
    )


def test_log_warm_second_run_zero_rest_calls(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Warm ``ger log`` inside the trust window makes no new Gerrit calls."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    store = ChangeStore(build_details_by_change_id(rows))

    with _count_git() as run:
        code, _out, err = run_cli(web_stack_repo, log_main, ["--color=never"], monkeypatch, gerrit=store)
    assert code in (0, 1), err
    after_first = len(store.calls)
    assert after_first >= 1, "cold run should populate cache via REST"

    with _count_git() as run:
        code, _out, err = run_cli(web_stack_repo, log_main, ["--color=never"], monkeypatch, gerrit=store)
    assert code in (0, 1), err
    assert len(store.calls) == after_first, (
        f"warm run added REST calls: {[c.method for c in store.calls[after_first:]]}"
    )
    _assert_log_git_budget(run)


def test_log_warm_second_run_no_reviewer_follow_ups(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Payloads with ``reviewers`` must not trigger ``list_change_reviewers`` on cold or warm run."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    store = ChangeStore(build_details_by_change_id(rows))

    code, _out, err = run_cli(web_stack_repo, log_main, ["--color=never"], monkeypatch, gerrit=store)
    assert code in (0, 1), err
    assert store.calls_to("list_change_reviewers") == []

    code, _out, err = run_cli(web_stack_repo, log_main, ["--color=never"], monkeypatch, gerrit=store)
    assert code in (0, 1), err
    assert store.calls_to("list_change_reviewers") == []


def test_log_after_the_trust_window_is_one_probe_and_then_nothing(
    stack_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Past the trust window an unchanged stack costs Gerrit one light query, naming the stack's changes.

    Never a query over the project (``since:``): on a busy project that returns everybody's
    changes in full to learn nothing the probe does not say (ADR-0013). The probe's answer
    is trusted for the next window like a fetch, so a second command right after asks nothing.
    """
    import gerrit_workflow_tools.core.gerrit.cache.store as cache_mod

    _configure_web(stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    details = build_details_by_change_id(rows)
    for idx, payload in enumerate(details.values()):
        payload["updated"] = f"2024-01-01 10:00:{idx:02d}.000000000"
    store = ChangeStore(details)

    clock = {"t": 1000}
    monkeypatch.setattr(cache_mod, "_now", lambda: clock["t"])

    def log_calls() -> list[RecordedCall]:
        before = len(store.calls)
        code, _out, err = run_cli(stack_repo, log_main, ["--color=never"], monkeypatch, gerrit=store)
        assert code in (0, 1), err
        return store.calls[before:]

    assert len(log_calls()) == 1

    clock["t"] = 1020
    (probe,) = log_calls()
    assert probe.method == "query_changes"
    assert "change:" in probe.args[0] and "since:" not in probe.args[0], probe.args[0]
    assert probe.kwargs.get("options") == ["SKIP_DIFFSTAT"], probe

    clock["t"] = 1029
    assert log_calls() == []


def test_show_asks_who_carries_the_change_id_once_and_needs_no_probe(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past the trust window ``ger show HEAD`` sends one changes query, and none when run again at once.

    The Change-Id lookup already says whether the cached change moved, so the stack's own
    probe is not sent after it; and its answer is kept for the trust window like a change.
    """
    import gerrit_workflow_tools.core.gerrit.cache.store as cache_mod

    _configure_web(stack_repo)
    details = build_details_by_change_id(stack_rows_mb_to_head(stack_repo))
    for idx, payload in enumerate(details.values()):
        payload["updated"] = f"2024-01-01 10:00:{idx:02d}.000000000"
    store = ChangeStore(details)
    clock = {"t": 1000}
    monkeypatch.setattr(cache_mod, "_now", lambda: clock["t"])

    def queries(main: object, argv: list[str]) -> list[RecordedCall]:
        before = len(store.calls)
        code, _out, err = run_cli(stack_repo, main, argv, monkeypatch, gerrit=store)  # type: ignore[arg-type]
        assert code in (0, 1), err
        return [call for call in store.calls[before:] if call.method == "query_changes"]

    queries(log_main, ["--color=never"])

    clock["t"] = 1020
    # HEAD is judged within its stack, as ger log judges it: one light probe for the rest of the stack.
    lookup, stack = queries(show_main, ["HEAD", "--color=never"])
    assert lookup.args[0].startswith("change:I"), lookup.args[0]
    assert lookup.kwargs["options"] == list(LIGHT_QUERY_OPTIONS)  # the cached change is what it is held against
    assert stack.kwargs["options"] == list(LIGHT_QUERY_OPTIONS)

    clock["t"] = 1025
    assert queries(show_main, ["HEAD", "--color=never"]) == []
    assert queries(resolve_main, ["HEAD"]) == []

    clock["t"] = 1040
    assert len(queries(resolve_main, ["HEAD"])) == 1


def test_show_on_a_cold_cache_asks_for_the_change_once_in_full(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With nothing cached for the Change-Id, the lookup asks for the details too: no second query for that change.

    A light answer is only worth asking for when there is a cached row to hold it against. The rest
    of the stack, which HEAD is judged within (as ``ger log`` judges it), is one more query.
    """
    store = ChangeStore(build_details_by_change_id(stack_rows_mb_to_head(web_stack_repo)))

    code, _out, err = run_cli(web_stack_repo, show_main, ["HEAD", "--color=never"], monkeypatch, gerrit=store)

    assert code == 0, err
    lookup, stack = store.calls_to("query_changes")
    assert lookup.args[0].startswith("change:I"), lookup.args[0]
    assert lookup.kwargs["options"] == list(LOG_QUERY_OPTIONS)
    head = stack_rows_mb_to_head(web_stack_repo)[-1].change_id
    assert head and head not in stack.args[0], "HEAD's change is not asked for twice"
    assert store.calls_to("get_change") == []


# --- The editor's poll (`ger serve`) ---------------------------------------------------


def _poll(api: GerApi, store: ChangeStore, endpoint: str) -> tuple[int, list[RecordedCall]]:
    """One request of the editor's poll: its git subprocesses and what it asked Gerrit."""
    before = len(store.calls)
    with _count_git() as run:
        _get(api, endpoint)
    assert run.call_count <= _POLL_GIT_BUDGET, (
        f"{endpoint}: git subprocesses={run.call_count} budget={_POLL_GIT_BUDGET}; counts={_git_subcommand_counts(run)}"
    )
    return run.call_count, store.calls[before:]


def _light(calls: list[RecordedCall]) -> bool:
    return all(c.method == "query_changes" and c.kwargs.get("options") == ["SKIP_DIFFSTAT"] for c in calls)


def test_the_editor_poll_stays_within_its_git_budget_and_asks_gerrit_lightly(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each poll is /overview then /stack (docu/Server-load.md): a few git calls, and Gerrit only for listings.

    The local stack is read again on every request (ADR-0014), so the git count is the same
    cold, warm and past the trust window; the stack's changes are asked for once, and later
    only by the light probe that /overview sends past the trust window (ADR-0013).
    """
    import gerrit_workflow_tools.core.gerrit.cache.store as cache_mod

    clock = {"t": 1000}
    monkeypatch.setattr(cache_mod, "_now", lambda: clock["t"])
    store, _keys, _rows = _gerrit(stack_repo)
    api = GerApi(stack_repo, gerrit=store)

    _poll(api, store, "/overview")
    _git, stack_calls = _poll(api, store, "/stack")
    assert stack_calls == [], "/overview has just read the stack's changes"

    for now in (1001, 1200):  # inside the trust window, then past it
        clock["t"] = now
        _git, overview_calls = _poll(api, store, "/overview")
        # Probe, outgoing, to review, and to review with the unready: what the inbox heading counts as not ready.
        assert _light(overview_calls) and len(overview_calls) <= 4, overview_calls
        _git, stack_calls = _poll(api, store, "/stack")
        assert stack_calls == [], stack_calls


def test_the_editor_poll_does_not_scale_with_stack_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stack four times as long costs /stack the same git calls and one Gerrit request."""
    counts: list[tuple[int, int, int]] = []
    for n in (5, 20):
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / f"cache{n}"))
        repo = _make_linear_stack(tmp_path / f"n{n}", n)
        store = ChangeStore(build_details_by_change_id(stack_rows_mb_to_head(repo)))
        git_calls, rest_calls = _poll(GerApi(repo, gerrit=store), store, "/stack")
        counts.append((n, git_calls, len(rest_calls)))
    (_small, git_small, rest_small), (_large, git_large, rest_large) = counts
    assert git_large <= git_small, f"git scaled with N: {counts}"
    assert rest_large == rest_small == 1, f"REST scaled with N: {counts}"
