"""CLI for ``ger inbox``: open review chains waiting on you (*to review*) and your own (*outgoing*).

The text view: by inbox section, one row per review chain, its members as a tree below. A chain's
row is its entry point and how far it has come: the chain top's number (the link to Gerrit), its
**chain progress** bar, and (to review) the owner and the clock. Never a subject: the tree below
names every member, base first, each with a mark in its progress colour. Cells are padded to the
widest of the section so the bars line up.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from gerrit_workflow_tools.cli_common import (
    ExitCode,
    add_color_args,
    add_output_format_args,
    add_verbose_and_debug_log_args,
    init_cli_runtime,
    output_format,
    run_cli_command,
)
from gerrit_workflow_tools.cli_style import (
    ANSI_BOLD,
    ANSI_CYAN,
    ANSI_DIM,
    ANSI_GREEN,
    ANSI_LIGHT_GREEN,
    ANSI_RED,
    ANSI_YELLOW,
    color_short_sha,
    color_text,
    format_link,
    is_color_enabled,
    is_hyperlink_enabled,
    visible_len,
)
from gerrit_workflow_tools.core.chain_progress import MemberProgress, chain_progress, member_progress
from gerrit_workflow_tools.core.gerrit.rest import GerritRest
from gerrit_workflow_tools.core.inbox import (
    OUTGOING,
    TO_REVIEW,
    InboxSection,
    load_inbox,
    project_scope,
    section_summary,
)
from gerrit_workflow_tools.core.review_chain import ChainMember, ReviewChain, format_age, host_from_web_base
from gerrit_workflow_tools.render.ai_text import inbox_ai_lines
from gerrit_workflow_tools.render.review_json import chain_json, iso_utc
from gerrit_workflow_tools.render.status_fmt import SECTION_HEADINGS, member_hints
from gerrit_workflow_tools.summary_highlight import SummaryHighlighter


def _limit_value(raw: str) -> int:
    if not raw.isdigit() or int(raw) < 1:
        raise argparse.ArgumentTypeError(f"must be a positive number: {raw!r}")
    return int(raw)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ger inbox",
        description=(
            "Open Gerrit review chains: those waiting on your review (to review) and your own "
            "(outgoing). Inside a clone, only that clone's project; --all for every project."
        ),
    )
    section = parser.add_mutually_exclusive_group()
    section.add_argument(
        "--to-review",
        action="store_const",
        const=TO_REVIEW,
        dest="section",
        help="Only the to-review section: chains waiting on your review.",
    )
    section.add_argument(
        "--outgoing",
        action="store_const",
        const=OUTGOING,
        dest="section",
        help="Only the outgoing section: your own open chains.",
    )
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--project",
        action="append",
        default=[],
        metavar="P",
        help="Restrict to a Gerrit project. Repeatable. Default: the current clone's project.",
    )
    scope.add_argument(
        "--all",
        action="store_true",
        dest="all_projects",
        help="Every project on the host, not only the current clone's.",
    )
    parser.add_argument(
        "--unready",
        action="store_true",
        dest="include_unready",
        help="Include to-review chains filtered out as not ready (WIP, private, CI red).",
    )
    parser.add_argument(
        "--limit",
        type=_limit_value,
        default=None,
        metavar="N",
        help="At most N chains per section.",
    )
    add_output_format_args(parser, ai_view="one plain line per chain")
    parser.add_argument(
        "--url",
        "--show-url",
        action="store_true",
        dest="url",
        default=True,
        help="Print the Gerrit URL below each chain's row (default: on; with terminal hyperlinks, cN is the link).",
    )
    parser.add_argument(
        "--no-url",
        action="store_false",
        dest="url",
        help="Omit Gerrit URLs from text output.",
    )
    add_color_args(parser)
    add_verbose_and_debug_log_args(
        parser,
        verbose_help="Also print each chain member's URL (without terminal hyperlinks).",
    )
    return parser


_EMPTY = {TO_REVIEW: "(nothing to review)", OUTGOING: "(no open chains of yours)"}
_OWNER_WIDTH = 18
_BAR_WIDTH = 10
_PROGRESS_STYLE = {
    MemberProgress.SUBMITTABLE: (ANSI_GREEN, "="),
    MemberProgress.APPROVED: (ANSI_LIGHT_GREEN, "+"),
    MemberProgress.COMMENTS: (ANSI_YELLOW, "~"),
    MemberProgress.BLOCKED: (ANSI_RED, "!"),
    MemberProgress.UNREVIEWED: (ANSI_DIM, "."),
}
"""Each progress's colour, and its mark where there is no colour."""


