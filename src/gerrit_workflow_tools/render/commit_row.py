"""ANSI-colored commit-row rendering for ``ger log`` and ``ger show``."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from gerrit_workflow_tools.core.attention.reasons import Attention
from gerrit_workflow_tools.core.stack.change_status import LogCommit
from gerrit_workflow_tools.render.status_fmt import (
    MERGED,
    PRIVATE,
    SUBMITTABLE,
    attention_hints,
    code_review_token,
    comments_token,
    patchset_token,
    primary_attention_hint,
    verified_token,
)
from gerrit_workflow_tools.render.style import (
    ANSI_DIM,
    ANSI_DIM_GRAY,
    ANSI_GREEN,
    ANSI_LIGHT_GREEN,
    ANSI_RED,
    ANSI_RESET,
    ANSI_STRIKE,
    ANSI_YELLOW,
    color_short_sha,
    color_text,
    format_link,
    is_color_enabled,
    truncate,
    visible_len,
)
from gerrit_workflow_tools.render.summary_highlight import SummaryHighlighter


# Fixed width for the abbreviated SHA so status columns line up across commits.
_STATUS_SHA_COL_WIDTH = 8

# A subject cut to fit the terminal keeps at least this much, even if the row then wraps.
MIN_SUBJECT_WIDTH = 20

_PATCHSET_COLOR: dict[str, str] = {
    "a": ANSI_DIM,
    "m": ANSI_GREEN,
    "!": ANSI_RED,
    "?": ANSI_YELLOW,
    "p": ANSI_GREEN,
    "n": ANSI_YELLOW,
    "o": ANSI_RED,
    "-": ANSI_DIM,
}

_VERIFIED_COLOR: dict[str, str] = {
    "v+1": ANSI_GREEN,
    "v-1": ANSI_RED,
    "v0 ": ANSI_DIM,
    "v? ": ANSI_DIM,
}

_CODE_REVIEW_COLOR: dict[str, str] = {
    "cr+2": ANSI_GREEN,
    "cr+1": ANSI_LIGHT_GREEN,
    "cr0 ": ANSI_DIM,
    "cr-1": ANSI_YELLOW,
    "cr-2": ANSI_RED,
    "cr? ": ANSI_DIM,
}


@dataclass(frozen=True)
class RowLayout:
    """How ``ger log`` lays out its rows: the first column's label per SHA, and whether every hint shows."""

    labels: Mapping[str, str] = field(default_factory=dict)
    """SHA → first-column label (``status_fmt.log_labels``); a commit not in it shows its short SHA."""
    all_hints: bool = True
    """Every attention hint, or only the most important one (:func:`primary_attention_hint`)."""


DEFAULT_LAYOUT = RowLayout()


def _status_sha_column(label: str) -> str:
    return label.ljust(max(_STATUS_SHA_COL_WIDTH, len(label) + 1))


def fmt_summary_strike(summary: str) -> str:
    """Strike through the commit summary (ANSI SGR 9) when colour is on; else plain, so ``grep`` still finds it.

    The ``# abandoned`` hint says it either way.
    """
    if is_color_enabled():
        return f"{ANSI_STRIKE}{summary}{ANSI_RESET}"
    return summary


def fmt_patchset_column(commit: LogCommit) -> str:
    """Single-letter patchset column with ANSI color."""
    tok = patchset_token(commit)
    return color_text(tok, _PATCHSET_COLOR.get(tok, ANSI_DIM))


def fmt_verified(v: int | None) -> str:
    """Three-char verified label with ANSI color."""
    tok = verified_token(v)
    return color_text(tok, _VERIFIED_COLOR.get(tok, ANSI_DIM))


def fmt_code_review(cr: int | None) -> str:
    """Four-char code-review label with ANSI color."""
    tok = code_review_token(cr)
    return color_text(tok, _CODE_REVIEW_COLOR.get(tok, ANSI_DIM))


def fmt_comments(count: int, to_answer: int | None = None) -> str:
    """Three-char comment indicator with ANSI color: dim when none of them is left to answer (*to_answer*,
    else every one is): each waits on the other side or on your push."""
    tok = comments_token(count)
    return color_text(tok, ANSI_YELLOW if (count if to_answer is None else to_answer) > 0 else ANSI_DIM)


