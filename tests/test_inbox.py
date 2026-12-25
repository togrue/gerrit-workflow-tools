# Spec: docu/spec/commands/inbox.md — to-review overview

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from gerrit_workflow_tools.cli.commands.inbox import main as inbox_main
from gerrit_workflow_tools.cli.common import ExitCode
from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.gerrit.rest import LIGHT_QUERY_OPTIONS, LOG_QUERY_OPTIONS
from gerrit_workflow_tools.core.gerrit.service import GerritService
from gerrit_workflow_tools.core.git.run import git
from gerrit_workflow_tools.core.review.inbox import (
    DEFAULT_OUTGOING_QUERY,
    DEFAULT_TO_REVIEW_QUERY,
    build_to_review_query,
    project_scope,
)
from gerrit_workflow_tools.core.run_context import RunContext
from gerrit_workflow_tools.render.style import (
    ANSI_BOLD,
    ANSI_CYAN,
    ANSI_DIM,
    ANSI_RED,
    ANSI_RESET,
    ANSI_YELLOW,
    GERRIT_LINK_LABEL,
    strip_ansi,
)
from tests.change_store import ChangeStore
from tests.conftest import json_stdout, run_cli


SELF = 1000
TO_REVIEW_QUERY = f"{DEFAULT_TO_REVIEW_QUERY} label:Verified+1"


def _change(
    *,
    number: int,
    sha: str,
    parent: str | None,
    subject: str,
    owner: str = "alice",
    updated: str,
    attention_since: str | None = None,
    verified: int = 1,
    comments: int = 0,
    cr: int = 0,
) -> dict[str, Any]:
    change_id = "I" + f"{number:040x}"[-40:]
    payload: dict[str, Any] = {
        "id": f"myproject~main~{change_id}",
        "change_id": change_id,
        "project": "myproject",
        "branch": "main",
        "_number": number,
        "status": "NEW",
        "subject": subject,
        "owner": {"name": owner, "email": f"{owner}@example.com", "_account_id": 2},
        "current_revision": sha,
        "updated": updated,
        "created": updated,
        "unresolved_comment_count": comments,
        "revisions": {
            sha: {
                "_number": 1,
                "created": updated,
                "commit": {"parents": [{"commit": parent}] if parent else [], "subject": subject},
            }
        },
        "labels": {
            "Verified": {"value": verified, "all": [{"value": verified}]},
            "Code-Review": {"value": cr, "all": [{"value": cr}]},
        },
    }
    if attention_since is not None:
        payload["attention_set"] = {
            str(SELF): {
                "account": {"_account_id": SELF, "name": "me"},
                "last_update": attention_since,
            }
        }
    return payload


def _store(*rows: dict[str, Any], stub: list[dict[str, Any]] | None = None) -> ChangeStore:
    store = ChangeStore(
        {str(row["id"]): row for row in rows},
        web_base="https://gerrit.example.com",
        accounts={SELF: {"_account_id": SELF, "username": "me", "name": "me"}},
        self_account_id=SELF,
    )
    store.stub_query(TO_REVIEW_QUERY, stub if stub is not None else list(rows))
    store.stub_query(DEFAULT_OUTGOING_QUERY, [])
    return store


def test_empty_inbox_is_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store()
    store.stub_query(TO_REVIEW_QUERY, [])
    code, out, err = run_cli(tmp_path, inbox_main, ["--color=never"], monkeypatch, gerrit=store)
    assert code == int(ExitCode.OK), err
    assert "━━ To review\n(nothing to review)" in out


def test_to_review_shows_unreviewed_age_activity_and_top_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _change(
        number=4317,
        sha="aaa",
        parent="origin",
        subject="feat: config plumbing",
        updated="2026-08-17 12:00:00.000000000",
        attention_since="2026-08-15 12:00:00.000000000",
    )
    top = _change(
        number=4321,
        sha="bbb",
        parent="aaa",
        subject="feat: rate limiter",
        updated="2026-08-18 08:00:00.000000000",
        attention_since="2026-08-15 12:00:00.000000000",
    )
    code, out, err = run_cli(
        tmp_path,
        inbox_main,
        ["--color=never"],
        monkeypatch,
        gerrit=_store(base, top),
    )
    assert code == int(ExitCode.OK), err
    assert "━━ To review  1 chain" in out
    [row] = [line for line in out.splitlines() if line.startswith("  c4321")]
    # The row is the entry point and the progress, never a subject: the tree below names the changes.
    assert re.fullmatch(r"  c4321  \[\.{10}\] 0/2  alice  waiting \d+d", row), row
    assert "    ├ . c4317  feat: config plumbing\n    └ . c4321  feat: rate limiter\n" in out
    assert "https://gerrit.example.com/c/myproject/+/4321" in out


