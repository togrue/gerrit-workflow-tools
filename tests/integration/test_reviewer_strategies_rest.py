"""Integration: lazy / overwrite reviewer strategies apply via Gerrit REST after push."""

from __future__ import annotations

import secrets

import pytest

from gerrit_workflow_tools.cli.commands.push import main as ger_push_main
from gerrit_workflow_tools.core.git.run import git
from tests.conftest import run_cli
from tests.helpers import force_zero_change_trust_window
from tests.integration.gerrit_http import GerritHttpSession, quote_change_id
from tests.integration.integration_helpers import (
    add_change_reviewer,
    chain_commits_oldest_first,
    open_changes_on_branch,
    prepare_topic_repo,
    reviewer_slugs_from_reviewers_rest,
    reviewer_slugs_on_change,
)
from tests.integration.repo_builder import build_linear_chain


@pytest.fixture(autouse=True)
def _no_trust_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests change reviewers and votes outside ger between two pushes, inside the trust window."""
    force_zero_change_trust_window(monkeypatch)


def _change_number(row: dict[str, object]) -> str:
    """The change *row*'s number, as a REST path id.

    A bare Change-Id is ambiguous on the shared test Gerrit: the same Change-Id can be
    open on several topic branches, and Gerrit answers 404 "Multiple changes found".
    """
    number = row.get("_number")
    assert isinstance(number, int), f"missing _number in row: {row!r}"
    return str(number)


def _reviewer_slugs_re_fetched_from_gerrit(
    session: GerritHttpSession,
    project: str,
    topic: str,
) -> set[str]:
    """
    Re-query Gerrit after the push: compare change ``detail`` reviewers with
    ``GET changes/<id>/reviewers/`` so we assert on live server state, not CLI output.
    """

    rows = open_changes_on_branch(session, project, topic)
    assert rows, "expected an open change on topic branch"
    number = _change_number(rows[0])
    detail = session.get_json(f"changes/{number}/detail")
    assert isinstance(detail, dict)
    from_detail = set(reviewer_slugs_on_change(detail))
    from_rest = set(reviewer_slugs_from_reviewers_rest(session, number))
    assert from_detail == from_rest, f"detail.reviewers and GET /reviewers/ disagree: {from_detail!r} vs {from_rest!r}"
    return from_rest


def _revision_count_from_detail(detail: dict[str, object]) -> int:
    revisions = detail.get("revisions")
    if not isinstance(revisions, dict):
        return 0
    return len(revisions)


def _snapshot_revision_counts(
    session: GerritHttpSession,
    project: str,
    topic: str,
) -> dict[str, int]:
    rows = open_changes_on_branch(session, project, topic)
    out: dict[str, int] = {}
    for row in rows:
        cid = row.get("change_id") or row.get("id")
        assert cid, f"missing change id in row: {row!r}"
        detail = session.get_json(f"changes/{_change_number(row)}/detail")
        assert isinstance(detail, dict)
        out[str(cid)] = _revision_count_from_detail(detail)
    return out


def _assert_all_open_changes_reviewers(
    session: GerritHttpSession,
    project: str,
    topic: str,
    *,
    must_include: set[str],
    must_exclude: set[str] | None = None,
    expected_change_count: int | None = None,
) -> None:
    rows = open_changes_on_branch(session, project, topic)
    if expected_change_count is not None:
        assert len(rows) == expected_change_count, rows
    assert rows, "expected open changes on topic branch"

    for row in rows:
        cid = row.get("change_id") or row.get("id")
        assert cid, f"missing change id in row: {row!r}"
        cid_str = str(cid)
        number = _change_number(row)
        detail = session.get_json(f"changes/{number}/detail")
        assert isinstance(detail, dict)
        from_detail = set(reviewer_slugs_on_change(detail))
        from_rest = set(reviewer_slugs_from_reviewers_rest(session, number))
        assert from_detail == from_rest, (
            f"detail.reviewers and GET /reviewers/ disagree for {cid_str}: {from_detail!r} vs {from_rest!r}"
        )
        for reviewer in must_include:
            assert reviewer in from_rest, f"{reviewer!r} missing on change {cid_str}; got {sorted(from_rest)!r}"
        for reviewer in must_exclude or set():
            assert reviewer not in from_rest, f"{reviewer!r} unexpectedly present on change {cid_str}"


def test_lazy_reviewer_strategy_adds_via_rest(
    tmp_path,
    gerrit_integration_context,
    gerrit_admin_session: GerritHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = gerrit_integration_context
    topic = f"lz_{secrets.token_hex(4)}"
    repo = prepare_topic_repo(ctx, tmp_path, topic)
    build_linear_chain(repo, ["feat: lazy adds reviewers"])
    code, _out, err = run_cli(
        repo,
        ger_push_main,
        [
            "--yes",
            "--no-rebase-check",
            "--reviewer-strategy",
            "lazy",
            "--reviewers",
            ctx.admin_user,
        ],
        monkeypatch,
    )
    assert code == 0, err
    slugs = _reviewer_slugs_re_fetched_from_gerrit(gerrit_admin_session, ctx.project_verified, topic)
    assert ctx.admin_user in slugs


def test_lazy_reviewer_strategy_skips_when_reviewers_exist(
    tmp_path,
    gerrit_integration_context,
    gerrit_admin_session: GerritHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = gerrit_integration_context
    rev_alt = ctx.rev_alt_user
    topic = f"lz2_{secrets.token_hex(4)}"
    repo = prepare_topic_repo(ctx, tmp_path, topic)
    build_linear_chain(repo, ["feat: lazy skip"])
    code1, _o1, e1 = run_cli(
        repo,
        ger_push_main,
        [
            "--yes",
            "--no-rebase-check",
            "--reviewer-strategy",
            "lazy",
            "--reviewers",
            ctx.admin_user,
        ],
        monkeypatch,
    )
    assert code1 == 0, e1
    slugs1 = _reviewer_slugs_re_fetched_from_gerrit(gerrit_admin_session, ctx.project_verified, topic)
    assert ctx.admin_user in slugs1

    git("commit", "--amend", "--no-edit", cwd=repo)
    code2, _o2, e2 = run_cli(
        repo,
        ger_push_main,
        [
            "--yes",
            "--no-rebase-check",
            "--reviewer-strategy",
            "lazy",
            "--reviewers",
            rev_alt,
        ],
        monkeypatch,
    )
    assert code2 == 0, e2
    slugs2 = _reviewer_slugs_re_fetched_from_gerrit(gerrit_admin_session, ctx.project_verified, topic)
    assert ctx.admin_user in slugs2
    assert rev_alt not in slugs2


def test_overwrite_reviewer_strategy_replaces_reviewers(
    tmp_path,
    gerrit_integration_context,
    gerrit_admin_session: GerritHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = gerrit_integration_context
    rev_alt = ctx.rev_alt_user
    topic = f"ow_{secrets.token_hex(4)}"
    repo = prepare_topic_repo(ctx, tmp_path, topic)
    build_linear_chain(repo, ["feat: overwrite reviewers"])
    code1, _o1, e1 = run_cli(
        repo,
        ger_push_main,
        [
            "--yes",
            "--no-rebase-check",
            "--reviewer-strategy",
            "lazy",
            "--reviewers",
            ctx.admin_user,
        ],
        monkeypatch,
    )
    assert code1 == 0, e1
    slugs1b = _reviewer_slugs_re_fetched_from_gerrit(gerrit_admin_session, ctx.project_verified, topic)
    assert ctx.admin_user in slugs1b

    git("commit", "--amend", "--no-edit", cwd=repo)
    code2, _o2, e2 = run_cli(
        repo,
        ger_push_main,
        [
            "--yes",
            "--no-rebase-check",
            "--reviewer-strategy",
            "overwrite",
            "--reviewers",
            rev_alt,
        ],
        monkeypatch,
    )
    assert code2 == 0, e2
    slugs2b = _reviewer_slugs_re_fetched_from_gerrit(gerrit_admin_session, ctx.project_verified, topic)
    assert rev_alt in slugs2b
    assert ctx.admin_user not in slugs2b


def test_reviewer_strategy_assigns_after_initial_push_without_reviewers(
    tmp_path,
    gerrit_integration_context,
    gerrit_admin_session: GerritHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lazy and overwrite both assign reviewers on a second push without new patch sets."""
    ctx = gerrit_integration_context
    cases: tuple[tuple[str, str, set[str] | None], ...] = (
        ("lazy", ctx.admin_user, None),
        ("overwrite", ctx.rev_alt_user, {ctx.admin_user}),
    )
    for strategy, rev, exclude in cases:
        topic = f"2ph_{strategy}_{secrets.token_hex(4)}"
        repo = prepare_topic_repo(ctx, tmp_path, topic)
        build_linear_chain(
            repo,
            [
                f"feat: {strategy} two-phase first",
                f"feat: {strategy} two-phase second",
            ],
        )

        code1, _o1, e1 = run_cli(
            repo,
            ger_push_main,
            ["--yes", "--no-rebase-check"],
            monkeypatch,
        )
        assert code1 == 0, e1
        before_revisions = _snapshot_revision_counts(gerrit_admin_session, ctx.project_verified, topic)
        assert len(before_revisions) == 2

        code2, _o2, e2 = run_cli(
            repo,
            ger_push_main,
            [
                "--yes",
                "--no-rebase-check",
                "--reviewer-strategy",
                strategy,
                "--reviewers",
                rev,
            ],
            monkeypatch,
        )
        assert code2 == 0, e2
        _assert_all_open_changes_reviewers(
            gerrit_admin_session,
            ctx.project_verified,
            topic,
            must_include={rev},
            must_exclude=exclude,
            expected_change_count=2,
        )
        after_revisions = _snapshot_revision_counts(gerrit_admin_session, ctx.project_verified, topic)
        assert after_revisions == before_revisions


