"""The detail lines below a ``ger log`` / ``ger show`` commit row: CI pipelines, reviewers, Change-Id."""

from __future__ import annotations

from dataclasses import replace

from gerrit_workflow_tools.core.ci_links import CiPipeline, CiVerdict
from gerrit_workflow_tools.core.gerrit_change_status import LogCommit
from gerrit_workflow_tools.render.style import (
    ANSI_DIM,
    ANSI_DIM_GRAY,
    ANSI_GREEN,
    ANSI_RED,
    ANSI_YELLOW,
    color_text,
    format_link,
    is_hyperlink_enabled,
)


_DETAIL_LABEL_WIDTH = len("Change-Id:")


def _detail_label(text: str) -> str:
    return color_text(text.ljust(_DETAIL_LABEL_WIDTH), ANSI_DIM)


def _detail_value_pad() -> str:
    return " " * (_DETAIL_LABEL_WIDTH + 1)


def _ci_state_color(state: str, *, outdated: bool = False, verdict: CiVerdict | None = None) -> str:
    if outdated:
        return ANSI_DIM_GRAY
    if verdict is CiVerdict.UNSTABLE:
        return ANSI_YELLOW
    if state == "FAILED":
        return ANSI_RED
    if state == "SUCCESSFUL":
        return ANSI_GREEN
    return ANSI_DIM


def _format_ci_pipeline_item(pipeline: CiPipeline) -> str:
    color = _ci_state_color(pipeline.state, outdated=pipeline.outdated, verdict=pipeline.verdict)
    # An unstable build says so in words: colour alone is lost in a pipe.
    label = f"{pipeline.label} (unstable)" if pipeline.verdict is CiVerdict.UNSTABLE else pipeline.label
    if pipeline.url and is_hyperlink_enabled():
        return color_text(format_link(pipeline.url, label=label), color)
    if pipeline.url:
        return color_text(f"{label} {pipeline.url}", color)
    return color_text(label, color)


def _pipelines_for_display(commit: LogCommit, *, verbose_level: int = 1) -> list[CiPipeline]:
    if commit.ci_pipelines:
        pipelines = commit.ci_pipelines
    elif commit.ci_links:
        pipelines = [
            CiPipeline(label=link.label, state="FAILED", url=link.url, verdict=link.verdict) for link in commit.ci_links
        ]
    else:
        pipelines = [CiPipeline(label=name, state="FAILED", url=None) for name in commit.ci_failures]

    if commit.ci_patchset:  # the last pushed patchset's builds: dim, not about this code
        pipelines = [replace(p, outdated=True) for p in pipelines]
    if verbose_level >= 2:
        return pipelines
    return [p for p in pipelines if p.state == "FAILED" or p.outdated]


def format_ci_lines(commit: LogCommit, *, verbose_level: int = 1) -> list[str]:
    """Indented CI continuation lines, or empty when there is no CI data."""
    pipelines = _pipelines_for_display(commit, verbose_level=verbose_level)
    if not pipelines:
        return []

    label = _detail_label("CI:")
    items = [_format_ci_pipeline_item(p) for p in pipelines]
    if commit.ci_patchset:
        items.append(color_text(f"(patchset {commit.ci_patchset.number}, before your local changes)", ANSI_DIM))
    if is_hyperlink_enabled():
        return [f"{label} {' '.join(items)}"]
    pad = _detail_value_pad()
    return [f"{label} {items[0]}", *(f"{pad}{item}" for item in items[1:])]


def format_change_id_line(change_id: str | None) -> str | None:
    if not change_id:
        return None
    return f"{_detail_label('Change-Id:')} {change_id}"


def format_reviewers_line(commit: LogCommit) -> str | None:
    """``Reviewers: alice, bob (cc: carol)``, or ``None`` when Gerrit lists nobody on the change."""
    reviewers = [r.slug for r in commit.reviewers if not r.cc]
    ccs = [r.slug for r in commit.reviewers if r.cc]
    if not reviewers and not ccs:
        return None
    parts = [", ".join(reviewers)] if reviewers else []
    if ccs:
        parts.append(color_text(f"(cc: {', '.join(ccs)})", ANSI_DIM))
    return f"{_detail_label('Reviewers:')} {' '.join(parts)}"


def continuation_lines(
    commit: LogCommit,
    *,
    verbose_level: int = 0,
    show_change_id: bool = False,
) -> list[str]:
    """Continuation detail lines below the primary oneline row."""
    lines: list[str] = []
    if verbose_level >= 1:
        lines.extend(format_ci_lines(commit, verbose_level=verbose_level))
        reviewers_line = format_reviewers_line(commit)
        if reviewers_line:
            lines.append(reviewers_line)
    if show_change_id:
        change_line = format_change_id_line(commit.change_id)
        if change_line:
            lines.append(change_line)
    return lines