def test_json_contract_includes_ages_and_top_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    top = _change(
        number=4400,
        sha="ccc",
        parent="origin",
        subject="fix: retry backoff",
        owner="bob",
        updated="2026-08-18 08:00:00.000000000",
        attention_since="2026-08-17 12:00:00.000000000",
        comments=2,
    )
    code, out, err = run_cli(tmp_path, inbox_main, ["--json"], monkeypatch, gerrit=_store(top))
    assert code == int(ExitCode.OK), err
    data = json_stdout(out)
    assert data["host"] == "gerrit.example.com"
    assert data["sections"][0]["name"] == "to-review"
    chain = data["sections"][0]["chains"][0]
    assert chain["top"]["number"] == 4400
    assert chain["top"]["url"] == "https://gerrit.example.com/c/myproject/+/4400"
    assert chain["unreviewed_age_seconds"] > 0
    assert chain["wait_age_seconds"] >= 0
    assert chain["last_activity"]
    assert "unresolved-comments" in chain["attention_reasons"]
    assert data["sections"][0]["summary"]["chains"] == 1


def test_follow_up_commit_query_fills_chain_parent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = _change(
        number=1,
        sha="aaa",
        parent="origin",
        subject="base",
        owner="bob",
        updated="2026-08-10 12:00:00.000000000",
        attention_since="2026-08-12 12:00:00.000000000",
    )
    child = _change(
        number=2,
        sha="bbb",
        parent="aaa",
        subject="tip",
        updated="2026-08-18 08:00:00.000000000",
        attention_since="2026-08-17 12:00:00.000000000",
    )
    store = _store(parent, child, stub=[child])
    service = RunContext.open(tmp_path, gerrit=store, settings=Settings.from_map({})).gerrit
    chains = service.fetch_review_chains(TO_REVIEW_QUERY)
    assert len(chains) == 1
    assert chains[0].depth == 2
    assert [member.number for member in chains[0].members] == [1, 2]
    commit_queries = [query for query in store.queries() if "commit:" in query]
    assert commit_queries
    assert any("commit:aaa" in query for query in commit_queries)


def test_follow_up_commit_query_is_light_only_once_the_parent_is_cached(tmp_path: Path) -> None:
    """The first follow-up asks for the parent in full (nothing to hold a light answer against); the next, lightly."""
    parent = _change(
        number=1, sha="aaa", parent="origin", subject="base", owner="bob", updated="2026-08-10 12:00:00.000000000"
    )
    child = _change(number=2, sha="bbb", parent="aaa", subject="tip", updated="2026-08-18 08:00:00.000000000")
    store = _store(parent, child, stub=[child])
    service = RunContext.open(tmp_path, gerrit=store, settings=Settings.from_map({})).gerrit

    def commit_query_options() -> list[list[str]]:
        before = len(store.calls)
        assert [member.number for member in service.fetch_review_chains(TO_REVIEW_QUERY)[0].members] == [1, 2]
        return [call.kwargs["options"] for call in store.calls[before:] if "commit:" in str(call.args[0])]

    assert commit_query_options() == [list(LOG_QUERY_OPTIONS)]
    assert commit_query_options() == [list(LIGHT_QUERY_OPTIONS)]


