# Spec: docu/spec/commands/log.md
# Covers: --json, --verbose, --color, warning/stop highlighting, merged side branch range

"""Tests for ``ger log`` (mocked Gerrit)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from gerrit_workflow_tools.cli.commands.log import main as log_main
from gerrit_workflow_tools.cli.commands.push import main as push_main
from gerrit_workflow_tools.cli.commands.show import main as show_main
from gerrit_workflow_tools.cli.common import ExitCode
from gerrit_workflow_tools.core.attention.reasons import determine_attention
from gerrit_workflow_tools.core.config.settings import ConfigError
from gerrit_workflow_tools.core.git.rev_range import resolve_rev_range
from gerrit_workflow_tools.core.git.run import git, git_out
from gerrit_workflow_tools.core.reviewers.accounts import ReviewerAccount
from gerrit_workflow_tools.core.stack.change_status import LogCommit, PatchsetStatus
from gerrit_workflow_tools.core.stack.local_stack import commits_in_range
from gerrit_workflow_tools.core.stack.ready import compute_ready
from gerrit_workflow_tools.render.style import (
    ANSI_DIM_GRAY,
    ANSI_GREEN,
    ANSI_RED,
    ANSI_STRIKE,
    ANSI_YELLOW,
    GERRIT_LINK_LABEL,
    strip_ansi,
)
from tests.change_store import ChangeStore
from tests.cli_gerrit_mocks import (
    build_details_by_change_id,
    stack_rows_mb_to_head,
)
from tests.conftest import json_stdout, run_cli
from tests.helpers import force_zero_change_trust_window, in_branch_history, write_rebase_head


def _configure_repo(repo: Path) -> None:
    git("config", "ger.webUrl", "https://g.example", cwd=repo)


def test_log_help(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, out, _err = run_cli(stack_repo, log_main, ["--help"], monkeypatch, catch_sys_exit=True)
    assert code == 0
    assert "ger log" in out or "log" in out
    assert "REV_RANGE" in out
    assert "--json" in out
    assert "--show-change-id" in out
    assert "--show-url" in out
    assert "--hyperlinks" in out
    assert "--verbose" in out or "-v" in out
    assert "--follow-merges" in out


def test_log_url_flag_exits_zero(
    web_stack_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    code, _out, err = run_cli(web_stack_repo, log_main, ["--url"], monkeypatch, gerrit=ChangeStore(details))
    assert code in (0, 1), (code, err)


def test_log_default_text_contains_commit_lines_and_summary(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    code, out, err = run_cli(web_stack_repo, log_main, [], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    assert "summary:" in out
    assert f"{len(rows)} on Gerrit" in out
    for c in rows:
        assert c.change_id
        assert f"{c.change_id[: len(c.short_sha)]}  " in out
        assert c.subject in out


def test_log_highlights_warning_pattern_in_summary(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    first_subject = rows[0].subject
    git("config", "ger.stopPattern", r"^does-not-match$", cwd=web_stack_repo)
    git("config", "ger.warningPattern", first_subject, cwd=web_stack_repo)
    details = build_details_by_change_id(rows)
    code, out, err = run_cli(web_stack_repo, log_main, ["--color", "always"], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    assert ANSI_YELLOW in out
    assert first_subject in out


def test_log_full_text_uses_separate_detail_lines(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``--verbose``: the same row up to the hints, every hint instead of the most important; ``CI:`` below."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{} for _ in rows]
    overrides[0] = {"verified": -1, "submittable": False}
    overrides[1] = {"verified": 0, "cr": 0, "unresolved_comment_count": 2, "submittable": False}
    overrides[-1] = {"status": "ABANDONED", "submittable": False}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    first_cid = rows[0].change_id
    assert first_cid
    store = ChangeStore(
        details,
        checks={f"testproj~main~{first_cid}": [{"state": "FAILED", "checker_name": "verify"}]},
    )
    base_args = ["--color=never", "--hyperlinks", "always"]
    code_plain, out_plain, err_plain = run_cli(web_stack_repo, log_main, base_args, monkeypatch, gerrit=store)
    code, out, err = run_cli(web_stack_repo, log_main, [*base_args, "--verbose"], monkeypatch, gerrit=store)
    assert code == 0, err
    assert code_plain in (0, 1), err_plain
    assert [line.split("# ")[:2] for line in _primary_log_lines(out_plain)] == [
        line.split("# ")[:2] for line in _primary_log_lines(out)
    ]
    assert "# 2 unresolved comments" in out_plain
    assert "# 2 unresolved comments  " in out_plain
    assert "v? " in out
    assert "cr? " in out
    assert "# submittable" in out
    assert "build failed" in out
    assert "2 unresolved comments" in out
    assert "# comments:" not in out
    assert "# abandoned" in out
    assert GERRIT_LINK_LABEL in strip_ansi(out)
    assert "CI:" in out
    assert "verify" in out
    assert "# failed:" not in out
    assert "✓" not in out
    assert "Change-Id:" not in out


def _primary_log_lines(out: str) -> list[str]:
    lines: list[str] = []
    for line in out.splitlines():
        if line.startswith("summary:"):
            break
        if line and not line[0].isspace():
            lines.append(line)
    return lines


def test_log_json_default_lists_all_commits(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    code, out, err = run_cli(web_stack_repo, log_main, ["--json"], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    data = json_stdout(out)
    assert "stack" in data
    assert "commits" in data
    commits = data["commits"]
    assert isinstance(commits, list)
    assert len(commits) == len(rows)
    for item in commits:
        assert "sha" in item
        assert "patchset_status" in item
        assert "attention_reasons" in item
        assert "change_id" in item


def test_log_json_contract_required_keys_and_types(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Machine output contract: required keys and types per commit (see docu/spec/commands/log.md)."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    code, out, err = run_cli(
        web_stack_repo, log_main, ["--json", "--color=never"], monkeypatch, gerrit=ChangeStore(details)
    )
    assert code in (0, 1), err
    data = json_stdout(out)
    commits = data["commits"]
    assert isinstance(commits, list) and commits
    required_str = ("sha", "summary", "patchset_status", "change_id", "change_status")
    required_bool = ("pushed", "submittable", "abandoned")
    optional_bool = ("merged_equivalent",)
    required_list = ("attention_reasons", "ci_failures", "ci_links")
    for item in commits:
        for key in required_str:
            assert key in item
            assert isinstance(item[key], str), key
        for key in required_bool:
            assert key in item
            assert isinstance(item[key], bool), key
        for key in optional_bool:
            assert key in item
            assert item[key] is None or isinstance(item[key], bool), key
        for key in required_list:
            assert key in item
            assert isinstance(item[key], list), key
        assert "verified" in item
        assert "code_review" in item
        assert "comments_unresolved" in item
        assert isinstance(item["comments_unresolved"], int)


def test_determine_attention_no_reviewers_when_empty() -> None:
    commit = LogCommit(
        sha="a" * 40,
        short_sha="abc1234",
        summary="subj",
        change_id="I" + "a" * 40,
        pushed=True,
        abandoned=False,
        patchset_status=PatchsetStatus.ACTIVE,
        verified=1,
        code_review=2,
        comments_unresolved=0,
        submittable=True,
        reviewers=[],
    )
    reasons = determine_attention(commit, chain_blocked=False)
    assert "no-reviewers" in reasons


def test_determine_attention_missing_change_id() -> None:
    commit = LogCommit(
        sha="a" * 40,
        short_sha="abc1234",
        summary="subj",
        change_id=None,
        pushed=False,
        abandoned=False,
        patchset_status=PatchsetStatus.ABSENT,
        verified=None,
        code_review=None,
        comments_unresolved=0,
    )
    reasons = determine_attention(commit, chain_blocked=False)
    assert reasons == ["missing-change-id"]


def test_determine_attention_not_pushed_when_change_id_present() -> None:
    commit = LogCommit(
        sha="a" * 40,
        short_sha="abc1234",
        summary="subj",
        change_id="I" + "a" * 40,
        pushed=False,
        abandoned=False,
        patchset_status=PatchsetStatus.ABSENT,
        verified=None,
        code_review=None,
        comments_unresolved=0,
    )
    reasons = determine_attention(commit, chain_blocked=False)
    assert reasons == ["not-pushed"]
    assert "missing-change-id" not in reasons


def test_determine_attention_no_reviewers_absent_when_assigned() -> None:
    commit = LogCommit(
        sha="a" * 40,
        short_sha="abc1234",
        summary="subj",
        change_id="I" + "a" * 40,
        pushed=True,
        abandoned=False,
        patchset_status=PatchsetStatus.ACTIVE,
        verified=1,
        code_review=2,
        comments_unresolved=0,
        submittable=True,
        reviewers=[ReviewerAccount(slug="alice")],
    )
    reasons = determine_attention(commit, chain_blocked=False)
    assert "no-reviewers" not in reasons


def test_log_no_reviewers_shown_in_attention(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{} for _ in rows]
    overrides[0] = {"reviewers": []}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    code, out, err = run_cli(web_stack_repo, log_main, [], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    assert "no reviewers" in out
    code, out, err = run_cli(web_stack_repo, log_main, ["--json"], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    data = json_stdout(out)
    assert any("no-reviewers" in item.get("attention_reasons", []) for item in data["commits"])


def test_log_invalid_revset_returns_error(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, out, err = run_cli(web_stack_repo, log_main, ["not-a-real-revision"], monkeypatch)
    assert code == ExitCode.NOT_FOUND
    assert out == ""
    assert "error:" in err.lower()


def test_log_missing_upstream_non_tty_prints_setup_hint(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git("branch", "--unset-upstream", cwd=web_stack_repo, check=False)
    code, out, err = run_cli(web_stack_repo, log_main, [], monkeypatch)
    assert code == ExitCode.CONFIG
    assert out == ""
    assert "No upstream configured for branch" in err
    assert "git branch --set-upstream-to=" in err
    assert "git log failed" not in err


@pytest.mark.parametrize("flag", ["--ai", "--json"])
def test_log_missing_upstream_never_prompts_for_machine_output(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    """On a terminal, ``--ai`` and ``--json`` report the setup hint rather than open the upstream prompt."""
    git("branch", "--unset-upstream", cwd=web_stack_repo, check=False)
    monkeypatch.setattr("gerrit_workflow_tools.cli.common.stdin_is_terminal", lambda: True)
    monkeypatch.setattr("gerrit_workflow_tools.cli.upstream_interactive.prompt_toolkit_can_run", lambda: True)

    def _no_prompt(*_args: object, **_kwargs: object) -> str | None:
        raise AssertionError("prompted for an upstream")

    monkeypatch.setattr("gerrit_workflow_tools.cli.upstream_interactive.prompt_upstream_abbrev_interactive", _no_prompt)
    code, out, err = run_cli(web_stack_repo, log_main, [flag], monkeypatch)
    assert code == ExitCode.CONFIG
    assert out == ""
    assert "No upstream configured for branch" in err


def test_log_missing_gerrit_url(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "gerrit_workflow_tools.core.gerrit.http_rest.resolve_gerrit_web_base",
        lambda _cwd: (_ for _ in ()).throw(ConfigError("missing ger.webUrl")),
    )
    code, _out, err = run_cli(stack_repo, log_main, [], monkeypatch)
    assert code == ExitCode.CONFIG
    assert "error" in err.lower()


def test_log_show_change_id_on_continuation_line(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    code, out, err = run_cli(
        web_stack_repo, log_main, ["--show-change-id", "--color=never"], monkeypatch, gerrit=ChangeStore(details)
    )
    assert code == 0, err
    cid = rows[0].change_id
    assert cid
    assert f"Change-Id: {cid}" in out
    for line in _primary_log_lines(out):
        assert cid not in line


def test_log_no_show_change_id_overrides_the_config(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ger.logShowChangeId turns it on; --no-show-change-id turns it off again for one run."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    git("config", "ger.logShowChangeId", "true", cwd=web_stack_repo)
    store = ChangeStore(build_details_by_change_id(rows))
    code, out, err = run_cli(web_stack_repo, log_main, ["--color=never"], monkeypatch, gerrit=store)
    assert code == 0, err
    assert f"Change-Id: {rows[0].change_id}" in out
    code, out, err = run_cli(
        web_stack_repo, log_main, ["--no-show-change-id", "--color=never"], monkeypatch, gerrit=store
    )
    assert code == 0, err
    assert "Change-Id:" not in out


def test_log_verbose_twice_shows_change_id(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    code, out, err = run_cli(
        web_stack_repo, log_main, ["-vv", "--color=never"], monkeypatch, gerrit=ChangeStore(details)
    )
    assert code == 0, err
    cid = rows[0].change_id
    assert cid
    assert f"Change-Id: {cid}" in out
    for line in _primary_log_lines(out):
        assert cid not in line


def test_log_verbose_shows_only_failing_checks_at_v(
    web_stack_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``-v`` shows failed CI only; ``-vv`` also shows passing pipelines in green."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{} for _ in rows]
    overrides[0] = {"verified": -1, "submittable": False}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    first_cid = rows[0].change_id
    assert first_cid
    triplet = f"testproj~main~{first_cid}"
    store = ChangeStore(
        details,
        checks={
            triplet: [
                {"state": "FAILED", "checker_name": "verify", "url": "https://ci/verify"},
                {"state": "SUCCESSFUL", "checker_name": "lint", "url": "https://ci/lint"},
            ]
        },
    )
    code_v, out_v, err_v = run_cli(
        web_stack_repo,
        log_main,
        ["--verbose", "--color=always", "--hyperlinks=never"],
        monkeypatch,
        gerrit=store,
    )
    assert code_v == 0, err_v
    assert "verify" in out_v
    assert "lint" not in out_v
    assert ANSI_RED in out_v

    code_vv, out_vv, err_vv = run_cli(
        web_stack_repo,
        log_main,
        ["-vv", "--color=always", "--hyperlinks=never"],
        monkeypatch,
        gerrit=store,
    )
    assert code_vv == 0, err_vv
    assert "verify" in out_vv
    assert "lint" in out_vv
    assert ANSI_GREEN in out_vv


def test_log_verbose_shows_outdated_message_ci_in_grey(
    web_stack_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When current PS has no CI messages, ``-v`` shows older build links in grey."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{} for _ in rows]
    overrides[0] = {"verified": -1, "revision_number": 3, "submittable": False}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    first_cid = rows[0].change_id
    assert first_cid
    triplet = f"testproj~main~{first_cid}"
    store = ChangeStore(
        details,
        checks={triplet: []},
        messages={
            triplet: [
                {
                    "message": (
                        "Patch Set 1: Verified-1\n\nBuild Failed \n\n"
                        "https://ci.example.org/job/Widget/job/Widget/10/ : FAILURE"
                    ),
                    "_revision_number": 1,
                    "date": "2026-01-01 10:00:00",
                },
            ]
        },
    )
    code, out, err = run_cli(
        web_stack_repo,
        log_main,
        ["--verbose", "--color=always", "--hyperlinks=never"],
        monkeypatch,
        gerrit=store,
    )
    assert code == 0, err
    assert "jenkins" in out
    assert ANSI_DIM_GRAY in out
    assert "Widget/job/Widget/10" in out


def test_log_abandoned_strikes_summary(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Abandoned Gerrit changes render the subject struck through with colour, plain without (``grep`` finds it)."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    if overrides:
        overrides[-1] = {"status": "ABANDONED"}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    code, out, err = run_cli(web_stack_repo, log_main, ["--color=never"], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    row = next(line for line in out.splitlines() if line.startswith((rows[-1].change_id or "")[:7]))
    assert f"# {rows[-1].subject}  " in row and row.endswith("# abandoned")
    assert "\u0336" not in out
    code, out, err = run_cli(web_stack_repo, log_main, ["--color=always"], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    assert f"{ANSI_STRIKE}{rows[-1].subject}" in out


def test_log_file_redirect_encodes_unicode(
    stack_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``ger log > output-file.txt`` must not raise UnicodeEncodeError on legacy encodings.

    Redirected stdout often uses the locale encoding (e.g. cp1252 on Windows); ger writes UTF-8.
    """
    import io
    import sys

    _configure_repo(stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[-1] = {"status": "ABANDONED"}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)

    out_path = tmp_path / "output-file.txt"
    err_buf = io.StringIO()
    monkeypatch.chdir(stack_repo)
    monkeypatch.setattr(sys, "stderr", err_buf)
    with out_path.open("w", encoding="cp1252", errors="strict", newline="\n") as out_f:
        monkeypatch.setattr(sys, "stdout", out_f)
        code = log_main(["--color=never"], gerrit=ChangeStore(details))

    assert code == 0, err_buf.getvalue()
    text = out_path.read_text(encoding="utf-8")
    assert "summary:" in text
    assert rows[-1].subject in text


