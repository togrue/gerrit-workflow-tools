"""CLI for stack-aware Gerrit status over local commits."""

from __future__ import annotations

import argparse
import json
from typing import Any

from gerrit_workflow_tools.cli.args import (
    add_color_args,
    add_follow_merges_args,
    add_on_off_arg,
    add_output_format_args,
    add_verbose_and_debug_log_args,
    output_format,
)
from gerrit_workflow_tools.cli.attention import require_stack_upstream
from gerrit_workflow_tools.cli.common import ExitCode, init_cli_runtime, may_prompt, run_cli_command
from gerrit_workflow_tools.cli.notes import print_note
from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.gerrit.rest import GerritRest
from gerrit_workflow_tools.core.gerrit.stack_context import StackContext
from gerrit_workflow_tools.core.git.rev_range import resolve_rev_range
from gerrit_workflow_tools.core.stack.annotated import StackOverview, load_stack_overview
from gerrit_workflow_tools.render.ai_text import stack_ai_lines
from gerrit_workflow_tools.render.show_json import (
    log_commit_json,
    next_steps_json,
    rebase_json,
    rebase_steps,
    upstream_json,
)
from gerrit_workflow_tools.render.stack_log import (
    RowOptions,
    footer_lines,
    next_steps,
    rebase_note,
    row_lines,
    summary_line,
)
from gerrit_workflow_tools.render.status_fmt import status_legend
from gerrit_workflow_tools.render.style import is_hyperlink_enabled, terminal_width
from gerrit_workflow_tools.render.summary_highlight import SummaryHighlighter, run_summary_highlighter


_EXAMPLES = """examples:
  ger log                    the stack above its upstream, and what to do next
  ger log -v                 also each commit's CI links and reviewers
  ger log origin/main..HEAD  a range of commits
  ger log --ai               one plain line per commit, for an agent"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    """Build and return the command-line parser for ``ger log``."""
    parser = argparse.ArgumentParser(
        prog="ger log",
        description="Compact, actionable overview of the local stack vs Gerrit.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"{_EXAMPLES}\n\n{status_legend()}",
    )
    add_output_format_args(parser, ai_view="one plain line per commit")
    add_color_args(parser)
    parser.add_argument(
        "--url",
        "--show-url",
        action="store_true",
        dest="url",
        help=(
            "Include each change's Gerrit web URL in text output (JSON always includes gerrit_url). "
            "When OSC 8 hyperlinks are on, a compact 'Open in gerrit' link is shown by default. "
            "Otherwise default: ger.logShowUrl."
        ),
    )
    add_on_off_arg(
        parser,
        "--show-change-id",
        help_text="Show full Change-Id on an indented continuation line. Default: ger.logShowChangeId.",
    )
    add_verbose_and_debug_log_args(
        parser,
        verbose_count=True,
        verbose_help=(
            "Show every attention hint, not only the most important one, and add indented CI pipeline "
            "lines below each commit (-vv also shows Change-Id). "
            "Does not enable diagnostic logging; use --debug-log for that."
        ),
    )
    add_follow_merges_args(parser)
    parser.add_argument(
        "rev_range",
        nargs="?",
        default=None,
        metavar="REV_RANGE",
        help="Commit range (e.g. origin/main..HEAD); default <branch>@{upstream}..<branch>.",
    )
    return parser


def main(argv: list[str] | None = None, *, gerrit: GerritRest | None = None) -> int:
    """CLI entry for ``ger log``: show local commits vs Gerrit labels, comments, and CI status."""
    return run_cli_command(lambda: _run(argv, gerrit=gerrit))


def _run(argv: list[str] | None, *, gerrit: GerritRest | None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    run = init_cli_runtime(args, gerrit=gerrit)

    branch = run.repo.stack_branch if args.rev_range else run.repo.require_stack_branch()
    rev_range = resolve_rev_range(args.rev_range, branch=branch)
    if not require_stack_upstream(run, rev_range, interactive=may_prompt(args)):
        return int(ExitCode.REFUSED)

    overview = load_stack_overview(
        run,
        args.rev_range and rev_range,
        first_parent=not args.follow_merges,
        fetch_ci_pipelines=int(args.verbose) >= 1,
    )
    stack_view, moved = overview.view, overview.moved
    if not stack_view.commits:
        print(f"nothing above {moved.name}" if moved is not None else f"no commits in {rev_range}")
        return int(ExitCode.OK)

    if overview.progress is not None:
        print_note(rebase_note(overview.progress, stack_view.rebase))
    summary_highlighter = run_summary_highlighter(run, blocked=overview.blocked)
    for commit in stack_view.commits:
        print_note(stack_view.notes_by_sha.get(commit.sha))

    out_fmt = output_format(args)
    stack = run.repo.shown_stack
    if out_fmt == "json":
        print(json.dumps(_json_payload(overview, stack), indent=2))
    elif out_fmt == "ai":
        lines = stack_ai_lines(
            stack_view.commits,
            project=stack.project,
            branch=stack.push_branch,
            upload=overview.to_upload,
            next_lines=next_steps(overview),
        )
        print("\n".join(lines))
    else:
        on_stack = args.rev_range is None and overview.progress is None  # the stack a Change-Id prefix resolves against
        _print_text(overview, _row_options(args, run.settings, change_ids=on_stack), summary_highlighter)
    if stack_view.gerrit_unavailable is not None:
        raise stack_view.gerrit_unavailable
    return int(ExitCode.OK)


def _row_options(args: argparse.Namespace, settings: Settings, *, change_ids: bool) -> RowOptions:
    """The text rows' columns: the flags first, the ``ger log`` defaults from git config after.
    *change_ids*: the rows are the stack a Change-Id prefix resolves against."""
    gdef = settings.log_defaults
    verbose_level = int(args.verbose)
    show_url = bool(args.url) or gdef["show_url"] or is_hyperlink_enabled()
    show_change_id = gdef["show_change_id"] if args.show_change_id is None else args.show_change_id
    show_change_id = show_change_id or verbose_level >= 2
    return RowOptions(verbose_level, show_url, show_change_id, terminal_width(), change_ids=change_ids)


def _json_payload(overview: StackOverview, stack: StackContext) -> dict[str, Any]:
    """``ger log --format json``: the stack, its rebase, its upstream, its commits, the next steps."""
    stack_view = overview.view
    notes_by_sha = stack_view.notes_by_sha
    commit_payload = [
        {
            **log_commit_json(c),
            "abandoned": c.abandoned,
            "rebase": step,
            **({"resolution_note": notes_by_sha[c.sha]} if c.sha in notes_by_sha else {}),
        }
        for c, step in zip(stack_view.commits, rebase_steps(stack_view), strict=True)
    ]
    return {
        "stack": {
            "project": stack.project,
            "target_branch": stack.target_branch or None,
            "push_branch": stack.push_branch or None,
        },
        "rebase": rebase_json(stack_view, overview.progress),
        "upstream": upstream_json(overview.moved),
        "commits": commit_payload,
        "next": next_steps_json(overview),
    }


def _print_text(overview: StackOverview, options: RowOptions, summary_highlighter: SummaryHighlighter) -> None:
    """The default table: one row per commit, the summary line, the next steps."""
    width = options.width
    rows = row_lines(overview.view.commits, options, summary_highlighter=summary_highlighter, blocked=overview.blocked)
    for line in rows:
        print(line)
    print()
    print(summary_line(overview, width=width))
    for line in footer_lines(next_steps(overview), width=width):
        print(line)


if __name__ == "__main__":
    raise SystemExit(main())
