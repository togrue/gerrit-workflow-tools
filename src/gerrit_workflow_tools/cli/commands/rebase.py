"""CLI entry: ``ger rebase`` — interactive rebase with Gerrit status annotations."""

from __future__ import annotations

import argparse
import logging
import sys

from gerrit_workflow_tools.cli.args import add_on_off_arg, add_verbose_and_debug_log_args, changeish_help
from gerrit_workflow_tools.cli.common import ExitCode, init_cli_runtime, run_cli_command
from gerrit_workflow_tools.cli.notes import print_resolution_note
from gerrit_workflow_tools.cli.rebase.run import go_on_with_rebase, require_history_rewrite, run_interactive_rebase
from gerrit_workflow_tools.cli.terminal import stdin_is_terminal
from gerrit_workflow_tools.cli.upstream_interactive import require_branch_upstream
from gerrit_workflow_tools.core.gerrit.change_resolution import resolve_stack_changeish
from gerrit_workflow_tools.core.gerrit.rest import GerritRest
from gerrit_workflow_tools.core.review.checkout import staged_review_refusal
from gerrit_workflow_tools.core.rewrite.rebase_state import RebaseAction, rebase_in_progress
from gerrit_workflow_tools.core.rewrite.remote_tip import resolve_rebase_onto_remote_ref
from gerrit_workflow_tools.core.rewrite.step_outcome import refusal_recorded
from gerrit_workflow_tools.core.rewrite.upstream_moved import upstream_moved
from gerrit_workflow_tools.core.run_context import RunContext
from gerrit_workflow_tools.core.stack.local_stack import Commit, get_stack_snapshot, pinned_count, rewrite_base
from gerrit_workflow_tools.core.usage import UsageError


logger = logging.getLogger(__name__)


def _build_parser() -> argparse.ArgumentParser:
    """Build and return the command-line parser for ``ger rebase``."""
    p = argparse.ArgumentParser(
        prog="ger rebase",
        description=(
            "Start an interactive rebase with Gerrit status annotations in the sequence editor.\n\n"
            "Each pick line is enriched with the commit's patchset status, Verified and Code-Review\n"
            "labels, unresolved comment count, and an actionable attention note.\n\n"
            "Without a terminal (scripts, agents) no editor opens: the todo runs as annotated, so\n"
            "`ger rebase --autosquash` squashes the fixups `ger fix` made and `--onto-remote\n"
            "--drop-merged-equivalent` drops commits Gerrit has merged, unattended.\n\n"
            "--continue, --skip and --abort go on with the rebase underway, as git's own options do,\n"
            "and say what they did: the commits rewritten, a commit dropped and how to get it back."
        ),
    )
    p.add_argument(
        "rev",
        metavar="REV",
        nargs="?",
        default=None,
        help=changeish_help(
            "The base to rebase onto (default: where the stack sits, so it does not move; not with --onto-remote)"
        ),
    )
    add_on_off_arg(
        p,
        "--onto-remote",
        help_text="Rebase the current branch onto the fetched remote-tracking tip of the upstream target on "
        "ger.remote; --no-onto-remote: rebase the stack where it sits. Default: ger.rebaseOntoRemote.",
    )
    add_on_off_arg(
        p,
        "--drop-merged-equivalent",
        help_text="Turn merged commits that are provably equivalent to the merged Gerrit revision into "
        "drop lines in the todo. Default: ger.rebaseDropMergedEquivalent.",
    )
    add_on_off_arg(
        p,
        "--autosquash",
        help_text="Squash the fixups `ger fix` made (fixup!/squash! commits) into the commits they fix. "
        "Without either, git's rebase.autosquash decides, as for `git rebase -i`.",
    )
    underway = p.add_mutually_exclusive_group()
    underway.add_argument(
        "--continue",
        dest="go_on",
        action="store_const",
        const="continue",
        help=(
            "Finish the rebase underway, or go on to its next stop, once the commit it stopped at is "
            "amended (`git commit --amend`) or its conflicts are resolved and added (`git add`)."
        ),
    )
    underway.add_argument(
        "--abort",
        dest="go_on",
        action="store_const",
        const="abort",
        help="Undo the rebase underway: the branch goes back to where it was before it started.",
    )
    underway.add_argument(
        "--skip",
        dest="go_on",
        action="store_const",
        const="skip",
        help=(
            "Leave out the commit the rebase underway stopped on with a conflict, and go on without it; "
            "it says which commit it dropped and how to get it back. "
            "Refused at any other stop, where git would only throw away uncommitted changes."
        ),
    )
    add_verbose_and_debug_log_args(
        p,
    )
    return p