def test_log_config_default_show_url(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git("config", "ger.logShowUrl", "true", cwd=web_stack_repo)
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    code, out, err = run_cli(web_stack_repo, log_main, ["--color=never"], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    assert "g.example" in out or "/+/" in out


def test_log_hyperlinks_always_shows_open_in_gerrit(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """OSC 8 terminals get a compact ``Open in gerrit`` link without ``--url``."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    code, out, err = run_cli(
        web_stack_repo,
        log_main,
        ["--hyperlinks", "always", "--color=never"],
        monkeypatch,
        gerrit=ChangeStore(details),
    )
    assert code == 0, err
    assert "\x1b]8;;https://gerrit.example" in out
    visible = strip_ansi(out)
    assert GERRIT_LINK_LABEL in visible
    assert "https://gerrit.example" not in visible


def test_log_default_omits_raw_url(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without hyperlinks or ``--url``, raw Gerrit addresses stay off (they are noisy)."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    code, out, err = run_cli(
        web_stack_repo,
        log_main,
        ["--hyperlinks", "never", "--color=never"],
        monkeypatch,
        gerrit=ChangeStore(details),
    )
    assert code == 0, err
    assert "g.example" not in out
    assert "/+/" not in out
    assert GERRIT_LINK_LABEL not in out


def test_log_hyperlinks_verbose_uses_label(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    code, out, err = run_cli(
        web_stack_repo,
        log_main,
        ["--verbose", "--hyperlinks", "always", "--color=never"],
        monkeypatch,
        gerrit=ChangeStore(details),
    )
    assert code == 0, err
    assert "\x1b]8;;https://gerrit.example" in out
    assert GERRIT_LINK_LABEL in strip_ansi(out)
    assert "https://gerrit.example" not in strip_ansi(_primary_log_lines(out)[0])


# ---------------------------------------------------------------------------
# Revision range resolution argv behavior
# ---------------------------------------------------------------------------


def _install_log_git_mocks(
    monkeypatch: pytest.MonkeyPatch,
    *,
    head_branch: str,
) -> tuple[list[tuple[tuple[str, ...], Path]], list[tuple[tuple[str, ...], Path, bool]]]:
    git_out_calls: list[tuple[tuple[str, ...], Path]] = []
    git_calls: list[tuple[tuple[str, ...], Path, bool]] = []

    def fake_git_out(*args: str, cwd: Path | str | None = None) -> str:
        assert isinstance(cwd, Path)
        git_out_calls.append((args, cwd))
        raise AssertionError(f"unexpected git_out call: {args}")

    def fake_git(
        *args: str,
        cwd: Path | str | None = None,
        env: dict[str, str] | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        assert isinstance(cwd, Path)
        _ = env
        git_calls.append((args, cwd, check))
        return subprocess.CompletedProcess(args=list(args), returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gerrit_workflow_tools.core.git.state.git_out", fake_git_out)
    monkeypatch.setattr("gerrit_workflow_tools.core.stack.local_stack.git", fake_git)
    return git_out_calls, git_calls


def test_log_rev_range_default_branch_uses_branch_upstream_range(monkeypatch: pytest.MonkeyPatch) -> None:
    cwd = Path("mock-repo")
    git_out_calls, git_calls = _install_log_git_mocks(monkeypatch, head_branch="feat/x")

    rev_range = resolve_rev_range(None, branch="feat/x")
    assert rev_range == "feat/x@{upstream}..feat/x"

    commit_data = commits_in_range(cwd, rev_range, first_parent=True)
    assert commit_data == []

    assert git_out_calls == []
    assert [args for args, _cwd, _check in git_calls] == [
        (
            "log",
            "--reverse",
            "--first-parent",
            "feat/x@{upstream}..feat/x",
            "--format=%H%x1e%h%x1e%T%x1e%P%x1e%s%x1e%B%x1e",
        )
    ]


def test_log_rev_range_default_detached_head_uses_head_range(monkeypatch: pytest.MonkeyPatch) -> None:
    cwd = Path("mock-repo")
    git_out_calls, git_calls = _install_log_git_mocks(monkeypatch, head_branch="HEAD")

    rev_range = resolve_rev_range(None, branch="HEAD")
    assert rev_range == "@{upstream}..HEAD"

    commit_data = commits_in_range(cwd, rev_range, first_parent=True)
    assert commit_data == []

    assert git_out_calls == []
    assert [args for args, _cwd, _check in git_calls] == [
        ("log", "--reverse", "--first-parent", "@{upstream}..HEAD", "--format=%H%x1e%h%x1e%T%x1e%P%x1e%s%x1e%B%x1e")
    ]


def test_log_rev_range_single_branch_expands_to_branch_upstream_range(monkeypatch: pytest.MonkeyPatch) -> None:
    cwd = Path("mock-repo")
    git_out_calls, git_calls = _install_log_git_mocks(monkeypatch, head_branch="unused")

    rev_range = resolve_rev_range("bak", branch="unused")
    assert rev_range == "bak@{upstream}..bak"

    commit_data = commits_in_range(cwd, rev_range, first_parent=True)
    assert commit_data == []

    assert git_out_calls == []
    assert [args for args, _cwd, _check in git_calls] == [
        ("log", "--reverse", "--first-parent", "bak@{upstream}..bak", "--format=%H%x1e%h%x1e%T%x1e%P%x1e%s%x1e%B%x1e")
    ]


@pytest.mark.parametrize("arg_rev_range", ["a..b", "a...b"])
def test_log_rev_range_explicit_ranges_are_forwarded_verbatim(
    monkeypatch: pytest.MonkeyPatch,
    arg_rev_range: str,
) -> None:
    cwd = Path("mock-repo")
    git_out_calls, git_calls = _install_log_git_mocks(monkeypatch, head_branch="unused")

    rev_range = resolve_rev_range(arg_rev_range, branch="unused")
    assert rev_range == arg_rev_range

    commit_data = commits_in_range(cwd, rev_range, first_parent=True)
    assert commit_data == []

    assert git_out_calls == []
    assert [args for args, _cwd, _check in git_calls] == [
        ("log", "--reverse", "--first-parent", arg_rev_range, "--format=%H%x1e%h%x1e%T%x1e%P%x1e%s%x1e%B%x1e")
    ]


def test_log_rev_range_follow_merges_omits_first_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    cwd = Path("mock-repo")
    git_out_calls, git_calls = _install_log_git_mocks(monkeypatch, head_branch="unused")
    _ = git_out_calls

    rev_range = resolve_rev_range("a..b", branch="unused")
    assert rev_range == "a..b"

    commit_data = commits_in_range(cwd, rev_range, first_parent=False)
    assert commit_data == []

    assert [args for args, _cwd, _check in git_calls] == [
        ("log", "--reverse", "a..b", "--format=%H%x1e%h%x1e%T%x1e%P%x1e%s%x1e%B%x1e")
    ]


# ---------------------------------------------------------------------------
# --follow-merges flag (first-parent / relation-chain semantics)
# ---------------------------------------------------------------------------


def test_load_commits_in_range_default_first_parent_excludes_side_branch(merged_side_branch_repo: Path) -> None:
    """
    With ``first_parent=True`` the stack loader follows, matching
    Gerrit's relation-chain semantics.  Only the 2 first-parent commits are
    returned; the 2 side-branch commits are excluded.
    """
    repo = merged_side_branch_repo
    from gerrit_workflow_tools.core.stack.local_stack import merge_base_with_target

    _fork, _disp, target_tip = merge_base_with_target(repo)
    rev_range = f"{target_tip}..HEAD"

    commit_data = commits_in_range(repo, rev_range)  # first-parent by default
    assert commit_data is not None
    subjects = [row.subject for row in commit_data]
    assert len(subjects) == 2, f"expected 2 first-parent commits, got {len(subjects)}: {subjects}"
    assert any("local work" in s for s in subjects)
    assert any("Merge side branch" in s for s in subjects)
    assert not any("side commit" in s for s in subjects)


def test_load_commits_in_range_follow_merges_includes_side_branch(merged_side_branch_repo: Path) -> None:
    """
    With ``first_parent=False`` (i.e. ``--follow-merges``), all 4 commits are
    returned including the 2 side-branch commits.
    """
    repo = merged_side_branch_repo
    from gerrit_workflow_tools.core.stack.local_stack import merge_base_with_target

    _fork, _disp, target_tip = merge_base_with_target(repo)
    rev_range = f"{target_tip}..HEAD"

    commit_data = commits_in_range(repo, rev_range, first_parent=False)
    assert commit_data is not None
    subjects = [row.subject for row in commit_data]
    assert len(subjects) == 4, f"expected 4 commits with full-DAG traversal, got {len(subjects)}: {subjects}"
    assert sum(1 for s in subjects if "side commit" in s) == 2


def test_log_same_change_id_on_main_and_dev_shows_main_only(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Triplet-scoped overlay: main stack sees the main change, not the dev duplicate."""
    from tests.cli_gerrit_mocks import change_info_for_sha

    _configure_repo(stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    assert rows
    target_row = rows[0]
    cid = target_row.change_id
    assert cid

    main_detail = change_info_for_sha(
        target_row.sha,
        cid,
        project="testproj",
        branch="main",
        number=100,
    )
    dev_detail = change_info_for_sha(
        target_row.sha,
        cid,
        project="testproj",
        branch="dev",
        number=101,
    )
    details = {
        str(main_detail["id"]): main_detail,
        str(dev_detail["id"]): dev_detail,
    }
    code, out, err = run_cli(stack_repo, log_main, ["--json"], monkeypatch, gerrit=ChangeStore(details))
    assert code in (0, 1), err
    data = json_stdout(out)
    matched = [item for item in data["commits"] if item.get("change_id") == cid]
    assert len(matched) == 1
    assert matched[0]["pushed"] is True
    assert matched[0]["patchset_status"] != "absent"
    assert all(item.get("_number", item.get("gerrit_url", "")) != 101 for item in data["commits"])


def test_log_picks_up_resolved_comment_count_when_updated_is_unchanged(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    force_zero_change_trust_window(monkeypatch)
    rows = stack_rows_mb_to_head(web_stack_repo)
    details = build_details_by_change_id(rows)
    tip = rows[-1]
    assert tip.change_id
    payload = details[f"testproj~main~{tip.change_id}"]
    payload["updated"] = "2026-09-10 19:18:28.000000000"
    payload["meta_rev_id"] = "meta-open"
    payload["unresolved_comment_count"] = 1
    payload["submittable"] = False
    store = ChangeStore(details)

    code, out, err = run_cli(web_stack_repo, log_main, ["--json"], monkeypatch, gerrit=store)
    assert code == 0, err
    data = json_stdout(out)
    tip_row = next(item for item in data["commits"] if item.get("change_id") == tip.change_id)
    assert tip_row["comments_unresolved"] == 1

    payload["meta_rev_id"] = "meta-resolved"
    payload["unresolved_comment_count"] = 0
    payload["submittable"] = True

    code2, out2, err2 = run_cli(web_stack_repo, log_main, ["--json"], monkeypatch, gerrit=store)
    assert code2 in (0, 1), err2
    data2 = json_stdout(out2)
    tip_row2 = next(item for item in data2["commits"] if item.get("change_id") == tip.change_id)
    assert tip_row2["comments_unresolved"] == 0


def test_log_and_show_report_wip_and_private(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(stack_repo)
    overrides: list[dict] = [{} for _ in rows]
    overrides[0] = {"work_in_progress": True, "reviewers": [], "cr": 0}
    overrides[1] = {"private": True}
    store = ChangeStore(build_details_by_change_id(rows, per_index_overrides=overrides))

    _code, out, _err = run_cli(stack_repo, log_main, ["--json"], monkeypatch, gerrit=store)
    commits = json.loads(out)["commits"]
    assert (commits[0]["work_in_progress"], commits[1]["private"]) == (True, True)
    assert "wip" in commits[0]["attention_reasons"]
    assert not {"no-reviewers", "awaiting-review"} & set(commits[0]["attention_reasons"])

    _code, out, _err = run_cli(stack_repo, log_main, [], monkeypatch, gerrit=store)
    first, second = out.splitlines()[:2]
    assert "# WIP" in first
    assert "private" in second

    _code, out, _err = run_cli(stack_repo, show_main, [rows[0].sha, "--json"], monkeypatch, gerrit=store)
    assert json.loads(out)["work_in_progress"] is True


def test_log_ready_count_agrees_with_the_push_boundary(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git("commit", "--allow-empty", "-m", "no change id", cwd=stack_repo)
    git("commit", "--allow-empty", "-m", "no change id either", cwd=stack_repo)
    git("config", "ger.stopPattern", "^nothing-matches$", cwd=stack_repo)
    rows = commits_in_range(stack_repo, "main..feature")
    ready = compute_ready(stack_repo, stop_pattern="^nothing-matches$")
    store = ChangeStore(build_details_by_change_id(rows))

    _code, out, _err = run_cli(stack_repo, log_main, [], monkeypatch, gerrit=store)
    _code, push_out, _err = run_cli(stack_repo, push_main, ["--dry-run"], monkeypatch, gerrit=store)

    # The ready boundary alone stops at the first: `ger push` gives both a Change-Id and sends them,
    # so `ger log` says they go up (state 19 of the outside-the-happy-path run: the view said "held back").
    assert ready.pushable_count == len(rows) - 2
    assert "held back" not in strip_ansi(out) and "2 to upload" in strip_ansi(out)
    assert "adds the missing Change-Ids first, and pushes those commits too" in push_out


def test_log_does_not_show_old_votes_on_a_rewritten_commit(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = commits_in_range(stack_repo, "main..feature")
    store = ChangeStore(build_details_by_change_id(rows))
    (stack_repo / "amended.txt").write_text("new content", encoding="utf-8")
    git("add", "amended.txt", cwd=stack_repo)
    git("commit", "--amend", "--no-edit", cwd=stack_repo)

    _code, out, _err = run_cli(stack_repo, log_main, ["--json"], monkeypatch, gerrit=store)

    tip = json.loads(out)["commits"][-1]
    assert tip["patchset_status"] == "newer"
    assert (tip["verified"], tip["code_review"], tip["submittable"]) == (None, None, False)


def test_log_range_on_the_target_branch_is_not_reported_as_unpushed(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("update-ref", "refs/remotes/origin/main", "feature~1", cwd=stack_repo)

    _code, out, _err = run_cli(
        stack_repo, log_main, ["feature~3..feature~1", "--json"], monkeypatch, gerrit=ChangeStore({})
    )

    commits = json.loads(out)["commits"]
    assert len(commits) == 2
    assert {c["patchset_status"] for c in commits} == {"merged-same"}
    assert not any("not-pushed" in c["attention_reasons"] for c in commits)


def test_log_says_when_a_rebase_is_stopped(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git("checkout", "--detach", "HEAD~1", cwd=stack_repo)
    write_rebase_head(stack_repo, "feature")

    _code, _out, err = run_cli(stack_repo, log_main, [], monkeypatch, gerrit=ChangeStore({}))

    assert "note: a rebase is in progress" in err


def test_log_says_what_to_run_next_for_a_blocked_chain(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ "chain blocked" alone left agents guessing; the log says what it means."""
    from tests.change_store import ChangeStore
    from tests.cli_gerrit_mocks import build_details_by_change_id, stack_rows_mb_to_head

    git("config", "ger.webUrl", "https://g.example", cwd=stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    details = build_details_by_change_id(rows, per_index_overrides=[{"cr": 1, "submittable": False}])
    _code, out, _err = run_cli(stack_repo, log_main, [], monkeypatch, gerrit=ChangeStore(details))
    lines = out.splitlines()
    assert lines[0].startswith((rows[0].change_id or "")[:7]) and lines[0].endswith("# awaiting review")
    assert not any("chain blocked" in line for line in lines[1 : len(rows)])
    assert f"chain blocked by {rows[0].short_sha} (awaiting review)" in lines


def test_outdated_commits_of_the_stack_are_taken_with_one_checkout_update(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`ger checkout --update` alone brings the whole local stack to Gerrit; a range shown is one change at a time."""
    from tests.change_store import ChangeStore
    from tests.cli_gerrit_mocks import build_details_by_change_id, stack_rows_mb_to_head, web_edit

    git("config", "ger.webUrl", "https://g.example", cwd=stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    details = build_details_by_change_id(rows)
    keys = list(details)
    for key, row in list(zip(keys, rows, strict=True))[:2]:
        web_edit(details[key], row.sha)
    store = ChangeStore(details)
    _code, out, _err = run_cli(stack_repo, log_main, [], monkeypatch, gerrit=store)
    assert "next: 2 commits have a newer patchset on Gerrit: take them with `ger checkout --update`" in out
    _code, out, _err = run_cli(stack_repo, log_main, ["--json"], monkeypatch, gerrit=store)
    [step] = [s for s in json_stdout(out)["next"] if s["kind"] == "outdated-patchset"]
    assert step["shas"] == [rows[0].sha, rows[1].sha]
    _code, out, _err = run_cli(stack_repo, log_main, [f"{rows[0].sha}^..HEAD"], monkeypatch, gerrit=store)
    assert (
        f"next: {rows[0].short_sha} has a newer patchset on Gerrit: take it with `ger checkout change:100 --update`"
        in out
    )


def test_log_verbose_lists_reviewers_and_ccs(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``-v`` names who is on each change, CCs apart; JSON carries the same with the role."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{} for _ in rows]
    overrides[0] = {
        "reviewers": {
            "REVIEWER": [{"username": "alice", "_account_id": 1}, {"username": "bob", "_account_id": 2}],
            "CC": [{"username": "carol", "_account_id": 3}],
        }
    }
    overrides[1] = {"reviewers": {}}
    store = ChangeStore(build_details_by_change_id(rows, per_index_overrides=overrides))

    code, plain, err = run_cli(web_stack_repo, log_main, ["--color=never"], monkeypatch, gerrit=store)
    assert code == 0, err
    assert "Reviewers:" not in plain

    code, out, err = run_cli(web_stack_repo, log_main, ["-v", "--color=never"], monkeypatch, gerrit=store)
    assert code == 0, err
    reviewer_lines = [line.strip() for line in out.splitlines() if "Reviewers:" in line]
    assert reviewer_lines[0] == "Reviewers: alice, bob (cc: carol)"
    # The second change has nobody on it: no line (its `no reviewers` hint says so), the rest keep the default.
    assert reviewer_lines[1:] == ["Reviewers: default-reviewer"] * (len(rows) - 2)

    code, out, err = run_cli(web_stack_repo, log_main, ["--json"], monkeypatch, gerrit=store)
    assert code == 0, err
    first = json_stdout(out)["commits"][0]
    assert first["reviewers"] == [
        {"name": "alice", "cc": False},
        {"name": "bob", "cc": False},
        {"name": "carol", "cc": True},
    ]


def _ai_stack(stack_repo: Path) -> ChangeStore:
    """The four stack commits on Gerrit (ready, CI failed, comments, local code newer), then two never pushed."""
    _configure_repo(stack_repo)
    git("commit", "--allow-empty", "-m", "Wip: cache\n\nChange-Id: I" + "5" * 40, cwd=stack_repo)
    git("commit", "--allow-empty", "-m", "No footer here", cwd=stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    overrides: list[dict[str, Any]] = [
        {},
        {"verified": -1, "cr": 0, "submittable": False},
        {"cr": 1, "unresolved_comment_count": 2, "submittable": False},
        {"cr": 0, "submittable": False},
    ]
    details = build_details_by_change_id(rows[:4], per_index_overrides=overrides)
    older = git_out("commit-tree", f"{rows[3].sha}^{{tree}}", "-p", f"{rows[3].sha}^^", "-m", "pushed", cwd=stack_repo)
    in_branch_history(stack_repo, older)  # pushed from here, then rebased: newer, not diverged
    newer = details[f"testproj~main~{rows[3].change_id}"]
    newer["current_revision"], newer["revisions"] = older, {older: {"_number": 1}}
    checks = {f"testproj~main~{rows[1].change_id}": [{"state": "FAILED", "checker_name": "unit-tests"}]}
    return ChangeStore(details, checks=checks)


def test_log_ai_is_one_plain_line_per_commit(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``--ai``: the human view's words, one numbered line per commit, a fact only where it has a value."""
    store = _ai_stack(stack_repo)
    code, out, err = run_cli(stack_repo, log_main, ["--ai", "--color", "always"], monkeypatch, gerrit=store)
    assert code == 0, err
    assert out == strip_ansi(out)  # --ai forces colour off, whatever --color says
    lines = out.splitlines()
    # The ready boundary stops at commit 3 (``test!``), so commit 4, ahead of Gerrit, is held back.
    assert lines[0] == "stack: testproj, branch main, 6 commits, ger push uploads nothing"
    sha = [row.short_sha for row in stack_rows_mb_to_head(stack_repo)]
    assert lines[1:7] == [
        f"1. {sha[0]} Refactor parser init — change 100, V+1, CR+2, submittable",
        f"2. {sha[1]} Extract command routing — change 101, V-1, build failed (unit-tests)",
        f"3. {sha[2]} test! temporary experiment — change 102, V+1, CR+1, 2 unresolved comments",
        f"4. {sha[3]} Cleanup after experiment — change 103, ahead of gerrit",
        f"5. {sha[4]} Wip: cache — not pushed",
        f"6. {sha[5]} No footer here — missing Change-Id",
    ]
    assert lines[7:] == [f"chain blocked by {sha[1]} (build failed)"]  # stack_log.next_steps, as the human view ends
    for empty in ("None", "null", "[]", "CR0", "V0", "0 unresolved", "http", "#"):
        assert empty not in out


def test_log_ai_is_far_smaller_than_json(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _ai_stack(stack_repo)
    _code, ai, _err = run_cli(stack_repo, log_main, ["--ai"], monkeypatch, gerrit=store)
    _code, as_json, _err = run_cli(stack_repo, log_main, ["--json"], monkeypatch, gerrit=store)
    assert len(ai) * 5 < len(as_json)


def test_log_ai_names_merged_commits_every_failed_check_and_the_wip_next_step(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both views end with the same next: lines (stack_log.next_steps), the WIP advice among them."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict[str, Any]] = [
        {"status": "MERGED", "submittable": False},
        {"verified": -1, "submittable": False},
        {"work_in_progress": True, "submittable": False},
        {},
    ]
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    failed = [{"state": "FAILED", "checker_name": name} for name in ("unit-tests", "lint")]
    store = ChangeStore(details, checks={f"testproj~main~{rows[1].change_id}": failed})
    write_rebase_head(web_stack_repo, "feature")  # a note on stderr, which --ai must leave uncoloured too
    code, out, err = run_cli(web_stack_repo, log_main, ["--ai", "--color", "always"], monkeypatch, gerrit=store)
    assert code == 0, err
    assert "rebase is in progress" in err
    assert err == strip_ansi(err)
    lines = out.splitlines()
    assert lines[1] == f"1. {rows[0].short_sha} Refactor parser init — change 100, V+1, CR+2, merged"
    assert lines[2].endswith("— change 101, V-1, CR+2, build failed (unit-tests, lint)")
    assert lines[3].startswith(f"3. {rows[2].short_sha} test! temporary experiment — change 102, V+1, CR+2, WIP")
    # The WIP change is the ``test!`` commit, above the ready boundary: only --all reaches it.
    wip_step = "next: 1 WIP change on Gerrit; ready them with `ger push --all --ready`"
    assert wip_step in lines
    _code, human, _err = run_cli(web_stack_repo, log_main, ["--color", "never"], monkeypatch, gerrit=store)
    next_lines = [line for line in human.splitlines() if line.startswith(("next: ", "chain blocked "))]
    assert next_lines == lines[5:]
    assert wip_step in next_lines