def primary_line_prefix(commit: LogCommit, layout: RowLayout = DEFAULT_LAYOUT) -> str:
    """Text before the subject on the primary line (through ``  # ``)."""
    sha = color_short_sha(_status_sha_column(layout.labels.get(commit.sha, commit.short_sha)))
    push = fmt_patchset_column(commit)
    if commit.pushed:
        verified = fmt_verified(commit.verified)
        cr = fmt_code_review(commit.code_review)
        comments = fmt_comments(commit.comments_unresolved, commit.comments_to_answer)
    else:
        verified = "   "
        cr = "    "
        comments = "   "
    return f"{sha} {push} {verified} {cr} {comments} # "


def continuation_indent(commit: LogCommit, layout: RowLayout = DEFAULT_LAYOUT) -> int:
    """Column where the subject starts; continuation lines align using visible_len on the prefix."""
    return visible_len(primary_line_prefix(commit, layout))


def primary_line(
    commit: LogCommit,
    *,
    summary_highlighter: SummaryHighlighter | None = None,
    layout: RowLayout = DEFAULT_LAYOUT,
) -> str:
    summ = fmt_summary_strike(commit.summary) if commit.abandoned else commit.summary
    if summary_highlighter is not None and not commit.abandoned:
        summ = summary_highlighter.highlight(summ, sha=commit.sha)
    return f"{primary_line_prefix(commit, layout)}{summ}"


_HINT_COLOR: dict[str, str] = {
    Attention.ABANDONED: ANSI_RED,
    Attention.MERGED_DRIFT: ANSI_RED,
    Attention.WIP: ANSI_YELLOW,
    PRIVATE: ANSI_DIM_GRAY,
    Attention.CI_FAILED: ANSI_RED,
    Attention.UNRESOLVED_COMMENTS: ANSI_YELLOW,
    Attention.DRAFTS_TO_PUBLISH: ANSI_DIM_GRAY,
    Attention.NO_REVIEWERS: ANSI_DIM_GRAY,
    SUBMITTABLE: ANSI_GREEN,
    Attention.AHEAD_OF_GERRIT: ANSI_YELLOW,
    Attention.DIVERGED: ANSI_RED,
    Attention.OUTDATED_PATCHSET: ANSI_RED,
    Attention.REVIEW_ISSUES: ANSI_YELLOW,
    MERGED: ANSI_GREEN,
}
"""Colour per hint key; a terminal hint not listed (missing Change-Id, not-pushed, …) is yellow."""


def attention_tokens(commit: LogCommit, *, all_hints: bool = True) -> list[tuple[str, str]]:
    """Attention (text, ANSI-color) pairs for the trailing annotation column: :func:`attention_hints`, coloured.

    Without *all_hints*, only the most important one (:func:`primary_attention_hint`).
    """
    hints = attention_hints(commit) if all_hints else primary_attention_hint(commit)
    return [(text, _HINT_COLOR.get(key, ANSI_YELLOW)) for key, text in hints]


def attention_suffix(commit: LogCommit, *, all_hints: bool = True) -> str:
    tokens = attention_tokens(commit, all_hints=all_hints)
    if not tokens:
        return ""
    rendered: list[str] = [color_text("# ", ANSI_DIM)]
    for idx, (text, code) in enumerate(tokens):
        if idx:
            rendered.append(color_text(", ", ANSI_DIM))
        rendered.append(color_text(text, code))
    return "".join(rendered)


def attention_column(
    commits: list[LogCommit],
    *,
    summary_highlighter: SummaryHighlighter | None = None,
    layout: RowLayout = DEFAULT_LAYOUT,
) -> int:
    widths = [
        visible_len(primary_line(commit, summary_highlighter=summary_highlighter, layout=layout))
        for commit in commits
        if attention_tokens(commit)
    ]
    if not widths:
        return 0
    return max(widths) + 2