def test_does_not_resolve_stack_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Inbox runs outside a clone: no remotes, no triplets, no stack context."""
    top = _change(
        number=9,
        sha="zzz",
        parent="origin",
        subject="outside a repo",
        updated="2026-08-18 08:00:00.000000000",
        attention_since="2026-08-17 12:00:00.000000000",
    )
    code, out, err = run_cli(tmp_path, inbox_main, ["--json"], monkeypatch, gerrit=_store(top))
    assert code == int(ExitCode.OK), err
    assert json_stdout(out)["sections"][0]["chains"][0]["top"]["number"] == 9


def test_build_to_review_query_folds_verified_and_projects() -> None:
    default = Settings.from_map({})
    assert build_to_review_query(default, projects=[], include_unready=False) == TO_REVIEW_QUERY
    with_project = build_to_review_query(default, projects=["foo"], include_unready=False)
    assert with_project.endswith("project:foo")
    custom = Settings.from_map({"ger.inboxToReviewQuery": "reviewer:self is:open"})
    assert build_to_review_query(custom, projects=[], include_unready=False) == "reviewer:self is:open"


def test_indents_members_with_attention(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = _change(
        number=4376,
        sha="aaa",
        parent="origin",
        subject="build failed",
        updated="2026-08-12 12:00:00.000000000",
        attention_since="2026-08-12 12:00:00.000000000",
        verified=-1,
    )
    top = _change(
        number=4380,
        sha="bbb",
        parent="aaa",
        subject="refactor: split scheduler",
        owner="carol",
        updated="2026-08-12 12:00:00.000000000",
        attention_since="2026-08-12 12:00:00.000000000",
        verified=-1,
    )
    code, out, err = run_cli(
        tmp_path,
        inbox_main,
        ["--color=never"],
        monkeypatch,
        gerrit=_store(base, top),
    )
    assert code == int(ExitCode.OK), err
    assert "├ ! c4376  build failed               build failed" in out
    assert "└ ! c4380  refactor: split scheduler  build failed" in out


def _painted(code: str, text: str) -> str:
    return f"{code}{text}{ANSI_RESET}"


def test_inbox_colorizes_identity_status_wait_and_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Relative to now: the two ages must read differently whatever the day ("waiting 2d, active 1h");
    # fixed dates read the same once both round to one age, and "active" is then left out.
    gerrit_time = lambda ago: (datetime.now(timezone.utc) - ago).strftime("%Y-%m-%d %H:%M:%S.000000000")  # noqa: E731
    top = _change(
        number=4400,
        sha="ccc",
        parent="origin",
        subject="fix: retry backoff",
        owner="bob",
        updated=gerrit_time(timedelta(hours=1)),
        attention_since=gerrit_time(timedelta(days=2)),
        comments=2,
        cr=1,
    )
    code, out, err = run_cli(
        tmp_path,
        inbox_main,
        ["--color", "always"],
        monkeypatch,
        gerrit=_store(top),
    )
    assert code == int(ExitCode.OK), err
    assert _painted(f"{ANSI_BOLD}{ANSI_CYAN}", "━━ To review") in out
    assert _painted(ANSI_CYAN, "c4400") in out
    assert _painted(ANSI_YELLOW, "█" * 10) in out  # unresolved comments: the whole bar
    assert _painted(ANSI_DIM, "0/1") in out
    assert _painted(ANSI_DIM, "waiting") in out
    assert _painted(ANSI_DIM, "bob") in out
    assert _painted(ANSI_DIM, "https://gerrit.example.com/c/myproject/+/4400") in out
    assert _painted(ANSI_YELLOW, "●") in out
    assert _painted(ANSI_YELLOW, "2 unresolved comments") in out
    assert "\x1b[" not in strip_ansi(out)


def test_inbox_colorizes_attention_notes_like_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _change(
        number=4376,
        sha="aaa",
        parent="origin",
        subject="build failed",
        updated="2026-08-12 12:00:00.000000000",
        attention_since="2026-08-12 12:00:00.000000000",
        verified=-1,
    )
    top = _change(
        number=4380,
        sha="bbb",
        parent="aaa",
        subject="refactor: split scheduler",
        owner="carol",
        updated="2026-08-12 12:00:00.000000000",
        attention_since="2026-08-12 12:00:00.000000000",
        verified=-1,
    )
    code, out, err = run_cli(
        tmp_path,
        inbox_main,
        ["--color", "always"],
        monkeypatch,
        gerrit=_store(base, top),
    )
    assert code == int(ExitCode.OK), err
    assert _painted(ANSI_RED, "█" * 10) in out
    assert _painted(ANSI_RED, "●") in out
    assert _painted(ANSI_RED, "build failed") in out
    assert "\x1b[" not in strip_ansi(out)


def test_inbox_hyperlinks_make_the_change_number_the_link(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    top = _change(
        number=4321,
        sha="bbb",
        parent="origin",
        subject="feat: rate limiter",
        updated="2026-08-18 08:00:00.000000000",
        attention_since="2026-08-15 12:00:00.000000000",
    )
    code, out, err = run_cli(
        tmp_path,
        inbox_main,
        ["--hyperlinks", "always", "--color=never"],
        monkeypatch,
        gerrit=_store(top),
    )
    assert code == int(ExitCode.OK), err
    assert "\x1b]8;;https://gerrit.example.com/c/myproject/+/4321\x1b\\c4321\x1b]8;;" in out
    visible = strip_ansi(out)
    assert GERRIT_LINK_LABEL not in visible  # the row's c4321 opens the change: no URL line below it
    assert "https://gerrit.example.com" not in visible


def test_inbox_hyperlinks_never_keeps_raw_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    top = _change(
        number=4321,
        sha="bbb",
        parent="origin",
        subject="feat: rate limiter",
        updated="2026-08-18 08:00:00.000000000",
        attention_since="2026-08-15 12:00:00.000000000",
    )
    code, out, err = run_cli(
        tmp_path,
        inbox_main,
        ["--hyperlinks", "never", "--color=never"],
        monkeypatch,
        gerrit=_store(top),
    )
    assert code == int(ExitCode.OK), err
    assert "\x1b]8;" not in out
    assert "https://gerrit.example.com/c/myproject/+/4321" in out
    assert GERRIT_LINK_LABEL not in out


def test_inbox_json_keeps_raw_url_with_hyperlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    top = _change(
        number=4321,
        sha="bbb",
        parent="origin",
        subject="feat: rate limiter",
        updated="2026-08-18 08:00:00.000000000",
        attention_since="2026-08-15 12:00:00.000000000",
    )
    code, out, err = run_cli(
        tmp_path,
        inbox_main,
        ["--json", "--hyperlinks", "always"],
        monkeypatch,
        gerrit=_store(top),
    )
    assert code == int(ExitCode.OK), err
    data = json_stdout(out)
    assert data["sections"][0]["chains"][0]["top"]["url"] == ("https://gerrit.example.com/c/myproject/+/4321")
    assert GERRIT_LINK_LABEL not in out
    assert "\x1b]8;" not in out


@pytest.mark.parametrize("limit", ["0", "-2"])
def test_inbox_rejects_a_non_positive_limit(limit: str, stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, _out, err = run_cli(stack_repo, inbox_main, ["--limit", limit], monkeypatch, catch_sys_exit=True)
    assert code == ExitCode.USAGE
    assert "--limit" in err


# --- What a listing costs Gerrit (ADR-0013) ----------------------------------------------


def _listing_calls(service: GerritService, store: ChangeStore) -> list[tuple[str, Any]]:
    """Fetch the to-review chains once; the Gerrit calls that took, as ``(method, query or argument)``."""
    before = len(store.calls)
    service.fetch_review_chains(TO_REVIEW_QUERY)
    return [(call.method, call.args[0] if call.args else None) for call in store.calls[before:]]


def _waiting(number: int, sha: str, parent: str) -> dict[str, Any]:
    return _change(
        number=number,
        sha=sha,
        parent=parent,
        subject=f"change {number}",
        updated="2026-08-18 08:00:00.000000000",
        attention_since="2026-08-17 12:00:00.000000000",
    )


def test_a_listing_asked_again_is_one_light_query(tmp_path: Path) -> None:
    """Polled while nothing happens: Gerrit says what matches, the details come from the cache.

    Not asked again: who you are, and the commit the chain sits on (history, never a change).
    """
    store = _store(_waiting(1, "aaa", "history"), _waiting(2, "bbb", "aaa"))
    service = RunContext.open(tmp_path, gerrit=store, settings=Settings.from_map({})).gerrit
    first = _listing_calls(service, store)
    assert ("get_account", "self") in first
    assert any(method == "query_changes" and "commit:history" in query for method, query in first)

    assert _listing_calls(service, store) == [("query_changes", TO_REVIEW_QUERY)]
    assert store.calls[-1].kwargs["options"] == ["SKIP_DIFFSTAT"]
    assert [member.number for member in service.fetch_review_chains(TO_REVIEW_QUERY)[0].members] == [1, 2]


def test_a_listing_fetches_details_only_for_the_change_that_moved(tmp_path: Path) -> None:
    one, two = _waiting(1, "aaa", "history"), _waiting(2, "bbb", "aaa")
    store = _store(one, two)
    service = RunContext.open(tmp_path, gerrit=store, settings=Settings.from_map({})).gerrit
    _listing_calls(service, store)

    moved = dict(two, updated="2026-08-18 09:00:00.000000000", subject="change 2, reworded")
    store.add_change(moved)
    store.stub_query(TO_REVIEW_QUERY, [one, moved])
    assert _listing_calls(service, store) == [("query_changes", TO_REVIEW_QUERY), ("query_changes", "change:2")]
    assert service.fetch_review_chains(TO_REVIEW_QUERY)[0].top.subject == "change 2, reworded"


def test_an_open_parent_outside_the_listing_is_asked_about_every_time(tmp_path: Path) -> None:
    """It is someone's open change: it can get a new patchset, so only history is remembered as settled."""
    parent, child = _waiting(1, "aaa", "history"), _waiting(2, "bbb", "aaa")
    store = _store(parent, child, stub=[child])
    service = RunContext.open(tmp_path, gerrit=store, settings=Settings.from_map({})).gerrit
    _listing_calls(service, store)
    again = _listing_calls(service, store)
    assert again == [("query_changes", TO_REVIEW_QUERY), ("query_changes", "commit:aaa")]