def _fmt_change_number(number: int, url: str | None) -> str:
    """Identity of a chain or member, ``ger log``'s SHA cyan. With terminal hyperlinks on, it opens the change."""
    label = color_short_sha(f"c{number}")
    return format_link(url, label=label) if url and is_hyperlink_enabled() else label


def _bar_cells(counts: dict[MemberProgress, int], width: int = _BAR_WIDTH) -> list[tuple[MemberProgress, int]]:
    """*width* cells shared out over the *counts* by size, best progress first. Every progress a
    member stands at keeps a cell, so one failing change of twenty still shows."""
    total = sum(counts.values())
    present = [progress for progress, n in counts.items() if n]
    cells = {progress: max(1, counts[progress] * width // total) for progress in present}
    while sum(cells.values()) > width:
        cells[max(present, key=lambda progress: cells[progress])] -= 1
    by_remainder = sorted(present, key=lambda progress: -(counts[progress] * width % total))
    for i in range(width - sum(cells.values())):
        cells[by_remainder[i % len(by_remainder)]] += 1
    return [(progress, cells[progress]) for progress in present]


def _fmt_bar(chain: ReviewChain) -> str:
    """The chain's progress bar, then how many of its changes are submittable: ``██████████ 1/5``.
    Without colour, each progress keeps its own mark: ``[==~~~~~~!!] 1/5``."""
    counts = chain_progress(chain)
    cells = _bar_cells(counts)
    if is_color_enabled():
        bar = "".join(color_text("█" * n, _PROGRESS_STYLE[progress][0]) for progress, n in cells)
    else:
        bar = "[" + "".join(_PROGRESS_STYLE[progress][1] * n for progress, n in cells) + "]"
    return f"{bar} {color_text(f'{counts[MemberProgress.SUBMITTABLE]}/{chain.depth}', ANSI_DIM)}"


def _fmt_owner(name: str) -> str:
    shown = name if len(name) <= _OWNER_WIDTH else f"{name[: _OWNER_WIDTH - 1]}…"
    return color_text(shown, ANSI_DIM)


def _chain_cells(chain: ReviewChain, *, outgoing: bool) -> list[str]:
    """A chain's row: entry point, progress; to review, whose it is and how long it waited for you;
    outgoing, how long it has been quiet."""
    cells = [_fmt_change_number(chain.top.number, chain.url), _fmt_bar(chain)]
    idle = color_text(f"idle {format_age(chain.wait_age_seconds)}", ANSI_DIM)
    if outgoing:
        return [*cells, idle]
    if chain.unreviewed_age_seconds:  # else you reviewed every change: nothing waits on you
        idle = f"{color_text('waiting', ANSI_DIM)} {color_text(format_age(chain.unreviewed_age_seconds), ANSI_YELLOW)}"
    return [*cells, _fmt_owner(chain.owner_name), idle]


def _pad(cells: list[str], widths: list[int]) -> str:
    return "  ".join(cell + " " * (width - visible_len(cell)) for cell, width in zip(cells, widths, strict=True))


def _member_lines(chain: ReviewChain, *, highlighter: SummaryHighlighter, show_url: bool) -> list[str]:
    """Every member, base first: a mark in its progress colour, its number, its subject, and what
    holds it up (:func:`member_hints`) in the same colour."""
    width = max(len(member.subject) for member in chain.members)
    lines = []
    for i, member in enumerate(chain.members, 1):
        color, mark = _PROGRESS_STYLE[member_progress(member)]
        branch = color_text("└" if i == chain.depth else "├", ANSI_DIM)
        dot = color_text("●", color) if is_color_enabled() else mark
        note = _member_note(member, color)
        subject = highlighter.highlight(member.subject) + " " * (width - len(member.subject)) * bool(note)
        lines.append(f"    {branch} {dot} {_fmt_change_number(member.number, member.url)}  {subject}{note}".rstrip())
        if show_url and member.url and not is_hyperlink_enabled():
            rail = color_text("│", ANSI_DIM) if i < chain.depth else " "
            lines.append(f"    {rail}       {color_text(member.url, ANSI_DIM)}")
    return lines


def _member_note(member: ChainMember, color: str) -> str:
    hints = member_hints(member.attention_reasons, member.comments_unresolved)
    return f"  {color_text(', '.join(text for _reason, text in hints), color)}" if hints else ""


def _heading(section: InboxSection) -> str:
    """``━━ To review  3 chains``, ``━━ Outgoing  27 chains · 8 need you``."""
    chains = section.chains
    parts = [f"{len(chains)} chain{'' if len(chains) == 1 else 's'}"] if chains else []
    if section.name == OUTGOING and chains:
        needing = section_summary(chains)["needs_author"]
        parts.append(f"{needing} need{'s' if needing == 1 else ''} you")
    title = color_text(f"━━ {SECTION_HEADINGS[section.name].capitalize()}", f"{ANSI_BOLD}{ANSI_CYAN}")
    return f"{title}  {color_text(' · '.join(parts), ANSI_DIM)}" if parts else title


def _render_section(
    section: InboxSection, *, highlighter: SummaryHighlighter, show_url: bool, member_urls: bool
) -> None:
    chains = section.chains
    outgoing = section.name == OUTGOING
    print(_heading(section))
    if not chains:
        print(color_text(_EMPTY[section.name], ANSI_DIM))
        return
    rows = [_chain_cells(chain, outgoing=outgoing) for chain in chains]
    widths = [max(visible_len(row[i]) for row in rows) for i in range(len(rows[0]))]
    for n, (chain, cells) in enumerate(zip(chains, rows, strict=True)):
        if n:
            print()
        print(f"  {_pad(cells, widths)}".rstrip())
        if show_url and chain.url and not is_hyperlink_enabled():  # else the row's cN opens it
            print(f"  {color_text(chain.url, ANSI_DIM)}")
        for line in _member_lines(chain, highlighter=highlighter, show_url=member_urls):
            print(line)


def _render_text(
    sections: list[InboxSection],
    *,
    projects: list[str],
    highlighter: SummaryHighlighter,
    show_url: bool,
    verbose: bool,
) -> None:
    """Print the inbox *sections* for a human. *verbose* adds each member's URL where there are no hyperlinks."""
    scope = ", ".join(projects) if projects else "all projects"
    print(color_text(f"project: {scope}", ANSI_DIM))
    for section in sections:
        print()
        _render_section(section, highlighter=highlighter, show_url=show_url, member_urls=show_url and verbose)


def main(argv: list[str] | None = None, *, gerrit: GerritRest | None = None) -> int:
    """CLI entry for ``ger inbox``."""
    return run_cli_command(lambda: _run(argv, gerrit=gerrit))


def _run(argv: list[str] | None, *, gerrit: GerritRest | None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    run, highlighter = init_cli_runtime(args, repository=False, gerrit=gerrit)
    cwd, settings = run.cwd, run.settings
    service = run.gerrit
    projects = project_scope(cwd, settings, projects=list(args.project), all_projects=bool(args.all_projects))
    now = datetime.now(timezone.utc)
    limit = args.limit if args.limit is not None else settings.inbox_limit
    sections = load_inbox(
        service,
        now=now,
        projects=projects,
        all_projects=not projects,
        include_unready=bool(args.include_unready),
        limit=limit,
        sections=(TO_REVIEW, OUTGOING) if args.section is None else (args.section,),
    )
    if limit is not None:
        sections = [InboxSection(s.name, s.query, s.chains[: max(0, limit)]) for s in sections]
    out_fmt = output_format(args)
    if out_fmt == "ai":
        print("\n".join(inbox_ai_lines(sections, projects=projects)))
    elif out_fmt == "json":
        payload = {
            "host": host_from_web_base(service.web_base),
            "generated": iso_utc(now),
            "projects": projects,
            "sections": [
                {
                    "name": section.name,
                    "query": section.query,
                    "summary": section_summary(section.chains),
                    "chains": [chain_json(chain) for chain in section.chains],
                }
                for section in sections
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        _render_text(
            sections,
            projects=projects,
            highlighter=highlighter,
            show_url=bool(args.url),
            verbose=bool(args.verbose),
        )
    return int(ExitCode.OK)


if __name__ == "__main__":
    raise SystemExit(main())