def oneline_body(
    commit: LogCommit,
    *,
    summary_highlighter: SummaryHighlighter | None = None,
    attention_col: int = 0,
    layout: RowLayout = DEFAULT_LAYOUT,
) -> str:
    """Oneline text through attention suffix; excludes Gerrit URL."""
    base = primary_line(commit, summary_highlighter=summary_highlighter, layout=layout)
    suffix = attention_suffix(commit, all_hints=layout.all_hints)
    if suffix:
        gap = max(2, attention_col - visible_len(base)) if attention_col else 2
        base = f"{base}{' ' * gap}{suffix}"
    return base


def attention_summary(commit: LogCommit, *, leave_out: frozenset[str] = frozenset()) -> str:
    """One line on what *commit* needs: its attention reasons (but *leave_out*), else whether Gerrit has it.

    Empty when every reason is left out (a line of its own says it).
    """
    if commit.attention_reasons:
        reasons = [reason for reason in commit.attention_reasons if reason not in leave_out]
        return "attention: " + ", ".join(reasons) if reasons else ""
    if not commit.pushed:
        return "not on Gerrit"
    return "ok"


def votes_text(commit: LogCommit) -> str:
    """Who voted what: ``Code-Review +2 Alice, -1 Bob · Verified +1 CI``; empty without votes."""
    by_label: dict[str, list[str]] = {}
    for vote in commit.votes:
        by_label.setdefault(vote.label, []).append(f"{vote.value:+d} {vote.by}")
    return " · ".join(f"{label} {', '.join(votes)}" for label, votes in by_label.items())


def show_headline(commit: LogCommit) -> str:
    """``commit <sha> <status cols>  # <attention>`` — same tokens as ``ger log``, with no padding at the end."""
    parts = [f"commit {color_short_sha(commit.short_sha)}", fmt_patchset_column(commit)]
    if commit.pushed:
        # A column's own padding (``v? ``) lines rows up in ger log; a headline stands alone.
        v, cr = verified_token(commit.verified), code_review_token(commit.code_review)
        parts += [color_text(v.strip(), _VERIFIED_COLOR.get(v, ANSI_DIM))]
        parts += [color_text(cr.strip(), _CODE_REVIEW_COLOR.get(cr, ANSI_DIM))]
        if commit.comments_unresolved > 0:
            parts.append(fmt_comments(commit.comments_unresolved, commit.comments_to_answer))
    base = " ".join(parts)
    suffix = attention_suffix(commit)
    return f"{base}  {suffix}" if suffix else base


def oneline_line(  # noqa: PLR0913
    commit: LogCommit,
    *,
    summary_highlighter: SummaryHighlighter | None = None,
    include_url: bool,
    attention_col: int = 0,
    url_start_visible: int | None = None,
    layout: RowLayout = DEFAULT_LAYOUT,
) -> str:
    body = oneline_body(commit, summary_highlighter=summary_highlighter, attention_col=attention_col, layout=layout)
    if include_url and commit.gerrit_url:
        url_text = color_text(format_link(commit.gerrit_url), ANSI_DIM)
        if url_start_visible is not None:
            pad = max(url_start_visible - visible_len(body), 2)
            return f"{body}{' ' * pad}{url_text}"
        return f"{body}  {url_text}"
    return body


def fit_subjects(
    commits: list[LogCommit], width: int, *, show_url: bool, layout: RowLayout = DEFAULT_LAYOUT
) -> list[LogCommit]:
    """*commits* with each subject cut (``…``) so its row, hints and URL included, fits *width* columns.

    Hints line up in one column and URLs in another, so a row leaves room for the widest of each.
    A row without hints may use theirs.
    """
    if not commits:
        return commits
    prefix = max(visible_len(primary_line_prefix(c, layout)) for c in commits)
    all_hints = layout.all_hints
    hints = max(
        (visible_len(attention_suffix(c, all_hints=all_hints)) + 2 for c in commits if attention_tokens(c)), default=0
    )
    url = max(
        (visible_len(format_link(c.gerrit_url)) + 2 for c in commits if show_url and c.gerrit_url),
        default=0,
    )
    fitted: list[LogCommit] = []
    for commit in commits:
        room = max(width - prefix - url - (hints if attention_tokens(commit) else 0), MIN_SUBJECT_WIDTH)
        cut = truncate(commit.summary, room)
        fitted.append(replace(commit, summary=cut) if cut != commit.summary else commit)
    return fitted
