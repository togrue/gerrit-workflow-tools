"""Tests for rebase_enricher (GIT_SEQUENCE_EDITOR wrapper) and cli_rebase."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.gerrit.rest import GerritApiError
from gerrit_workflow_tools.core.git.run import git, git_out
from gerrit_workflow_tools.core.run_context import RunContext
from gerrit_workflow_tools.core.stack.local_stack import Commit
from tests.change_store import ChangeStore
from tests.cli_gerrit_mocks import (
    build_details_by_change_id,
    stack_rows_mb_to_head,
)
from tests.helpers import plain_git, write_rebase_head


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_todo(rows: list[Commit] | list[tuple[str, str, str, str]]) -> str:
    """Minimal rebase todo from stack rows (Commit or legacy 4-tuples) — oldest-first."""
    lines: list[str] = []
    for row in rows:
        if isinstance(row, Commit):
            lines.append(f"pick {row.short_sha} {row.subject}\n")
        else:
            _, short, subject, _ = row
            lines.append(f"pick {short} {subject}\n")
    lines.append("\n# Rebase a1b2c3..d4e5f6 onto a1b2c3 (N commands)\n# ...\n")
    return "".join(lines)


def _store(details: dict, *, web_base: str = "https://g.example") -> ChangeStore:
    """A ChangeStore the enricher can be handed directly (no patching, no Gerrit config)."""
    return ChangeStore(details, web_base=web_base)


class _FailingStore(ChangeStore):
    """A GerritRest whose queries fail, for the degraded-enrichment path."""

    def query_changes(self, query: str, *, n: int = 25, options: list[str] | None = None):
        raise GerritApiError("timeout")


# ---------------------------------------------------------------------------
# Format helpers (unit)
# ---------------------------------------------------------------------------


def test_fmt_verified_all_variants():
    from gerrit_workflow_tools.render.status_fmt import verified_token

    assert verified_token(1) == "v+1"
    assert verified_token(2) == "v+1"
    assert verified_token(-1) == "v-1"
    assert verified_token(-2) == "v-1"
    assert verified_token(0) == "v0 "
    assert verified_token(None) == "v? "
    assert len(verified_token(1)) == 3
    assert len(verified_token(None)) == 3


def test_fmt_cr_all_variants():
    from gerrit_workflow_tools.render.status_fmt import code_review_token

    assert code_review_token(2) == "cr+2"
    assert code_review_token(1) == "cr+1"
    assert code_review_token(0) == "cr0 "
    assert code_review_token(-1) == "cr-1"
    assert code_review_token(-2) == "cr-2"
    assert code_review_token(None) == "cr? "
    for v in (2, 1, 0, -1, -2, None):
        assert len(code_review_token(v)) == 4


def test_attention_text_variants():
    from gerrit_workflow_tools.core.attention.reasons import annotate_attention
    from gerrit_workflow_tools.core.stack.change_status import LogCommit
    from gerrit_workflow_tools.render.status_fmt import attention_text

    def _commit(**kw) -> LogCommit:
        defaults: dict = {
            "sha": "abc" * 13 + "ab",
            "short_sha": "abc1234",
            "summary": "x",
            "change_id": "I" + "a" * 40,
            "pushed": True,
            "abandoned": False,
            "patchset_status": "active",
            "verified": 1,
            "code_review": 2,
            "comments_unresolved": 0,
            "submittable": True,
        }
        defaults.update(kw)
        commit = LogCommit(**defaults)
        annotate_attention([commit])  # render maps the verdict; production always annotates first
        return commit

    assert attention_text(_commit(change_id=None, pushed=False, patchset_status="absent")) == "missing Change-Id"
    assert attention_text(_commit(abandoned=True)) == "abandoned"
    assert attention_text(_commit(pushed=False, patchset_status="absent")) == "not pushed"
    assert attention_text(_commit(submittable=True)) == "submittable"
    assert attention_text(_commit(verified=-1)) == "build failed"
    assert attention_text(_commit(ci_failures=["Lint"])) == "CI failed: Lint"
    assert "2 unresolved comments" in attention_text(_commit(comments_unresolved=2))
    assert "1 unresolved comment" in attention_text(_commit(comments_unresolved=1))
    # When there are issues, submittable is suppressed
    result = attention_text(_commit(verified=-1, comments_unresolved=1))
    assert "build failed" in result
    assert "unresolved" in result


def test_enriched_subject_truncates_long_summary():
    from gerrit_workflow_tools.cli.rebase.enricher import _SUBJECT_WIDTH, _enriched_subject
    from gerrit_workflow_tools.core.stack.change_status import LogCommit

    long_summary = "x" * (_SUBJECT_WIDTH + 20)
    commit = LogCommit(
        sha="abc" * 13 + "ab",
        short_sha="abc1234",
        summary=long_summary,
        change_id=None,
        pushed=False,
        abandoned=False,
        patchset_status="absent",
        verified=None,
        code_review=None,
        comments_unresolved=0,
    )
    subj = _enriched_subject(commit)
    # Visible subject portion should be capped at SUBJECT_WIDTH chars (includes the truncation char)
    assert "\u2026" in subj  # ellipsis


def test_enriched_subject_missing_change_id():
    from gerrit_workflow_tools.cli.rebase.enricher import _enriched_subject
    from gerrit_workflow_tools.core.attention.reasons import annotate_attention
    from gerrit_workflow_tools.core.stack.change_status import LogCommit

    commit = LogCommit(
        sha="abc" * 13 + "ab",
        short_sha="abc1234",
        summary="wip: local only",
        change_id=None,
        pushed=False,
        abandoned=False,
        patchset_status="absent",
        verified=None,
        code_review=None,
        comments_unresolved=0,
    )
    annotate_attention([commit])
    subj = _enriched_subject(commit)
    assert "-" in subj
    assert "missing Change-Id" in subj


def test_enriched_subject_not_pushed_shows_dash():
    from gerrit_workflow_tools.cli.rebase.enricher import _enriched_subject
    from gerrit_workflow_tools.core.attention.reasons import annotate_attention
    from gerrit_workflow_tools.core.stack.change_status import LogCommit

    commit = LogCommit(
        sha="abc" * 13 + "ab",
        short_sha="abc1234",
        summary="wip: local only",
        change_id="I" + "a" * 40,
        pushed=False,
        abandoned=False,
        patchset_status="absent",
        verified=None,
        code_review=None,
        comments_unresolved=0,
    )
    annotate_attention([commit])
    subj = _enriched_subject(commit)
    assert "-" in subj
    assert "not pushed" in subj


# ---------------------------------------------------------------------------
# _enrich_todo: passthrough cases
# ---------------------------------------------------------------------------


def test_enrich_todo_preserves_comment_and_blank_lines(tmp_path: Path):
    """Comment lines and blank lines are preserved as-is."""
    from gerrit_workflow_tools.cli.rebase.enricher import _enrich_todo

    text = "\n# some comment\n\n"
    with patch.object(Settings, "gerrit_web_url", property(lambda self: None)):
        result = _enrich_todo(text, RunContext.open(tmp_path))

    assert result == text


def test_enrich_todo_passthrough_when_no_commit_lines(tmp_path: Path):
    """If todo has only comment lines (e.g. empty rebase), return unchanged."""
    from gerrit_workflow_tools.cli.rebase.enricher import _enrich_todo

    text = "# pick abc no pick lines here\n"
    with patch.object(Settings, "gerrit_web_url", property(lambda self: "https://g.example")):
        result = _enrich_todo(text, RunContext.open(tmp_path))

    assert result == text


# ---------------------------------------------------------------------------
# _enrich_todo: enrichment with real repo + mocked Gerrit
# ---------------------------------------------------------------------------


def test_enrich_todo_annotates_with_gerrit_status(stack_repo: Path):
    """Happy path: each pick line gets v+1 cr+2 etc. from the mocked Gerrit API."""
    from gerrit_workflow_tools.cli.rebase.enricher import _enrich_todo

    rows = stack_rows_mb_to_head(stack_repo)
    details = build_details_by_change_id(rows)
    text = _make_todo(rows)

    result = _enrich_todo(text, RunContext.open(stack_repo, gerrit=_store(details)))

    # Each original pick line must now contain enriched subject markers.
    for c in rows:
        assert f"pick {c.short_sha} # " in result

    # Default mock data: verified=+1, cr=+2, submittable=True.
    assert "v+1" in result
    assert "cr+2" in result
    assert "submittable" in result

    # Original comment / blank lines must survive.
    assert "# Rebase a1b2c3" in result


def test_the_todo_says_what_ger_log_says_with_a_legend_and_the_ready_boundary(stack_repo: Path, monkeypatch) -> None:
    """Each line's hints are its `ger log` row's; one comment line says what the tokens mean."""
    from gerrit_workflow_tools.cli.commands.log import main as log_main
    from gerrit_workflow_tools.cli.rebase.enricher import _enrich_todo
    from tests.conftest import run_cli

    git("config", "ger.webUrl", "https://g.example", cwd=stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    store = _store(build_details_by_change_id(rows, per_index_overrides=[{}, {"cr": -2, "submittable": False}]))
    result = _enrich_todo(_make_todo(rows), RunContext.open(stack_repo, gerrit=store))
    # -v: every hint, as the todo has them; the first column is the Change-Id prefix there.
    _code, log_out, _err = run_cli(stack_repo, log_main, ["--color", "never", "-v"], monkeypatch, gerrit=store)
    in_log = {line.split()[0]: line.rsplit("  # ", 1)[1] for line in log_out.splitlines() if "  # " in line}
    in_log = {next(r.short_sha for r in rows if (r.change_id or "").startswith(k)): v for k, v in in_log.items()}
    in_todo = {line.split()[1]: line.rsplit("  # ", 1)[1] for line in result.splitlines() if line.startswith("pick ")}
    assert in_todo == in_log and "review issues" in in_todo[rows[1].short_sha]
    lines = result.splitlines()
    # `test! temporary experiment` is the ready boundary, as in `ger log`.
    assert lines[2] == "# ---- ready boundary: `ger push` sends the commits above ----"
    assert lines[3].startswith(f"pick {rows[2].short_sha} ")
    assert lines[len(rows) + 1] == "# p pushed · v/cr Verified/Code-Review vote (? none yet) · com unresolved comments"


def test_enrich_todo_unresolved_comments_shown(stack_repo: Path):
    from gerrit_workflow_tools.cli.rebase.enricher import _enrich_todo

    rows = stack_rows_mb_to_head(stack_repo)
    details = build_details_by_change_id(rows, per_index_overrides=[{"unresolved_comment_count": 3}])
    text = _make_todo(rows)

    result = _enrich_todo(text, RunContext.open(stack_repo, gerrit=_store(details)))

    assert "com" in result
    assert "unresolved comment" in result


def test_enrich_todo_build_failed_shown(stack_repo: Path):
    from gerrit_workflow_tools.cli.rebase.enricher import _enrich_todo

    rows = stack_rows_mb_to_head(stack_repo)
    details = build_details_by_change_id(rows, per_index_overrides=[{"verified": -1}])
    text = _make_todo(rows)

    result = _enrich_todo(text, RunContext.open(stack_repo, gerrit=_store(details)))

    assert "v-1" in result
    assert "build failed" in result


def test_enrich_todo_on_gerrit_api_error_degrades_gracefully(stack_repo: Path):
    """When the Gerrit API is unreachable, fetch_gerrit_data catches the error internally
    and returns commits as absent/not-pushed rather than raising.  The enricher should
    still succeed and annotate each line with the degraded status."""
    from gerrit_workflow_tools.cli.rebase.enricher import _enrich_todo

    rows = stack_rows_mb_to_head(stack_repo)
    text = _make_todo(rows)

    result = _enrich_todo(text, RunContext.open(stack_repo, gerrit=_FailingStore({})))

    # Must not raise; each pick line must still be enriched (degraded to not-pushed).
    for c in rows:
        assert f"pick {c.short_sha} # " in result
    assert "not pushed" in result


# ---------------------------------------------------------------------------
# main: end-to-end (editor mocked out)
# ---------------------------------------------------------------------------


def test_main_enriches_todo_and_launches_editor(tmp_path: Path, stack_repo: Path, monkeypatch):
    """main() writes the enriched text returned by _enrich_todo and opens the editor."""
    from gerrit_workflow_tools.cli.rebase.enricher import main as enricher_main

    rows = stack_rows_mb_to_head(stack_repo)
    todo = tmp_path / "git-rebase-todo"
    todo.write_text(_make_todo(rows), encoding="utf-8")
    enriched_text = "pick abc1234 # enriched subject  p v+1 cr+2     # submittable\n"

    monkeypatch.chdir(stack_repo)
    # GIT_EDITOR set so _resolve_editor returns without a git-config call.
    monkeypatch.setenv("GIT_EDITOR", "vim")
    mock_run = MagicMock(return_value=MagicMock(returncode=0))

    # Mock _enrich_todo to avoid real Gerrit/git calls; only subprocess.run
    # (the editor launch) remains, which is the thing we want to test here.
    with (
        patch("gerrit_workflow_tools.cli.rebase.enricher.Settings.from_cwd", return_value=Settings.from_map({})),
        patch("gerrit_workflow_tools.cli.rebase.enricher._enrich_todo", return_value=enriched_text),
        patch("gerrit_workflow_tools.core.git.editor.subprocess.run", mock_run),
    ):
        code = enricher_main(["_", str(todo)])

    assert code == 0
    assert todo.read_text(encoding="utf-8") == enriched_text

    mock_run.assert_called_once()
    cmd = mock_run.call_args[0][0]
    assert "vim" in cmd
    assert str(todo) in cmd


def test_main_on_gerrit_error_prepends_comment_and_still_opens_editor(tmp_path: Path, stack_repo: Path, monkeypatch):
    """When _enrich_todo raises, main() prepends an error comment and opens the editor
    with the original (unenriched) todo — the rebase can still proceed."""
    from gerrit_workflow_tools.cli.rebase.enricher import main as enricher_main
    from gerrit_workflow_tools.core.gerrit.rest import GerritApiError

    rows = stack_rows_mb_to_head(stack_repo)
    todo = tmp_path / "git-rebase-todo"
    original_text = _make_todo(rows)
    todo.write_text(original_text, encoding="utf-8")

    monkeypatch.chdir(stack_repo)
    monkeypatch.setenv("GIT_EDITOR", "vim")
    mock_run = MagicMock(return_value=MagicMock(returncode=0))

    with (
        patch("gerrit_workflow_tools.cli.rebase.enricher.Settings.from_cwd", return_value=Settings.from_map({})),
        patch(
            "gerrit_workflow_tools.cli.rebase.enricher._enrich_todo",
            side_effect=GerritApiError("connection refused"),
        ),
        patch("gerrit_workflow_tools.core.git.editor.subprocess.run", mock_run),
    ):
        code = enricher_main(["_", str(todo)])

    assert code == 0
    text = todo.read_text(encoding="utf-8")

    # Error comment must appear at the top.
    assert text.startswith("# ger rebase:")
    assert "enrichment failed" in text

    # Original pick lines must be intact (unenriched fallback).
    for c in rows:
        assert f"pick {c.short_sha} {c.subject}" in text

    # Editor was still launched despite the error.
    mock_run.assert_called_once()


def test_main_returns_editor_exit_code(tmp_path: Path, stack_repo: Path, monkeypatch):
    from gerrit_workflow_tools.cli.rebase.enricher import main as enricher_main

    rows = stack_rows_mb_to_head(stack_repo)
    details = build_details_by_change_id(rows)
    todo = tmp_path / "git-rebase-todo"
    todo.write_text(_make_todo(rows), encoding="utf-8")

    monkeypatch.chdir(stack_repo)
    monkeypatch.setenv("GIT_EDITOR", "vim")
    mock_run = MagicMock(return_value=MagicMock(returncode=42))

    with patch("gerrit_workflow_tools.core.git.editor.subprocess.run", mock_run):
        code = enricher_main(["_", str(todo)], gerrit=_store(details))

    assert code == 42


def test_main_missing_args_returns_1():
    from gerrit_workflow_tools.cli.rebase.enricher import main as enricher_main

    assert enricher_main(["_"]) == 1


# ---------------------------------------------------------------------------
# Editor resolution
# ---------------------------------------------------------------------------


def test_resolve_editor_prefers_the_rebase_editor_variable(tmp_path: Path, monkeypatch):
    from gerrit_workflow_tools.cli.rebase.enricher import _resolve_editor

    monkeypatch.setenv("GREBASE_EDITOR", "myeditor")
    monkeypatch.setenv("GIT_EDITOR", "other")
    assert _resolve_editor(tmp_path) == "myeditor"


def test_resolve_editor_falls_back_to_git_editor(tmp_path: Path, monkeypatch):
    from gerrit_workflow_tools.core.git.editor import resolve_git_editor

    monkeypatch.delenv("GREBASE_EDITOR", raising=False)
    monkeypatch.setenv("GIT_EDITOR", "nano")
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.delenv("EDITOR", raising=False)
    assert resolve_git_editor(tmp_path) == "nano"


def test_resolve_editor_falls_back_to_editor_env(tmp_path: Path, monkeypatch):
    from gerrit_workflow_tools.core.git.editor import resolve_git_editor

    monkeypatch.delenv("GREBASE_EDITOR", raising=False)
    monkeypatch.delenv("GIT_EDITOR", raising=False)
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setenv("EDITOR", "emacs")
    assert resolve_git_editor(tmp_path) == "emacs"


def test_resolve_editor_vi_fallback(tmp_path: Path, monkeypatch):
    from gerrit_workflow_tools.core.git.editor import resolve_git_editor

    for var in ("GREBASE_EDITOR", "GIT_EDITOR", "VISUAL", "EDITOR"):
        monkeypatch.delenv(var, raising=False)
    settings = Settings.from_map({})
    assert resolve_git_editor(tmp_path, settings=settings) == "vi"


# ---------------------------------------------------------------------------
# cli_rebase
# ---------------------------------------------------------------------------

# subprocess.run is a global — patching it via the module affects git/run.py
# too. Use a smart fake that only intercepts the "git rebase -i" launch and
# forwards all other calls (rev-parse, config reads, …) to the real subprocess.
_real_subprocess_run = subprocess.run


def _make_rebase_interceptor(captured: dict):
    """Return a fake subprocess.run that intercepts only ``git rebase -i …``."""

    def fake_run(cmd, **kwargs):
        if plain_git(cmd)[:3] == ["git", "rebase", "-i"]:
            captured["cmd"] = plain_git(cmd)
            captured["env"] = kwargs.get("env", {})
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return _real_subprocess_run(cmd, **kwargs)

    return fake_run


def test_cli_rebase_sets_sequence_editor_env(stack_repo: Path, monkeypatch):
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main

    captured: dict = {}
    monkeypatch.chdir(stack_repo)
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        code = rebase_main([])

    assert code == 0
    assert "GIT_SEQUENCE_EDITOR" in captured["env"]
    assert "gerrit_workflow_tools.cli.rebase.enricher" in captured["env"]["GIT_SEQUENCE_EDITOR"]


def test_cli_rebase_passes_merge_base_to_git(stack_repo: Path, monkeypatch):
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main
    from gerrit_workflow_tools.core.stack.local_stack import merge_base_with_target

    monkeypatch.chdir(stack_repo)
    expected_base, _, _ = merge_base_with_target(stack_repo)

    captured: dict = {}
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        code = rebase_main([])

    assert code == 0
    assert captured["cmd"] == ["git", "rebase", "-i", expected_base]


def test_cli_rebase_refuses_while_a_rebase_is_stopped(stack_repo: Path, monkeypatch):
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main

    git("checkout", "--detach", "HEAD", cwd=stack_repo)
    write_rebase_head(stack_repo, "feature")

    captured: dict = {}
    monkeypatch.chdir(stack_repo)
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        code = rebase_main([])

    assert code == 2  # USAGE
    assert "cmd" not in captured


def test_cli_rebase_uses_given_rev(stack_repo: Path, monkeypatch):
    """When REV is given, it is resolved and passed as the rebase base."""
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main

    rows = stack_rows_mb_to_head(stack_repo)
    target_sha = rows[0].sha  # Full SHA of the first (oldest) stack commit.

    captured: dict = {}
    monkeypatch.chdir(stack_repo)
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        code = rebase_main([rows[0].short_sha])  # pass short SHA; resolve_stack_changeish expands it

    assert code == 0
    assert captured["cmd"][-1] == target_sha


def test_cli_rebase_accepts_a_gerrit_change_number(stack_repo: Path, monkeypatch):
    """`ger rebase change:<n>` now resolves. It could not before: cli_rebase passed no Gerrit
    implementation, so every by-number changeish failed with 'without a Gerrit client'."""
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main
    from gerrit_workflow_tools.core.git.run import git_out
    from gerrit_workflow_tools.core.stack.change_id import extract_valid_change_id
    from tests.change_store import ChangeStore
    from tests.cli_gerrit_mocks import change_info_for_sha

    rows = stack_rows_mb_to_head(stack_repo)
    target_sha = rows[0].sha
    cid = extract_valid_change_id(git_out("log", "-1", "--format=%B", target_sha, cwd=stack_repo))
    assert cid
    ch = change_info_for_sha(target_sha, cid, number=8181)

    captured: dict = {}
    monkeypatch.chdir(stack_repo)
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        code = rebase_main(["change:8181"], gerrit=ChangeStore({str(ch["id"]): ch}))

    assert code == 0
    assert captured["cmd"][-1] == target_sha


def test_cli_rebase_does_not_require_the_base_to_be_in_the_stack(stack_repo: Path, monkeypatch):
    """REV is the commit to rebase *from*, so unlike `ger edit` it may sit below the stack."""
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main
    from gerrit_workflow_tools.core.git.run import git_out

    upstream_tip = git_out("rev-parse", "@{upstream}", cwd=stack_repo)
    captured: dict = {}
    monkeypatch.chdir(stack_repo)
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        code = rebase_main([upstream_tip])

    assert code == 0
    assert captured["cmd"][-1] == upstream_tip


def test_cli_rebase_debug_log_sets_env_flag(stack_repo: Path, monkeypatch):
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main

    captured: dict = {}
    monkeypatch.chdir(stack_repo)
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        rebase_main(["--debug-log"])

    assert captured.get("env", {}).get("GREBASE_DEBUG_LOG") == "1"


def test_cli_rebase_onto_remote_passes_remote_ref(stack_repo: Path, monkeypatch):
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main
    from gerrit_workflow_tools.core.git.run import git

    git("update-ref", "refs/remotes/origin/main", "main", cwd=stack_repo)
    captured: dict = {}
    monkeypatch.chdir(stack_repo)
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        code = rebase_main(["--onto-remote"])

    assert code == 0
    assert captured["cmd"] == ["git", "rebase", "-i", "origin/main"]


def test_cli_rebase_onto_remote_sets_drop_env_when_flag(stack_repo: Path, monkeypatch):
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main
    from gerrit_workflow_tools.core.git.run import git

    git("update-ref", "refs/remotes/origin/main", "main", cwd=stack_repo)
    captured: dict = {}
    monkeypatch.chdir(stack_repo)
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        rebase_main(["--onto-remote", "--drop-merged-equivalent"])

    assert captured.get("env", {}).get("GREBASE_DROP_MERGED_EQUIVALENT") == "1"


def test_cli_rebase_no_forms_override_the_config(stack_repo: Path, monkeypatch):
    """ger.rebaseOntoRemote and ger.rebaseDropMergedEquivalent default on; the --no- forms turn them off."""
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main
    from gerrit_workflow_tools.core.git.run import git

    git("update-ref", "refs/remotes/origin/main", "main", cwd=stack_repo)
    git("config", "ger.rebaseOntoRemote", "true", cwd=stack_repo)
    git("config", "ger.rebaseDropMergedEquivalent", "true", cwd=stack_repo)
    monkeypatch.chdir(stack_repo)
    captured: dict = {}
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        rebase_main([])
    assert captured["cmd"] == ["git", "rebase", "-i", "origin/main"]
    assert captured.get("env", {}).get("GREBASE_DROP_MERGED_EQUIVALENT") == "1"

    captured = {}
    with patch("subprocess.run", side_effect=_make_rebase_interceptor(captured)):
        rebase_main(["--no-onto-remote", "--no-drop-merged-equivalent"])
    assert captured["cmd"][:3] == ["git", "rebase", "-i"] and "origin/main" not in captured["cmd"]
    assert captured.get("env", {}).get("GREBASE_DROP_MERGED_EQUIVALENT") != "1"


def test_enrich_todo_drop_merged_equivalent_pick_to_drop(stack_repo: Path, monkeypatch):
    """GREBASE_DROP_MERGED_EQUIVALENT turns pick into drop when merged-same."""
    from gerrit_workflow_tools.cli.rebase.enricher import _enrich_todo

    rows = stack_rows_mb_to_head(stack_repo)
    n = len(rows)
    details = build_details_by_change_id(rows, per_index_overrides=[{"status": "MERGED", "submittable": False}] * n)
    text = _make_todo(rows)
    monkeypatch.setenv("GREBASE_DROP_MERGED_EQUIVALENT", "1")
    result = _enrich_todo(text, RunContext.open(stack_repo, gerrit=_store(details)))

    for c in rows:
        assert f"drop {c.short_sha} #" in result


def test_enrich_todo_drop_merged_equivalent_skips_reword(stack_repo: Path, monkeypatch):
    from gerrit_workflow_tools.cli.rebase.enricher import _enrich_todo

    rows = stack_rows_mb_to_head(stack_repo)
    details = build_details_by_change_id(rows, per_index_overrides=[{"status": "MERGED"}])
    text = _make_todo(rows).replace("pick ", "reword ", 1)
    monkeypatch.setenv("GREBASE_DROP_MERGED_EQUIVALENT", "1")
    result = _enrich_todo(text, RunContext.open(stack_repo, gerrit=_store(details)))

    first_short = rows[0].short_sha
    assert result.startswith(f"reword {first_short} #")


def test_compute_merged_equivalent_sha_match(stack_repo: Path):
    from gerrit_workflow_tools.core.gerrit.change_view import ChangeView
    from gerrit_workflow_tools.core.stack.code_facts import merged_equivalent, read_code_facts
    from tests.cli_gerrit_mocks import change_info_for_sha

    sha = git_out("rev-parse", "HEAD", cwd=stack_repo)
    cid = "I" + "a" * 40
    d = change_info_for_sha(sha, cid, status="MERGED", submittable=False)
    assert merged_equivalent(sha, ChangeView.from_payload(d), read_code_facts(stack_repo, [sha])) is True


def test_commit_blocks_chain_for_submittability_merged():
    from gerrit_workflow_tools.core.attention.reasons import commit_blocks_chain_for_submittability
    from gerrit_workflow_tools.core.stack.change_status import LogCommit

    def lc(**kw: object) -> LogCommit:
        base: dict = {
            "sha": "a" * 40,
            "short_sha": "aaa",
            "summary": "s",
            "change_id": "I" + "b" * 40,
            "pushed": True,
            "abandoned": False,
            "patchset_status": "active",
            "verified": None,
            "code_review": None,
            "comments_unresolved": 0,
            "submittable": False,
        }
        base.update(kw)
        return LogCommit(**base)

    assert commit_blocks_chain_for_submittability(lc(patchset_status="merged-same")) is False
    assert commit_blocks_chain_for_submittability(lc(patchset_status="merged-drift")) is True
    assert commit_blocks_chain_for_submittability(lc(patchset_status="merged-unknown")) is True
    assert commit_blocks_chain_for_submittability(lc(patchset_status="active", submittable=True)) is False
    assert commit_blocks_chain_for_submittability(lc(patchset_status="active", submittable=False)) is True