def test_refresh_asks_for_everything_again(tmp_path: Path) -> None:
    store = _store(_waiting(1, "aaa", "history"))
    settings = Settings.from_map({})
    _listing_calls(RunContext.open(tmp_path, gerrit=store, settings=settings).gerrit, store)
    fresh = _listing_calls(RunContext.open(tmp_path, gerrit=store, settings=settings, refresh=True).gerrit, store)
    # The listing, its details, who you are, and the commit below the chain.
    assert sorted(method for method, _ in fresh) == ["get_account", "query_changes", "query_changes", "query_changes"]


def test_what_a_chain_sits_on_is_remembered_by_how_final_it_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A merged change stays merged; a commit Gerrit shows no change for may be one you cannot see yet."""
    clock = {"t": 1_000_000}
    monkeypatch.setattr("gerrit_workflow_tools.core.gerrit.cache.store._now", lambda: clock["t"])
    merged = dict(_waiting(1, "aaa", "root"), status="MERGED")
    on_merged, on_unknown = _waiting(2, "bbb", "aaa"), _waiting(3, "ccc", "history")
    store = _store(merged, on_merged, on_unknown, stub=[on_merged, on_unknown])
    service = RunContext.open(tmp_path, gerrit=store, settings=Settings.from_map({})).gerrit

    def commits_asked() -> list[str]:
        return sorted(query for method, query in _listing_calls(service, store) if "commit:" in str(query))

    assert len(commits_asked()) == 1  # both parents, in one query
    assert commits_asked() == []
    clock["t"] += 16 * 60
    assert commits_asked() == ["commit:history"]
    clock["t"] += 8 * 24 * 60 * 60
    (both,) = commits_asked()
    assert "commit:aaa" in both and "commit:history" in both


def _in_clone(path: Path, project: str) -> Path:
    git("init", "-q", cwd=path)
    git("remote", "add", "origin", f"https://gerrit.example.com/{project}", cwd=path)
    return path


def test_scope_inside_a_clone_is_its_project(tmp_path: Path) -> None:
    clone = _in_clone(tmp_path, "myproject")
    settings = Settings.from_cwd(clone)
    assert project_scope(clone, settings) == ["myproject"]
    assert project_scope(clone, settings, all_projects=True) == []
    assert project_scope(clone, settings, projects=["other"]) == ["other"]


def test_scope_outside_a_clone_is_the_configured_projects(tmp_path: Path) -> None:
    assert project_scope(tmp_path, Settings.from_map({})) == []
    assert project_scope(tmp_path, Settings.from_map({"ger.inboxProjects": "a,b"})) == ["a", "b"]


def _mine(number: int, project: str) -> dict[str, Any]:
    row = _change(
        number=number,
        sha=f"m{number}",
        parent="origin",
        subject=f"mine in {project}",
        owner="me",
        updated="2026-08-18 08:00:00.000000000",
    )
    row.update(project=project, id=f"{project}~main~{row['change_id']}")
    return row


def test_inside_a_clone_both_sections_are_its_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clone = _in_clone(tmp_path, "myproject")
    theirs = _change(
        number=7,
        sha="ttt",
        parent="origin",
        subject="theirs",
        updated="2026-08-18 08:00:00.000000000",
        attention_since="2026-08-17 12:00:00.000000000",
    )
    store = _store(theirs, _mine(8, "myproject"))
    store.stub_query(f"{TO_REVIEW_QUERY} project:myproject", [theirs])
    store.stub_query(f"{DEFAULT_OUTGOING_QUERY} project:myproject", [_mine(8, "myproject")])
    code, out, err = run_cli(clone, inbox_main, ["--json"], monkeypatch, gerrit=store)
    assert code == int(ExitCode.OK), err
    data = json_stdout(out)
    assert data["projects"] == ["myproject"]
    to_review, outgoing = data["sections"]
    assert to_review["query"].endswith("project:myproject")
    assert [c["top"]["number"] for c in to_review["chains"]] == [7]
    assert outgoing["name"] == "outgoing"
    assert [c["top"]["number"] for c in outgoing["chains"]] == [8]


def test_all_drops_the_project_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clone = _in_clone(tmp_path, "myproject")
    store = _store(_mine(8, "myproject"), _mine(9, "elsewhere"), stub=[])
    store.stub_query(DEFAULT_OUTGOING_QUERY, [_mine(8, "myproject"), _mine(9, "elsewhere")])
    argv = ["--all", "--outgoing", "-v", "--color=never"]
    code, out, err = run_cli(clone, inbox_main, argv, monkeypatch, gerrit=store)
    assert code == int(ExitCode.OK), err
    assert "project: all projects" in out
    assert "━━ Outgoing  2 chains · 0 need you" in out
    assert "to review" not in out
    assert "mine in elsewhere" in out
    assert TO_REVIEW_QUERY not in store.queries()


def _outgoing_store(*mine: dict[str, Any]) -> ChangeStore:
    store = _store(*mine, stub=[])
    store.stub_query(DEFAULT_OUTGOING_QUERY, list(mine))
    return store


def test_the_overview_lists_only_the_chains_that_need_you(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A bare `ger inbox` counts your other chains; `--outgoing`, `--ai` and `--json` list them all."""
    failed = {**_mine(8, "p"), "subject": "failed one", "labels": {"Verified": {"value": -1, "all": [{"value": -1}]}}}
    store = _outgoing_store(failed, _mine(9, "p"), _mine(10, "p"))

    _code, out, _err = run_cli(tmp_path, inbox_main, ["--color=never"], monkeypatch, gerrit=store)
    assert "━━ Outgoing  3 chains · 1 needs you" in out
    assert "failed one" in out and "mine in p" not in out
    assert out.endswith("\n\n  2 more waiting on others (--outgoing)\n")

    for argv in (["--outgoing", "--color=never"], ["--ai"], ["--json"]):
        _code, out, _err = run_cli(tmp_path, inbox_main, argv, monkeypatch, gerrit=store)
        assert out.count("mine in p") >= 2 and "more waiting on others" not in out, argv