def _reviewer_slugs_by_change_id(
    session: GerritHttpSession,
    project: str,
    topic: str,
) -> dict[str, set[str]]:
    """Live REVIEWER/CC slugs keyed by Change-Id for every open change on *topic*."""
    rows = open_changes_on_branch(session, project, topic)
    out: dict[str, set[str]] = {}
    for row in rows:
        cid = row.get("change_id") or row.get("id")
        assert cid, f"missing change id in row: {row!r}"
        out[str(cid)] = set(reviewer_slugs_from_reviewers_rest(session, _change_number(row)))
    return out


def test_overwrite_on_chain_with_partial_existing_reviewers(
    tmp_path,
    gerrit_integration_context,
    gerrit_admin_session: GerritHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Overwrite must succeed when only some changes in the chain already have reviewers.

    Seeds reviewers outside ``ger`` on the oldest and tip only, leaves the middle empty,
    then pushes with ``overwrite`` and a different reviewer. Every change must end with
    exactly that reviewer; the prior assignee must be gone.
    """
    ctx = gerrit_integration_context
    topic = f"ow_partial_{secrets.token_hex(4)}"
    repo = prepare_topic_repo(ctx, tmp_path, topic)
    build_linear_chain(
        repo,
        [
            "feat: overwrite partial base",
            "feat: overwrite partial middle",
            "feat: overwrite partial tip",
        ],
    )

    code1, _o1, e1 = run_cli(repo, ger_push_main, ["--yes", "--no-rebase-check"], monkeypatch)
    assert code1 == 0, e1

    chain = chain_commits_oldest_first(repo)
    assert len(chain) == 3, [c.subject for c in chain]
    oldest, middle, tip = chain
    add_change_reviewer(gerrit_admin_session, oldest.triplet, ctx.admin_user)
    add_change_reviewer(gerrit_admin_session, tip.triplet, ctx.admin_user)

    before = _reviewer_slugs_by_change_id(gerrit_admin_session, ctx.project_verified, topic)
    assert before[oldest.change_id] == {ctx.admin_user}
    assert before[middle.change_id] == set()
    assert before[tip.change_id] == {ctx.admin_user}
    before_revisions = _snapshot_revision_counts(gerrit_admin_session, ctx.project_verified, topic)

    code2, _o2, e2 = run_cli(
        repo,
        ger_push_main,
        [
            "--yes",
            "--no-rebase-check",
            "--reviewer-strategy",
            "overwrite",
            "--reviewers",
            ctx.rev_alt_user,
        ],
        monkeypatch,
    )
    assert code2 == 0, e2
    assert "could not update reviewers" not in e2
    assert "pushed, but" not in e2

    after = _reviewer_slugs_by_change_id(gerrit_admin_session, ctx.project_verified, topic)
    assert after[oldest.change_id] == {ctx.rev_alt_user}
    assert after[middle.change_id] == {ctx.rev_alt_user}
    assert after[tip.change_id] == {ctx.rev_alt_user}
    assert _snapshot_revision_counts(gerrit_admin_session, ctx.project_verified, topic) == before_revisions


def test_lazy_on_chain_with_partial_existing_reviewers(
    tmp_path,
    gerrit_integration_context,
    gerrit_admin_session: GerritHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lazy must fill only empty changes when the chain is partly assigned.

    Seeds reviewers outside ``ger`` on the oldest and tip only, leaves the middle empty,
    then pushes with ``lazy`` and a different reviewer. Already-assigned changes keep
    their reviewer; the empty middle gets the new one.
    """
    ctx = gerrit_integration_context
    topic = f"lz_partial_{secrets.token_hex(4)}"
    repo = prepare_topic_repo(ctx, tmp_path, topic)
    build_linear_chain(
        repo,
        [
            "feat: lazy partial base",
            "feat: lazy partial middle",
            "feat: lazy partial tip",
        ],
    )

    code1, _o1, e1 = run_cli(repo, ger_push_main, ["--yes", "--no-rebase-check"], monkeypatch)
    assert code1 == 0, e1

    chain = chain_commits_oldest_first(repo)
    assert len(chain) == 3, [c.subject for c in chain]
    oldest, middle, tip = chain
    add_change_reviewer(gerrit_admin_session, oldest.triplet, ctx.admin_user)
    add_change_reviewer(gerrit_admin_session, tip.triplet, ctx.admin_user)

    before = _reviewer_slugs_by_change_id(gerrit_admin_session, ctx.project_verified, topic)
    assert before[oldest.change_id] == {ctx.admin_user}
    assert before[middle.change_id] == set()
    assert before[tip.change_id] == {ctx.admin_user}
    before_revisions = _snapshot_revision_counts(gerrit_admin_session, ctx.project_verified, topic)

    code2, _o2, e2 = run_cli(
        repo,
        ger_push_main,
        [
            "--yes",
            "--no-rebase-check",
            "--reviewer-strategy",
            "lazy",
            "--reviewers",
            ctx.rev_alt_user,
        ],
        monkeypatch,
    )
    assert code2 == 0, e2
    assert "could not update reviewers" not in e2
    assert "pushed, but" not in e2
    assert "not added or checked" not in e2

    after = _reviewer_slugs_by_change_id(gerrit_admin_session, ctx.project_verified, topic)
    assert after[oldest.change_id] == {ctx.admin_user}
    assert after[middle.change_id] == {ctx.rev_alt_user}
    assert after[tip.change_id] == {ctx.admin_user}
    assert _snapshot_revision_counts(gerrit_admin_session, ctx.project_verified, topic) == before_revisions


def test_overwrite_same_reviewer_on_chain_with_partial_existing_reviewers(
    tmp_path,
    gerrit_integration_context,
    gerrit_admin_session: GerritHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Overwrite with a reviewer already on some changes must still fill the rest."""
    ctx = gerrit_integration_context
    topic = f"ow_same_{secrets.token_hex(4)}"
    repo = prepare_topic_repo(ctx, tmp_path, topic)
    build_linear_chain(
        repo,
        [
            "feat: overwrite same base",
            "feat: overwrite same middle",
            "feat: overwrite same tip",
        ],
    )

    code1, _o1, e1 = run_cli(repo, ger_push_main, ["--yes", "--no-rebase-check"], monkeypatch)
    assert code1 == 0, e1

    chain = chain_commits_oldest_first(repo)
    assert len(chain) == 3, [c.subject for c in chain]
    oldest, middle, tip = chain
    add_change_reviewer(gerrit_admin_session, oldest.triplet, ctx.admin_user)
    add_change_reviewer(gerrit_admin_session, tip.triplet, ctx.admin_user)

    before = _reviewer_slugs_by_change_id(gerrit_admin_session, ctx.project_verified, topic)
    assert before[oldest.change_id] == {ctx.admin_user}
    assert before[middle.change_id] == set()
    assert before[tip.change_id] == {ctx.admin_user}

    code2, _o2, e2 = run_cli(
        repo,
        ger_push_main,
        [
            "--yes",
            "--no-rebase-check",
            "--reviewer-strategy",
            "overwrite",
            "--reviewers",
            ctx.admin_user,
        ],
        monkeypatch,
    )
    assert code2 == 0, e2
    assert "could not update reviewers" not in e2
    assert "pushed, but" not in e2

    after = _reviewer_slugs_by_change_id(gerrit_admin_session, ctx.project_verified, topic)
    assert after[oldest.change_id] == {ctx.admin_user}
    assert after[middle.change_id] == {ctx.admin_user}
    assert after[tip.change_id] == {ctx.admin_user}


def _vote(session: GerritHttpSession, change_id: str, label: str, value: int) -> None:
    session.post_json(
        f"changes/{quote_change_id(change_id)}/revisions/current/review",
        body={"labels": {label: value}},
    )


def test_overwrite_when_existing_reviewer_voted_negatively(
    tmp_path,
    gerrit_integration_context,
    gerrit_admin_session: GerritHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #32: an existing reviewer with a negative vote must not make overwrite fail.

    The change owner (not an admin) may only remove reviewers whose vote is zero or positive.
    """
    ctx = gerrit_integration_context
    topic = f"ow_neg_{secrets.token_hex(4)}"
    repo = prepare_topic_repo(ctx, tmp_path, topic)
    build_linear_chain(repo, ["feat: overwrite with a -1 on the change"])

    code1, _o1, e1 = run_cli(repo, ger_push_main, ["--yes", "--no-rebase-check"], monkeypatch)
    assert code1 == 0, e1
    (only,) = chain_commits_oldest_first(repo)
    _vote(gerrit_admin_session, only.triplet, "Code-Review", -1)

    code2, _o2, e2 = run_cli(
        repo,
        ger_push_main,
        [
            "--yes",
            "--no-rebase-check",
            "--reviewer-strategy",
            "overwrite",
            "--reviewers",
            ctx.rev_alt_user,
        ],
        monkeypatch,
    )
    assert code2 == 0, e2
    assert "could not update reviewers" not in e2
    assert f"kept {ctx.admin_user} on 1 change" in e2
    after = _reviewer_slugs_by_change_id(gerrit_admin_session, ctx.project_verified, topic)
    assert after[only.change_id] == {ctx.admin_user, ctx.rev_alt_user}


@pytest.mark.parametrize("name_a_by", ["username", "email"])
def test_overwrite_after_push_with_a_reviewer_keeps_or_replaces_them(
    tmp_path,
    gerrit_integration_context,
    gerrit_admin_session: GerritHttpSession,
    monkeypatch: pytest.MonkeyPatch,
    name_a_by: str,
) -> None:
    """Issue #32: push with reviewer A, then overwrite [A], then overwrite [B]; each ends with exactly that set.

    A is named by username or by email: overwrite compares account ids, not the typed name.
    """
    ctx = gerrit_integration_context
    reviewer_a, reviewer_b = ctx.rev_alt_user, ctx.admin_user  # the dev user pushes: Gerrit never adds the owner
    typed_a = reviewer_a if name_a_by == "username" else f"{reviewer_a}@example.com"
    topic = f"ow_again_{name_a_by}_{secrets.token_hex(4)}"
    repo = prepare_topic_repo(ctx, tmp_path, topic)
    # The subject names the parameter: Gerrit's commit-msg hook derives the Change-Id from
    # message, parent and committer (not the tree), so both runs would otherwise share one.
    build_linear_chain(repo, [f"feat: overwrite after a push with a reviewer named by {name_a_by}"])

    code0, _o0, e0 = run_cli(
        repo, ger_push_main, ["--yes", "--no-rebase-check", "--reviewers", reviewer_a], monkeypatch
    )
    assert code0 == 0, e0
    (only,) = chain_commits_oldest_first(repo)
    assert _reviewer_slugs_by_change_id(gerrit_admin_session, ctx.project_verified, topic)[only.change_id] == {
        reviewer_a
    }

    for typed, expected in ((typed_a, reviewer_a), (reviewer_b, reviewer_b)):
        git("commit", "--amend", "--no-edit", cwd=repo)
        code, _out, err = run_cli(
            repo,
            ger_push_main,
            ["--yes", "--no-rebase-check", "--reviewer-strategy", "overwrite", "--reviewers", typed],
            monkeypatch,
        )
        assert code == 0, err
        assert "pushed, but" not in err
        assert "kept " not in err
        after = _reviewer_slugs_by_change_id(gerrit_admin_session, ctx.project_verified, topic)
        assert after[only.change_id] == {expected}, (typed, after)
