# Spec: docu/spec/commands/sha-change-id.md
# Covers: change-id lookup, duplicate detection, --fix, malformed footer

from __future__ import annotations

import io
import logging
import shutil
import sys
from pathlib import Path

import pytest

from gerrit_workflow_tools.cli.commands.change_id import main as gcid_main
from gerrit_workflow_tools.cli.common import ExitCode
from gerrit_workflow_tools.core.git.run import git, git_out
from gerrit_workflow_tools.core.stack.change_id import (
    CHANGE_ID_FOOTER_RE,
    append_change_id_trailer,
    extract_valid_change_id,
    parse_change_id_footer,
    split_change_id_footer,
)
from tests.conftest import run_cli
from tests.fixtures import GCID_CLI_CHANGE_IDS, _cid, finalize_git_template


# Tip / parent Change-Ids for :func:`tests.fixtures.make_gcid_cli_repo` (newest first in ``git log`` ranges).
_HEAD_CID = GCID_CLI_CHANGE_IDS[2]
_PARENT_CID = GCID_CLI_CHANGE_IDS[1]


def _make_repo_no_change_id_footer(path: Path) -> Path:
    env = {
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    path.mkdir(parents=True, exist_ok=True)
    git("init", "-b", "main", cwd=path, env=env)
    (path / "README.md").write_text("x\n", encoding="utf-8")
    git("add", "README.md", cwd=path, env=env)
    git("commit", "-m", "no change-id footer here", cwd=path, env=env)
    return path


def _make_repo_malformed_change_id_last_line(path: Path) -> Path:
    env = {
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    path.mkdir(parents=True, exist_ok=True)
    git("init", "-b", "main", cwd=path, env=env)
    (path / "README.md").write_text("x\n", encoding="utf-8")
    git("add", "README.md", cwd=path, env=env)
    git(
        "commit",
        "-m",
        "subject\n\nChange-Id: Ibad",
        cwd=path,
        env=env,
    )
    return path


def _make_repo_change_id_not_last_line(path: Path) -> Path:
    env = {
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    path.mkdir(parents=True, exist_ok=True)
    git("init", "-b", "main", cwd=path, env=env)
    (path / "README.md").write_text("x\n", encoding="utf-8")
    git("add", "README.md", cwd=path, env=env)
    cid = "I" + "a" * 40
    git(
        "commit",
        "-m",
        f"subject\n\nChange-Id: {cid}\n\nSigned-off-by: test@example.com",
        cwd=path,
        env=env,
    )
    return path


def _make_stack_repo_for_fix(path: Path) -> Path:
    env = {
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    path.mkdir(parents=True, exist_ok=True)
    git("init", "-b", "main", cwd=path, env=env)
    (path / "README.md").write_text("base\n", encoding="utf-8")
    git("add", "README.md", cwd=path, env=env)
    git("commit", "-m", "base", cwd=path, env=env)

    git("checkout", "-b", "feature", cwd=path, env=env)

    (path / "a.txt").write_text("a\n", encoding="utf-8")
    git("add", "a.txt", cwd=path, env=env)
    git("commit", "-m", "first commit without footer", cwd=path, env=env)

    (path / "b.txt").write_text("b\n", encoding="utf-8")
    git("add", "b.txt", cwd=path, env=env)
    git(
        "commit",
        "-m",
        "second commit footer not last\n\nChange-Id: I" + "e" * 40 + "\n\nSigned-off-by: test@example.com",
        cwd=path,
        env=env,
    )

    keep = "I" + "f" * 40
    (path / "c.txt").write_text("c\n", encoding="utf-8")
    git("add", "c.txt", cwd=path, env=env)
    git("commit", "-m", f"third commit keep\n\nChange-Id: {keep}", cwd=path, env=env)
    git("branch", "--set-upstream-to", "main", "feature", cwd=path, env=env, check=False)
    return path


@pytest.fixture(scope="session")
def _fix_repo_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    repo = _make_stack_repo_for_fix(tmp_path_factory.mktemp("tpl_gcid_fix") / "repo")
    finalize_git_template(repo)
    return repo


@pytest.fixture
def fix_repo(tmp_path: Path, _fix_repo_template: Path) -> Path:
    """Stack whose commits lack a Change-Id, or carry one that is not the last line."""
    return shutil.copytree(_fix_repo_template, tmp_path / "fix")


def _stack_bodies(repo: Path) -> list[str]:
    raw = git_out("log", "--reverse", "main..HEAD", "--format=%B%x1f", cwd=repo)
    return [chunk for chunk in raw.split("\x1f") if chunk.strip()]


# --- Pure helpers ---


def test_extract_valid_change_id_last_line_only():
    cid = "I" + "b" * 40
    assert extract_valid_change_id(f"title\n\nChange-Id: {cid}\n") == cid
    assert extract_valid_change_id(f"title\n\nChange-Id: {cid}") == cid


def test_extract_valid_change_id_not_on_last_line():
    cid = "I" + "c" * 40
    msg = f"title\n\nChange-Id: {cid}\n\nSigned-off-by: x\n"
    assert extract_valid_change_id(msg) is None


def test_extract_valid_change_id_missing():
    assert extract_valid_change_id("only a subject") is None


def test_change_id_regex_full_line():
    m = CHANGE_ID_FOOTER_RE.match("Change-Id: I" + "d" * 40)
    assert m is not None
    assert m.group(1) == "I" + "d" * 40


def test_gcid_help(gcid_cli_repo, monkeypatch):
    code, out, _err = run_cli(gcid_cli_repo, gcid_main, ["--help"], monkeypatch, catch_sys_exit=True)
    assert code == 0
    assert "REV_OR_RANGE" in out


# --- CLI: synthetic three-commit repo (``gcid_cli_repo``) ---


def test_gcid_defaults_to_head(gcid_cli_repo, monkeypatch):
    code, out, err = run_cli(gcid_cli_repo, gcid_main, [], monkeypatch)
    assert code == 0
    assert err == ""
    assert out.strip() == _HEAD_CID


def test_gcid_range_two_commits_order(gcid_cli_repo, monkeypatch):
    code, out, err = run_cli(
        gcid_cli_repo,
        gcid_main,
        ["HEAD~2..HEAD"],
        monkeypatch,
    )
    assert code == 0
    assert err == ""
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert lines == [_PARENT_CID, _HEAD_CID]


def test_gcid_invalid_ref(gcid_cli_repo, monkeypatch):
    code, out, err = run_cli(
        gcid_cli_repo,
        gcid_main,
        ["not-a-valid-ref-99999999"],
        monkeypatch,
    )
    assert code == ExitCode.NOT_FOUND
    assert out == ""
    assert "git" in err.lower() or "unknown" in err.lower() or err.strip()


def test_gcid_verbose(gcid_cli_repo, monkeypatch):
    code, out, _err = run_cli(gcid_cli_repo, gcid_main, ["--debug-log", "HEAD"], monkeypatch)
    assert code == 0
    assert _HEAD_CID in out


def test_gcid_vv_logs_git_subprocess(gcid_cli_repo, monkeypatch):
    """With --debug-log, git_run logs each subprocess at DEBUG on the package logger (propagate=False)."""
    buf = io.StringIO()
    extra = logging.StreamHandler(buf)
    extra.setLevel(logging.DEBUG)
    pkg = logging.getLogger("gerrit_workflow_tools")
    pkg.addHandler(extra)
    pkg.setLevel(logging.DEBUG)
    try:
        monkeypatch.chdir(gcid_cli_repo)
        out_buf = io.StringIO()
        monkeypatch.setattr(sys, "stdout", out_buf)
        monkeypatch.setattr(sys, "stderr", io.StringIO())
        code = gcid_main(["--debug-log", "HEAD"])
    finally:
        pkg.removeHandler(extra)
    assert code == 0
    assert _HEAD_CID in out_buf.getvalue()
    assert "run: git" in buf.getvalue()


# --- CLI: --start-at-remote (stack_repo: main + feature with 4 commits) ---


def test_gcid_start_at_remote_lists_stack_oldest_first(stack_repo, monkeypatch):
    code, out, err = run_cli(stack_repo, gcid_main, ["--start-at-remote"], monkeypatch)
    assert code == 0
    assert err == ""
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    assert lines == [_cid("1"), _cid("2"), _cid("3"), _cid("4")]


def test_gcid_start_at_remote_end_ref(stack_repo, monkeypatch):
    code, out, err = run_cli(stack_repo, gcid_main, ["--start-at-remote", "HEAD~2"], monkeypatch)
    assert code == 0
    assert err == ""
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    assert lines == [_cid("1"), _cid("2")]


def test_gcid_start_at_remote_range_ignores_left_endpoint(stack_repo, monkeypatch):
    """``--start-at-remote`` uses upstream_tip..RIGHT (same stack window as default `ger log`)."""
    full = run_cli(stack_repo, gcid_main, ["--start-at-remote"], monkeypatch)
    ranged = run_cli(stack_repo, gcid_main, ["--start-at-remote", "HEAD~3..HEAD"], monkeypatch)
    assert full[0] == 0 and ranged[0] == 0
    assert full[1] == ranged[1]


def test_gcid_start_at_remote_change_id_passthrough(stack_repo, monkeypatch):
    cid = _cid("4")
    code, out, err = run_cli(stack_repo, gcid_main, ["--start-at-remote", cid], monkeypatch)
    assert code == 0
    assert err == ""
    assert out.strip() == cid


# --- CLI: --check ---


def test_gcid_check_ok(stack_repo, monkeypatch):
    code, out, err = run_cli(stack_repo, gcid_main, ["--check"], monkeypatch)
    assert code == 0
    assert out == ""
    assert err == ""


def test_gcid_check_fails_on_dup(dup_repo, monkeypatch):
    code, out, err = run_cli(dup_repo, gcid_main, ["--check"], monkeypatch)
    assert code == ExitCode.DUPLICATE_CHANGE_ID
    assert out == ""
    assert "duplicate" in err.lower()


def test_gcid_check_reports_every_issue_oldest_first(stack_repo, monkeypatch):
    """Show what you can: one line per bad commit, not just the newest one."""
    git("commit", "--allow-empty", "-q", "--no-verify", "-m", "no footer", cwd=stack_repo)
    git("commit", "--allow-empty", "-q", "--no-verify", "-m", "garbage\n\nChange-Id: Ibad", cwd=stack_repo)
    code, out, err = run_cli(stack_repo, gcid_main, ["--check"], monkeypatch)
    assert code == ExitCode.MISSING_CHANGE_ID
    assert out == ""
    lines = err.strip().splitlines()
    assert len(lines) == 2, err
    assert all(line.startswith("error: commit ") for line in lines), "every issue its own error line"
    assert lines[0].endswith("no Change-Id in commit message")
    assert lines[1].endswith("invalid Change-Id: 'Ibad'")


def test_gcid_check_rejects_change_id_arg(stack_repo, monkeypatch):
    cid = _cid("4")
    code, out, err = run_cli(stack_repo, gcid_main, ["--check", cid], monkeypatch)
    assert code == ExitCode.USAGE
    assert out == ""
    assert "full current stack" in err or "REV_OR_RANGE" in err


# --- CLI: synthetic repos ---


def test_gcid_missing_change_id_exits_missing_change_id(tmp_path, monkeypatch):
    repo = _make_repo_no_change_id_footer(tmp_path / "r")
    code, out, err = run_cli(repo, gcid_main, ["HEAD"], monkeypatch)
    assert code == ExitCode.MISSING_CHANGE_ID
    assert out == ""
    assert "no Change-Id" in err


def test_gcid_change_id_not_last_line_exits_missing_change_id(tmp_path, monkeypatch):
    repo = _make_repo_change_id_not_last_line(tmp_path / "r2")
    code, _out, err = run_cli(repo, gcid_main, ["HEAD"], monkeypatch)
    assert code == ExitCode.MISSING_CHANGE_ID
    assert "no Change-Id" in err


def test_gcid_malformed_change_id_reports_invalid_not_missing(tmp_path, monkeypatch):
    """A garbage footer must be reported as invalid, not as absent.

    ``ger change-id`` used to extract strictly, so a malformed value came back as ``None``
    and was indistinguishable from having no footer at all -- while ``ger push``, which
    kept the raw value, correctly called the same commit malformed.
    """
    repo = _make_repo_malformed_change_id_last_line(tmp_path / "r3")
    code, _out, err = run_cli(repo, gcid_main, ["HEAD"], monkeypatch)
    assert code == ExitCode.MISSING_CHANGE_ID
    assert "invalid Change-Id" in err
    assert "no Change-Id" not in err


def test_gcid_string_that_is_not_change_id_tries_git(gcid_cli_repo, monkeypatch):
    """Too-short I… is not passthrough; git log fails for unknown object."""
    bad = "I" + "a" * 39
    code, out, _err = run_cli(gcid_cli_repo, gcid_main, [bad], monkeypatch)
    assert code == ExitCode.NOT_FOUND
    assert out == ""


def test_gcid_fix_assigns_missing_and_not_last_line(fix_repo, monkeypatch):
    repo = fix_repo
    code, out, err = run_cli(repo, gcid_main, ["--fix"], monkeypatch)
    assert code == 0
    assert out == ""
    assert '1/2 Fixed "first commit without footer"' in err
    assert '2/2 Fixed "second commit footer not last"' in err
    assert err.count("Fixed ") == 2

    bodies = _stack_bodies(repo)
    assert len(bodies) == 3
    for body in bodies:
        assert extract_valid_change_id(body) is not None

    second = bodies[1]
    assert "Signed-off-by: test@example.com" in second
    assert second.count("Change-Id:") == 1

    check_code, check_out, check_err = run_cli(repo, gcid_main, ["--check"], monkeypatch)
    assert check_code == 0
    assert check_out == ""
    assert check_err == ""


def test_gcid_fix_skips_commit_with_valid_last_line_change_id(fix_repo, monkeypatch):
    repo = fix_repo
    before = _stack_bodies(repo)
    assert "Change-Id: I" + "f" * 40 in before[2]

    code, out, err = run_cli(repo, gcid_main, ["--fix"], monkeypatch)
    assert code == 0
    assert out == ""
    assert '1/2 Fixed "first commit without footer"' in err
    assert '2/2 Fixed "second commit footer not last"' in err
    assert err.count("Fixed ") == 2

    after = _stack_bodies(repo)
    assert "Change-Id: I" + "f" * 40 in after[2]
    assert after[2].count("Change-Id:") == 1


def test_gcid_fix_gives_the_newer_of_two_duplicates_a_new_change_id(fix_repo, monkeypatch):
    """A copied commit carries another's Change-Id: --fix renews the newer one, with no hook needed."""
    repo = fix_repo
    taken = "I" + "f" * 40
    git("commit", "-q", "--allow-empty", "-m", f"a copy\n\nChange-Id: {taken}", cwd=repo)
    code, _out, err = run_cli(repo, gcid_main, ["--fix"], monkeypatch)
    assert code == 0, err
    assert 'Fixed "a copy"' in err
    after = _stack_bodies(repo)
    assert f"Change-Id: {taken}" in after[2], "the older one keeps it"
    assert f"Change-Id: {taken}" not in after[-1] and "Change-Id: I" in after[-1]


def test_gcid_fix_rejects_check_combo(stack_repo, monkeypatch):
    code, out, err = run_cli(stack_repo, gcid_main, ["--fix", "--check"], monkeypatch)
    assert code == 2
    assert out == ""
    assert "cannot be combined" in err


def test_gcid_fix_allows_dirty_tree(fix_repo, monkeypatch):
    repo = fix_repo
    dirty = repo / "dirty.txt"
    dirty.write_text("dirty\n", encoding="utf-8")
    code, out, err = run_cli(repo, gcid_main, ["--fix"], monkeypatch)
    assert code == 0
    assert out == ""
    assert "clean working tree" not in err
    assert err.count("Fixed ") == 2
    assert dirty.read_text() == "dirty\n"


def test_extract_valid_change_id_accepts_uppercase_hex_and_lowercase_label() -> None:
    """The footer parser must agree with the project's own definition of a valid Change-Id.

    validate_change_id_value, change_resolution and the REST layer all treat Change-Ids
    case-insensitively; the old footer parser did not, so ``ger change-id`` reported
    "no Change-Id" for commits ``ger push`` considered perfectly valid.
    """
    upper = "I" + "A" * 40
    assert extract_valid_change_id("title\n\nChange-Id: " + upper) == upper
    lower_label = "I" + "a" * 40
    assert extract_valid_change_id("title\n\nchange-id: " + lower_label) == lower_label


def test_malformed_footer_is_extracted_raw_but_not_valid() -> None:
    """Extraction and validation are separate, so malformed can be told from missing."""
    msg = "title\n\nChange-Id: garbage"
    assert parse_change_id_footer(msg) == "garbage"
    assert extract_valid_change_id(msg) is None
    assert parse_change_id_footer("title only") is None


def test_gcid_empty_range_says_so_on_stderr(gcid_cli_repo, monkeypatch):
    code, out, err = run_cli(gcid_cli_repo, gcid_main, ["HEAD..HEAD"], monkeypatch)
    assert code == 0
    assert out == ""
    assert "(no commits in range)" in err


_CID = "I0123456789abcdef0123456789abcdef01234567"


def test_split_change_id_footer_takes_the_footer_out_and_append_puts_it_back_as_the_last_trailer() -> None:
    assert split_change_id_footer(f"Fix it\n\nChange-Id: {_CID}\n") == ("Fix it", _CID)
    assert split_change_id_footer(f"Fix it\n\nBug: 12\nSigned-off-by: Me\nChange-Id: {_CID}") == (
        "Fix it\n\nBug: 12\nSigned-off-by: Me",
        _CID,
    )
    # Not the last line, or malformed: no footer to take out, the message as it is.
    assert split_change_id_footer(f"Fix it\n\nChange-Id: {_CID}\nSigned-off-by: Me") == (
        f"Fix it\n\nChange-Id: {_CID}\nSigned-off-by: Me",
        None,
    )
    assert split_change_id_footer("Fix it\n\nChange-Id: garbage") == ("Fix it\n\nChange-Id: garbage", None)

    assert append_change_id_trailer("Fix it", _CID) == f"Fix it\n\nChange-Id: {_CID}"
    assert append_change_id_trailer("Fix: it\n", _CID) == f"Fix: it\n\nChange-Id: {_CID}", "the subject is no trailer"
    assert (
        append_change_id_trailer("Fix it\n\nWhy: because, really.", _CID)
        == f"Fix it\n\nWhy: because, really.\nChange-Id: {_CID}"
    )
    assert (
        append_change_id_trailer("Fix it\n\nWhy it matters.", _CID) == f"Fix it\n\nWhy it matters.\n\nChange-Id: {_CID}"
    )
    for message in (f"Fix it\n\nChange-Id: {_CID}", f"Fix it\n\nBody.\n\nBug: 12\nChange-Id: {_CID}"):
        text, change_id = split_change_id_footer(message)
        assert change_id is not None
        assert append_change_id_trailer(text, change_id) == message


def test_gcid_range_prints_the_good_and_reports_every_bad_commit_as_check_does(stack_repo, monkeypatch):
    """A range never drops a commit silently: each bad one is named, as --check names it."""
    git("commit", "--allow-empty", "-q", "--no-verify", "-m", "no footer", cwd=stack_repo)
    git("commit", "--allow-empty", "-q", "--no-verify", "-m", "garbage\n\nChange-Id: Ibad", cwd=stack_repo)
    code, out, err = run_cli(stack_repo, gcid_main, ["HEAD~3..HEAD"], monkeypatch)
    _check_code, _check_out, check_err = run_cli(stack_repo, gcid_main, ["--check"], monkeypatch)
    assert code == ExitCode.MISSING_CHANGE_ID
    assert out.strip() == _cid("4")
    assert err == check_err


def test_gcid_check_says_all_is_well_on_a_terminal(stack_repo, monkeypatch):
    import io
    import sys

    class _Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.chdir(stack_repo)
    out = _Terminal()
    monkeypatch.setattr(sys, "stdout", out)
    assert gcid_main(["--check"]) == 0
    assert out.getvalue().strip() == "4 commits, all Change-Ids valid"
