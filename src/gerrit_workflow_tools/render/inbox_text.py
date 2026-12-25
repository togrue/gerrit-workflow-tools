"""``ger inbox``'s human text: by inbox section, one row per review chain, its members as a tree below.

A chain's row is its entry point and how far it has come: the chain top's number (the link to
Gerrit), its **chain progress** bar, and (to review) the owner and the clock. Never a subject: the
tree below names every member, base first, each with a mark in its progress colour. Cells are
padded to the widest of the section so the bars line up.
"""

from __future__ import annotations

import sys

from gerrit_workflow_tools.core.attention.reasons import Attention
from gerrit_workflow_tools.core.review.chain import ChainMember, ReviewChain, format_age
from gerrit_workflow_tools.core.review.chain_progress import MemberProgress, chain_progress, member_progress
from gerrit_workflow_tools.core.review.inbox import OUTGOING, TO_REVIEW, InboxSection, not_ready_why, section_summary
from gerrit_workflow_tools.core.stack.changeish import change_label
from gerrit_workflow_tools.core.words import counted
from gerrit_workflow_tools.render.status_fmt import AUTHOR, REVIEWER, SECTION_HEADINGS, member_hints
from gerrit_workflow_tools.render.style import (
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
from gerrit_workflow_tools.render.summary_highlight import SummaryHighlighter
from gerrit_workflow_tools.render.wrap import say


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
    """Identity of a chain or member, as every changeish argument takes it back; ``ger log``'s SHA cyan.

    With terminal hyperlinks on, the label opens the change: no URL line is needed below the row.
    """
    label = color_short_sha(change_label(number))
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


def _member_lines(
    chain: ReviewChain,
    *,
    highlighter: SummaryHighlighter,
    show_url: bool,
    outgoing: bool,
    drafted: frozenset[int],
) -> list[str]:
    """Every member, base first: a mark in its progress colour, its number, its subject, and what
    holds it up (:func:`member_hints`) in the same colour, then your drafts on it."""
    width = max(len(member.subject) for member in chain.members)
    lines = []
    for i, member in enumerate(chain.members, 1):
        color, mark = _PROGRESS_STYLE[member_progress(member)]
        branch = color_text("└" if i == chain.depth else "├", ANSI_DIM)
        dot = color_text("●", color) if is_color_enabled() else mark
        note = _member_note(member, color, outgoing=outgoing, drafted=member.number in drafted)
        subject = highlighter.highlight(member.subject) + " " * (width - len(member.subject)) * bool(note)
        lines.append(f"    {branch} {dot} {_fmt_change_number(member.number, member.url)}  {subject}{note}".rstrip())
        if show_url and member.url and not is_hyperlink_enabled():
            rail = color_text("│", ANSI_DIM) if i < chain.depth else " "
            lines.append(f"    {rail}       {color_text(member.url, ANSI_DIM)}")
    return lines


def _member_note(member: ChainMember, color: str, *, outgoing: bool, drafted: bool) -> str:
    """What holds *member* up, in its progress colour; ``drafts of yours`` where ``ger reply --publish`` sends some.

    To review, a member the queue leaves out says why it is not ready (``not ready: not verified yet``).
    """
    hints = member_hints(member, side=REVIEWER if outgoing else AUTHOR)
    parts = [color_text(", ".join(text for _reason, text in hints), color)] if hints else []
    if not outgoing and not member.matched:
        parts.insert(0, color_text(f"not ready: {not_ready_why(member)}", ANSI_DIM))
    said = any(reason == Attention.DRAFTS_TO_PUBLISH for reason, _text in hints)  # "1 draft to publish" says it
    parts += [color_text("drafts of yours", ANSI_YELLOW)] if drafted and not said else []
    return f"  {color_text(', ', ANSI_DIM).join(parts)}" if parts else ""


def _heading(section: InboxSection) -> str:
    """``━━ To review  3 chains · 2 your turn · 1 not ready (--unready shows it)``,
    ``━━ Outgoing  27 chains · 8 need you``.

    *To review* says how many are your turn when some wait on their author for another round.
    """
    chains = [*section.chains, *section.others]
    parts = [counted(len(chains), "chain")] if chains else []
    if section.waiting_on_author:
        parts.append(f"{len(section.waiting_on_you)} your turn")
    if section.name == OUTGOING and chains:
        needing = section_summary(section)["needs_author"]
        parts.append(f"{needing} need{'s' if needing == 1 else ''} you")
    if section.not_ready:
        parts.append(f"{section.not_ready} not ready (--unready shows {'it' if section.not_ready == 1 else 'them'})")
    title = color_text(f"━━ {SECTION_HEADINGS[section.name].capitalize()}", f"{ANSI_BOLD}{ANSI_CYAN}")
    return f"{title}  {color_text(' · '.join(parts), ANSI_DIM)}" if parts else title


def _review_hint(chain: ReviewChain) -> str:
    """The command that starts on the chain waiting longest: at its bottom, where review begins.

    Named by the row's change, with ``ger review --bottom``: the same command works for every row.
    """
    if chain.depth == 1:
        return f"next: ger review {change_label(chain.top.number)}"
    return f"next: ger review {change_label(chain.top.number)} --bottom, then --next"


def _others_line(section: InboxSection) -> str:
    """The chains :meth:`InboxSection.overview` left out, counted by what they wait for:
    ``16 more waiting on others (--outgoing)``, ``4 more: 2 waiting on others, 1 submittable, 1 WIP (--outgoing)``."""
    others, more = section.others, " more" if section.chains else ""
    wip = sum(chain.work_in_progress for chain in others)
    ready = sum(not c.work_in_progress and all(member.submittable for member in c.members) for c in others)
    counts = ((len(others) - ready - wip, "waiting on others"), (ready, "submittable"), (wip, "WIP"))
    parts = [(n, what) for n, what in counts if n]
    said = f" {parts[0][1]}" if len(parts) == 1 else ": " + ", ".join(f"{n} {what}" for n, what in parts)
    return color_text(f"{len(others)}{more}{said} (--outgoing)", ANSI_DIM)


def _render_section(
    section: InboxSection, *, highlighter: SummaryHighlighter, show_url: bool, member_urls: bool
) -> None:
    chains = section.chains
    outgoing = section.name == OUTGOING
    print(_heading(section))
    if not chains:
        print(f"  {_others_line(section)}" if section.others else color_text(_EMPTY[section.name], ANSI_DIM))
        return
    rows = [_chain_cells(chain, outgoing=outgoing) for chain in chains]
    widths = [max(visible_len(row[i]) for row in rows) for i in range(len(rows[0]))]
    for n, (chain, cells) in enumerate(zip(chains, rows, strict=True)):
        if n:
            print()
        print(f"  {_pad(cells, widths)}".rstrip())
        if show_url and chain.url and not is_hyperlink_enabled():  # else the row's cN opens it
            print(f"  {color_text(chain.url, ANSI_DIM)}")
        lines = _member_lines(
            chain, highlighter=highlighter, show_url=member_urls, outgoing=outgoing, drafted=section.drafted
        )
        for line in lines:
            print(line)
    if section.others:
        print(f"\n  {_others_line(section)}")
    if not outgoing and (yours := section.waiting_on_you):
        print()
        say(_review_hint(max(yours, key=lambda chain: chain.unreviewed_age_seconds)), file=sys.stdout, dim=True)


def render_inbox_text(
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