def main(argv: list[str] | None = None, *, gerrit: GerritRest | None = None) -> int:
    """CLI entry for ``ger rebase``: interactive rebase with Gerrit status annotations.

    Sets ``GIT_SEQUENCE_EDITOR`` to the enricher wrapper
    (:mod:`gerrit_workflow_tools.cli.rebase.enricher`) which annotates each pick line with
    the commit's Gerrit verified/CR/comments status before opening the real editor.

    The real editor is resolved by the enricher from ``GREBASE_EDITOR``, ``GIT_EDITOR``,
    ``core.editor``, ``VISUAL``, or ``EDITOR`` — no extra configuration needed.
    """
    return run_cli_command(lambda: _run(argv, gerrit=gerrit))


def _run(argv: list[str] | None, *, gerrit: GerritRest | None) -> int:  # noqa: C901, PLR0912, PLR0915
    p = _build_parser()
    args = p.parse_args(argv)
    run = init_cli_runtime(args, gerrit=gerrit)
    cwd, settings = run.cwd, run.settings
    if refusal := staged_review_refusal(run.worktree.repository_dir, cwd):
        raise UsageError(refusal)

    if args.go_on:
        switches = (args.onto_remote, args.drop_merged_equivalent, args.autosquash)
        if args.rev or any(switch is not None for switch in switches):
            p.error(f"--{args.go_on} goes on with the rebase underway: it takes no REV and no other option")
        with refusal_recorded(cwd, f"rebase --{args.go_on}"):
            return go_on_with_rebase(run, RebaseAction(args.go_on))
    if args.onto_remote and args.rev:
        p.error("cannot combine --onto-remote with a REV argument")

    require_history_rewrite(cwd, repo_dir=run.worktree.repository_dir)
    rdef = settings.rebase_defaults
    if args.onto_remote is not None:
        use_onto_remote = args.onto_remote
    elif args.rev:
        use_onto_remote = False
    else:
        use_onto_remote = rdef["onto_remote"]

    drop_merged = rdef["drop_merged_equivalent"] if args.drop_merged_equivalent is None else args.drop_merged_equivalent

    branch = run.repo.working_branch
    in_place = not use_onto_remote and not args.rev
    read: tuple[Commit, ...] | None = None  # the local stack, when this run read it already
    if use_onto_remote:
        base = resolve_rebase_onto_remote_ref(cwd, branch, settings=settings)
    elif args.rev:
        # Same changeish resolution as `ger fix` / `ger edit`, but without require_in_stack:
        # this argument is the commit to rebase *from*, which normally sits below the stack.
        target = resolve_stack_changeish(cwd, args.rev, service=run.gerrit, branch=branch)
        base = target.sha
        print_resolution_note(target.resolution)
    else:
        if branch is not None and not require_branch_upstream(cwd, branch, settings=settings):
            return int(ExitCode.REFUSED)
        # Where the stack sits: a clean-up does not move it. Moving it is asked for by naming the base.
        snapshot = get_stack_snapshot(cwd, branch, settings=settings)
        pinned = pinned_count(cwd, snapshot.commits)
        base = rewrite_base(cwd, snapshot, pinned)
        read = snapshot.commits
        if pinned:
            merge = snapshot.commits[pinned - 1]
            print(
                f'note: "{merge.subject}" ({merge.short_sha}) is a merge commit; it and the commits below it '
                "stay as they are, since ger does not replay merges",
                file=sys.stderr,
            )

    # The enricher reads GREBASE_EDITOR / GIT_EDITOR / core.editor / EDITOR to find the editor to open.
    env: dict[str, str] = {}
    if args.debug_log:
        env["GREBASE_DEBUG_LOG"] = "1"
    if drop_merged:
        env["GREBASE_DROP_MERGED_EQUIVALENT"] = "1"
    if not stdin_is_terminal():
        env["GIT_EDITOR"] = "true"  # nobody to edit the todo: run it as annotated

    logger.debug("ger rebase: base=%s onto_remote=%s", base[:8], use_onto_remote)
    code = run_interactive_rebase(
        run,
        base,
        sequence_editor="gerrit_workflow_tools.cli.rebase.enricher",
        env=env,
        autosquash=args.autosquash,
        before=read,
    )
    if in_place and code == 0 and not rebase_in_progress(cwd):
        _advise_upstream_moved(run, branch)
    return code


def _advise_upstream_moved(run: RunContext, branch: str | None) -> None:
    """Say so when the upstream moved on: the rebase in place left the stack behind it."""
    moved = upstream_moved(run.cwd, branch, (), settings=run.settings)
    if moved is not None and moved.behind:
        print(f"note: {moved.advice()}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