def test_the_overview_says_what_the_other_chains_wait_for(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A change you can submit, or left as WIP, does not wait on others."""
    submittable, wip = {**_mine(8, "p"), "submittable": True}, {**_mine(9, "p"), "work_in_progress": True}
    store = _outgoing_store(submittable, wip, _mine(10, "p"))
    _code, out, _err = run_cli(tmp_path, inbox_main, ["--color=never"], monkeypatch, gerrit=store)
    assert out.endswith("0 need you\n  3: 1 waiting on others, 1 submittable, 1 WIP (--outgoing)\n")


def test_the_overview_limit_caps_the_list_not_the_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _outgoing_store(*[_mine(n, "p") for n in (8, 9, 10)])
    _code, out, _err = run_cli(tmp_path, inbox_main, ["--limit", "1", "--color=never"], monkeypatch, gerrit=store)
    assert "3 waiting on others (--outgoing)" in out


def test_to_review_alone_does_not_ask_for_outgoing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(stub=[])
    code, out, err = run_cli(tmp_path, inbox_main, ["--to-review", "--color=never"], monkeypatch, gerrit=store)
    assert code == int(ExitCode.OK), err
    assert "━━ To review\n(nothing to review)" in out
    assert "outgoing" not in out
    assert TO_REVIEW_QUERY in store.queries()
    assert DEFAULT_OUTGOING_QUERY not in store.queries()


def test_all_and_project_do_not_combine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, _out, _err = run_cli(tmp_path, inbox_main, ["--all", "--project", "x"], monkeypatch, catch_sys_exit=True)
    assert code == int(ExitCode.USAGE)


def _ai_inbox() -> ChangeStore:
    """To review: a healthy chain of one, and carol's chain of two with failed CI and comments.

    Outgoing: one change of mine, with failed CI.
    """

    def change(number: int, sha: str, parent: str, subject: str, **fields: Any) -> dict[str, Any]:
        when = "2026-08-12 12:00:00.000000000"
        return _change(
            number=number, sha=sha, parent=parent, subject=subject, updated=when, attention_since=when, **fields
        )

    healthy = change(4321, "hhh", "origin", "feat: rate limiter", cr=1)
    base = change(4376, "aaa", "origin", "split part one", verified=-1)
    top = change(4380, "bbb", "aaa", "refactor: split scheduler", owner="carol", comments=2)
    mine = change(4410, "mmm", "origin", "feat: quota headers", owner="me", verified=-1)
    store = _store(healthy, base, top, mine, stub=[healthy, base, top])
    store.stub_query(DEFAULT_OUTGOING_QUERY, [mine])
    return store


def test_inbox_ai_is_one_plain_line_per_chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``--ai``: change numbers, not URLs; the human view's hint words; a fact only where it has a value."""
    code, out, err = run_cli(tmp_path, inbox_main, ["--ai", "--color", "always"], monkeypatch, gerrit=_ai_inbox())
    assert code == int(ExitCode.OK), err
    assert out == strip_ansi(out)  # --ai forces colour off, whatever --color says
    assert err == strip_ansi(err)
    lines = [re.sub(r"\b\d+[mhd]\b", "<age>", line) for line in out.splitlines()]
    assert lines[0] == "project: all projects"
    assert lines[1] == "to review: 2 chains, 3 changes"
    assert sorted(lines[2:4]) == [
        "change 4321 feat: rate limiter — by alice, waiting on you <age>, last activity <age>, V+1, CR+1",
        "change 4380 refactor: split scheduler — 2 changes, by carol, waiting on you <age>, "
        "last activity <age>, V-1, 4376: build failed, 4380: 2 unresolved comments",
    ]
    assert lines[4:] == [
        "outgoing: 1 chain, 1 change",
        "change 4410 feat: quota headers — last activity <age>, V-1, 4410: build failed",  # no owner, no wait on you
    ]
    for absent in ("http", "c4321", "CR0", "0 unresolved", "None", "#"):
        assert absent not in out


def test_inbox_ai_is_far_smaller_than_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _code, ai, _err = run_cli(tmp_path, inbox_main, ["--ai"], monkeypatch, gerrit=_ai_inbox())
    _code, as_json, _err = run_cli(tmp_path, inbox_main, ["--json"], monkeypatch, gerrit=_ai_inbox())
    assert len(ai) * 5 < len(as_json)


# --- Chain progress ------------------------------------------------------------------------


def _member(
    number: int, *, cr: int = 0, verified: int = 1, comments: int = 0, submittable: bool = False
) -> dict[str, Any]:
    row = _change(
        number=number,
        sha=f"s{number}",
        parent=f"s{number - 1}" if number > 4600 else "origin",
        subject=f"change {number}",
        updated="2026-08-18 08:00:00.000000000",
        attention_since="2026-08-17 08:00:00.000000000",
        verified=verified,
        comments=comments,
        cr=cr,
    )
    return {**row, "submittable": submittable}


def test_the_bar_is_greener_the_closer_the_chain_is_to_merged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Best first: submittable, Code-Review +1, unresolved comments, failed CI or a negative vote, no review yet.
    Each change has a share of ten cells; one in any state keeps a cell. Submittable wins over the rest."""
    rows = [
        _member(4600, cr=2, submittable=True),
        _member(4601, cr=2, submittable=True, verified=-1),  # Gerrit says submittable: through
        _member(4602, cr=1),
        _member(4603, cr=-1, comments=1),  # comments win over the negative vote
        _member(4604, verified=-1),
        _member(4605),
        _member(4606),
    ]
    code, out, err = run_cli(tmp_path, inbox_main, ["--color=never", "--no-url"], monkeypatch, gerrit=_store(*rows))
    assert code == int(ExitCode.OK), err
    [row] = [line for line in out.splitlines() if line.startswith("  c4606")]
    assert row.startswith("  c4606  [===++~!...] 2/7  alice  waiting ")
    marks = [line.split()[1] for line in out.splitlines() if line.startswith(("    ├", "    └"))]
    assert marks == ["=", "=", "+", "~", "!", ".", "."]
    # JSON carries it too, for `ger serve` and the VS Code extension: no client re-derives it.
    code, out, err = run_cli(tmp_path, inbox_main, ["--json"], monkeypatch, gerrit=_store(*rows))
    assert code == int(ExitCode.OK), err
    [section] = [s for s in json_stdout(out)["sections"] if s["chains"]]
    [chain] = section["chains"]
    assert chain["progress"] == {"submittable": 2, "approved": 1, "comments": 1, "blocked": 1, "unreviewed": 2}
    assert [m["progress"] for m in chain["members"]][:3] == ["submittable", "submittable", "approved"]
    assert [m["submittable"] for m in chain["members"]][:3] == [True, True, False]


def test_to_review_says_how_many_chains_it_leaves_out_as_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready = _change(number=4420, sha="r1", parent="origin", subject="ready", updated="2026-08-18 08:00:00.000000000")
    unready = _change(
        number=4421, sha="r2", parent="origin", subject="no CI yet", updated="2026-08-18 08:00:00.000000000"
    )
    store = _store(ready, unready, stub=[ready])
    store.stub_query(
        build_to_review_query(Settings.from_cwd(tmp_path), projects=[], include_unready=True), [ready, unready]
    )
    code, out, err = run_cli(tmp_path, inbox_main, ["--color=never"], monkeypatch, gerrit=store)
    assert code == int(ExitCode.OK), err
    assert "━━ To review  1 chain · 1 not ready (--unready shows it)" in out
    assert "no CI yet" not in out


def test_the_footer_names_the_command_that_starts_the_longest_waiting_chain_at_its_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = _change(number=4440, sha="b1", parent="origin", subject="base", updated="2026-08-18 08:00:00.000000000")
    top = _change(number=4441, sha="b2", parent="b1", subject="top", updated="2026-08-18 08:00:00.000000000")
    code, out, err = run_cli(tmp_path, inbox_main, ["--color=never"], monkeypatch, gerrit=_store(base, top))
    assert code == int(ExitCode.OK), err
    assert "next: ger review c4441 --bottom, then --next" in out


def test_a_change_holding_drafts_of_yours_says_so_with_one_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Drafts nobody sees until published: the member they are on says so (one has:draft query)."""
    base = _change(number=4450, sha="d1", parent="origin", subject="base", updated="2026-08-18 08:00:00.000000000")
    top = _change(number=4451, sha="d2", parent="d1", subject="top", updated="2026-08-18 08:00:00.000000000")
    store = _store(base, top)
    store.set_drafts(str(base["id"]), {"a.py": [{"id": "d", "line": 1, "message": "hm", "patch_set": 1}]})
    code, out, err = run_cli(tmp_path, inbox_main, ["--color=never"], monkeypatch, gerrit=store)
    assert code == int(ExitCode.OK), err
    [line] = [line for line in out.splitlines() if " c4450 " in line]
    assert line.endswith("drafts of yours"), line
    assert [q for q in store.queries() if "has:draft" in q] == ["has:draft"]
