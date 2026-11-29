"""CLI for ``ger edit`` / ``ger reword``: interactive rebase that edits, rewords, or drops one stack commit."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Literal

from gerrit_workflow_tools.cli_attention import (
    print_cursor_history,
    print_cursor_status,
    require_stack_upstream,
    set_cursor_from_changeish,
)
from gerrit_workflow_tools.cli_common import (
    ExitCode,
    add_verbose_and_debug_log_args,
    changeish_help,
    init_cli_runtime,
    run_cli_command,
)
from gerrit_workflow_tools.cli_notes import print_stack_commit_notes
from gerrit_workflow_tools.core.attention_cursor import AttentionCursors
from gerrit_workflow_tools.core.edit_attention_walk import (
    EditTarget,
    resolve_edit_target,
    resolve_first_edit_attention_sha,
)
from gerrit_workflow_tools.core.gerrit.rest import GerritRest
from gerrit_workflow_tools.core.git_run import git_out
from gerrit_workflow_tools.core.git_state import rebase_underway
from gerrit_workflow_tools.core.rebase_state import (
    RebaseAction,
    edit_stop_next_step,
    unmerged_paths,
)
from gerrit_workflow_tools.core.rewrite_refusal import closed_change_refusal, pinned_target_refusal
from gerrit_workflow_tools.core.run_context import RunContext
from gerrit_workflow_tools.core.stack import get_stack_snapshot, pinned_count, rewrite_base
from gerrit_workflow_tools.core.usage import UsageError
from gerrit_workflow_tools.rebase_run import go_on_with_rebase, require_history_rewrite, run_interactive_rebase
from gerrit_workflow_tools.render.status_fmt import attention_text


logger = logging.getLogger(__name__)

# Re-export for tests and callers that imported from this module.
__all__ = [
    "main",
    "main_reword",
    "resolve_first_edit_attention_sha",
]


def _stack_change_ids(run: RunContext, branch: str | None) -> set[str]:
    stack = get_stack_snapshot(run.cwd, branch, settings=run.settings)
    return {commit.change_id for commit in stack.commits if commit.change_id}


def _build_parser(*, prog: str, description: str, default_action: Literal["edit", "reword"]) -> argparse.ArgumentParser:
    """Build and return the parser for ``ger edit`` / ``ger reword``."""
    p = argparse.ArgumentParser(prog=prog, description=description)
    p.add_argument(
        "rev",
        nargs="?",
        metavar="REV",
        help=changeish_help("The commit, in the current stack; optional with attention targeting"),
    )
    p.add_argument(
        "--first-attention-commit",
        action="store_true",
        help=(
            "Reset the attention walk to the oldest commit that needs edit attention "
            "(unresolved comments or failed build; a vote alone does not count)."
        ),
    )
    p.add_argument(
        "-n",
        "--next",
        action="store_true",
        dest="next_attention",
        help=(
            "Edit the next edit-attention commit tip-ward of the attention cursor "
            "(or of REV when given), even if the cursor still needs attention. "
            "An in-progress rebase is continued first."
        ),
    )
    p.add_argument(
        "--cursor",
        action="store_true",
        help="Print the attention cursor for the working branch and exit.",
    )
    p.add_argument(
        "--cursor-history",
        action="store_true",
        help="Print recent attention-cursor history and exit.",
    )
    p.add_argument(
        "--set-cursor",
        metavar="CHANGEISH",
        help="Set the attention cursor to CHANGEISH without starting a rebase.",
    )
    g = p.add_mutually_exclusive_group()
    p.set_defaults(action_override=None)
    if default_action == "edit":
        g.add_argument(
            "--reword", dest="action_override", action="store_const", const="reword", help="Reword commit message."
        )
        g.add_argument("--drop", dest="action_override", action="store_const", const="drop", help="Drop commit.")
    else:
        g.add_argument(
            "--edit",
            dest="action_override",
            action="store_const",
            const="edit",
            help="Stop at commit to amend (interactive rebase edit).",
        )
        g.add_argument("--drop", dest="action_override", action="store_const", const="drop", help="Drop commit.")
    add_verbose_and_debug_log_args(
        p,
        debug_log_help="Log git commands and rebase sequence editor steps to stderr.",
    )
    return p


def _build_parser_edit() -> argparse.ArgumentParser:
    """Build parser for ``ger edit`` (bash completion and tests)."""
    return _build_parser(
        prog="ger edit",
        description="Start an interactive rebase to edit, reword, or drop a commit in the current stack.",
        default_action="edit",
    )


def _build_parser_reword() -> argparse.ArgumentParser:
    """Build parser for ``ger reword`` (bash completion and tests)."""
    return _build_parser(
        prog="ger reword",
        description="Start an interactive rebase to reword a commit in the current stack (or use --edit / --drop).",
        default_action="reword",
    )


def _validate_targeting_args(p: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    inspect = sum(bool(x) for x in (args.cursor, args.cursor_history, args.set_cursor))
    if inspect > 1:
        p.error("use only one of --cursor, --cursor-history, --set-cursor")
    if inspect and (args.first_attention_commit or args.next_attention or args.rev):
        p.error("cannot combine cursor inspect/set with attention targeting or REV")
    if args.first_attention_commit and args.next_attention:
        p.error("cannot use --first-attention-commit with --next")
    if args.first_attention_commit and args.rev:
        p.error("cannot use REV with --first-attention-commit")


def _resolve_target(run: RunContext, args: argparse.Namespace, *, branch: str | None, action: str) -> EditTarget:
    """The commit to stop on (:func:`resolve_edit_target`), with what resolving it has to say."""
    target = resolve_edit_target(
        run, branch=branch, rev=args.rev, first=args.first_attention_commit, walk_next=args.next_attention
    )
    if target.named is not None:
        print_stack_commit_notes(target.named)
    for note in target.walk_notes:
        print(note, file=sys.stderr)
    if target.cursor_action != "set" and target.row is not None:
        # Said before the editor opens: the walk chose this commit, not the user.
        why = attention_text(target.row) or "needs edit attention"
        walk = _WALK[target.cursor_action]
        print(f"{_VERBS[action]} {target.row.short_sha} {target.row.summary} ({walk}: {why})", file=sys.stderr)
    return target


_WALK_ON = "ger edit -n"
_VERBS = {"edit": "editing", "reword": "rewording", "drop": "dropping"}
_WALK = {"first": "oldest needing attention", "next": "next needing attention", "resume": "attention walk"}


def _continue_stopped_rebase(cwd: Path, repo_dir: Path | None) -> int:
    """Finish the rebase a previous edit left stopped.

    Returns 0 when that rebase is done. Git's own code when ``--continue`` fails; refused first, as
    ``ger rebase --continue`` is, over unresolved conflicts or unstaged changes.
    ``ExitCode.GIT`` when git exited 0 but a rebase is still underway, so a new one
    cannot start.
    """
    print("continuing the rebase", file=sys.stderr)
    code = go_on_with_rebase(cwd, RebaseAction.CONTINUE, walk_on=_WALK_ON)
    if not rebase_underway(repo_dir):
        if code == 0:
            print("rebase finished", file=sys.stderr)
        return code
    if code == 0:
        print("rebase is still in progress; `ger edit -n` to continue it", file=sys.stderr)
        return int(ExitCode.GIT)
    if not unmerged_paths(cwd):  # a conflict already got its next step
        print("`ger edit -n` again once the rebase can continue", file=sys.stderr)
    return code


def _run_interactive_stack_rebase(
    argv: list[str] | None,
    *,
    prog: str,
    description: str,
    default_action: Literal["edit", "reword"],
    gerrit: GerritRest | None = None,
) -> int:
    """Shared implementation for ``ger edit`` and ``ger reword``."""
    p = _build_parser(prog=prog, description=description, default_action=default_action)
    args = p.parse_args(argv)
    run, _summary_highlighter = init_cli_runtime(args, gerrit=gerrit)
    cwd, settings = run.cwd, run.settings
    # The git dir stays where it is while the rebase moves HEAD: read once, asked throughout.
    repo_dir = run.worktree.repository_dir
    _validate_targeting_args(p, args)

    branch = run.repo.working_branch

    cursors = AttentionCursors.of(run.worktree)
    if args.cursor_history:
        return print_cursor_history(cursors)
    if args.cursor and cursors.get(branch or "HEAD") is None:
        return print_cursor_status(run, branch=branch)
    if not require_stack_upstream(run):
        return int(ExitCode.REFUSED)
    if args.cursor:
        return print_cursor_status(run, branch=branch)
    if args.set_cursor:
        return set_cursor_from_changeish(run, args.set_cursor, branch=branch)

    action = args.action_override or default_action
    logger.debug(
        "gedit cwd=%s rev_arg=%r first=%s next=%s action=%s",
        cwd,
        args.rev,
        args.first_attention_commit,
        args.next_attention,
        action,
    )

    if rebase_underway(repo_dir) and default_action == "edit" and args.next_attention:
        continued = _continue_stopped_rebase(cwd, repo_dir)
        if continued != 0:
            return continued
    require_history_rewrite(cwd, repo_dir=repo_dir)
    target = _resolve_target(run, args, branch=branch, action=action)
    full, cursor_change_id, cursor_action = target.sha, target.change_id, target.cursor_action
    short = target.row.short_sha if target.row else git_out("rev-parse", "--short", full, cwd=cwd)
    # Rewritten where it sits; a merge pins everything up to it, so the rebase starts from the newest one.
    snapshot = target.snapshot
    pinned = pinned_count(cwd, snapshot.commits)
    if refusal := pinned_target_refusal(cwd, snapshot, pinned, full, action=action):
        raise UsageError(refusal)
    # Dropping a change Gerrit closed is just what to do with it; editing or rewording it is not.
    if action != "drop" and (
        refusal := closed_change_refusal(run.gerrit, cursor_change_id, commit=short, statuses=target.statuses)
    ):
        raise UsageError(refusal)
    rebase_fork = rewrite_base(cwd, snapshot, pinned)

    env = {"GEDIT_FULL_SHA": full, "GEDIT_SHORT_SHA": short, "GEDIT_ACTION": action}
    if args.debug_log:
        env["GEDIT_DEBUG_LOG"] = "1"
    logger.debug("gedit rebasing onto %s to stop at %s", rebase_fork[:8], short)
    returncode = run_interactive_rebase(
        cwd,
        rebase_fork,
        sequence_editor="rebase_sequence_editor",
        env=env,
        walk_on=_WALK_ON if cursor_change_id and cursor_action != "set" else None,
    )
    # A non-zero exit with a rebase underway is a conflict: the walk did reach this commit.
    if cursor_change_id and branch is not None and (returncode == 0 or rebase_underway(repo_dir)):
        cursors.move(branch, cursor_change_id, action=cursor_action, sha=full)
    if returncode == 0 and rebase_underway(repo_dir):
        subject = target.row.summary if target.row else git_out("log", "-1", "--format=%s", full, cwd=cwd)
        print(f"stopped at {short} {subject}", file=sys.stderr)
        print(f"next: {edit_stop_next_step(_WALK_ON)}", file=sys.stderr)
    elif returncode == 0 and action == "drop":
        print(f"dropped {git_out('log', '-1', '--format=%h %s', full, cwd=cwd)}", file=sys.stderr)
        print(
            f"to get it back: git reset --keep {git_out('rev-parse', '--short', 'ORIG_HEAD', cwd=cwd)}", file=sys.stderr
        )
    elif returncode == 0 and action == "reword":
        for lost in sorted(target.stack_change_ids - _stack_change_ids(run, branch)):
            print(
                f"warning: Change-Id {lost} left the stack; the next push creates a new change. "
                f"The old change stays open on Gerrit: put `Change-Id: {lost}` back with `ger reword {short}` "
                "to keep updating it, or abandon it there.",
                file=sys.stderr,
            )
    walked = args.next_attention or args.first_attention_commit
    moved = default_action == "edit" and walked and returncode == 0
    if moved and settings.show_after_edit:
        from gerrit_workflow_tools.cli_ger import run_show

        show_code = run_show([full], gerrit=gerrit)
        if show_code not in (int(ExitCode.OK), int(ExitCode.REFUSED)):
            return show_code
    return returncode


def main(argv: list[str] | None = None, *, gerrit: GerritRest | None = None) -> int:
    """CLI entry for ``ger edit``: interactive rebase to edit, reword, or drop a commit in the current stack."""
    return run_cli_command(
        lambda: _run_interactive_stack_rebase(
            argv,
            prog="ger edit",
            description="Start an interactive rebase to edit, reword, or drop a commit in the current stack.",
            default_action="edit",
            gerrit=gerrit,
        )
    )


def main_reword(argv: list[str] | None = None, *, gerrit: GerritRest | None = None) -> int:
    """CLI entry for ``ger reword``: interactive rebase with reword as the default action."""
    return run_cli_command(
        lambda: _run_interactive_stack_rebase(
            argv,
            prog="ger reword",
            description="Start an interactive rebase to reword a commit in the current stack (or use --edit / --drop).",
            default_action="reword",
            gerrit=gerrit,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
