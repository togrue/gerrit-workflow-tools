"""What ``ger push`` reports once ``git push`` ran: errors, reviewer assignments, what was set over REST."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from pathlib import Path

from gerrit_workflow_tools.cli.common import ExitCode
from gerrit_workflow_tools.cli.push.preview import (
    print_not_sent,
    print_ready_boundary_notice,
    update_line,
    update_line_head,
)
from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.push.plan import (
    PushPlan,
    PushRefusal,
    changes_nothing,
    publishable_drafts,
    sent_commits,
)
from gerrit_workflow_tools.core.push.result import NOTHING_TO_PUSH, PushResult
from gerrit_workflow_tools.core.push.targets import PushedChange
from gerrit_workflow_tools.core.push.unchanged import StateUpdateFailure
from gerrit_workflow_tools.core.reviewers.after_push import ReviewerApplyChangeOutcome, ReviewerApplyResult
from gerrit_workflow_tools.core.rewrite.step_outcome import record_outcome
from gerrit_workflow_tools.core.words import counted
from gerrit_workflow_tools.render.style import ANSI_BOLD, ANSI_CYAN, color_short_sha, color_text
from gerrit_workflow_tools.render.summary_highlight import branch_summary_highlighter


def _escape_topic_for_assignment_report(topic: str) -> str:
    return topic.replace("\\", "\\\\").replace('"', '\\"')


def _assignment_attributes_fragment(plan: PushPlan, reviewers_assigned: tuple[str, ...]) -> str:
    parts: list[str] = []
    if plan.options.topic:
        parts.append(f'topic="{_escape_topic_for_assignment_report(plan.options.topic)}"')
    parts.extend(f"r={name}" for name in reviewers_assigned)
    if plan.options.wip:
        parts.append("wip")
    if plan.options.ready:
        parts.append("ready")
    if plan.options.private:
        parts.append("private")
    if plan.options.remove_private:
        parts.append("remove-private")
    return ",".join(parts)


def print_assignment_report(plan: PushPlan, outcomes: list[ReviewerApplyChangeOutcome]) -> None:
    by_cid = {commit.change_id: (commit.sha, commit.subject) for commit in plan.commits if commit.change_id}
    for outcome in outcomes:
        row = by_cid.get(outcome.change_id)
        if row is None:
            continue
        sha, subject = row
        frag = _assignment_attributes_fragment(plan, outcome.reviewers_assigned)
        if not frag:
            continue
        print(f"{sha} {subject} assigned {frag}")


def _failure_lines(failures: Sequence[StateUpdateFailure]) -> list[str]:
    """One line per distinct failure: the same refusal on several commits is said once, naming them."""
    groups: dict[tuple[str, str], list[StateUpdateFailure]] = {}
    for failure in failures:
        groups.setdefault((failure.update.describe(), failure.error), []).append(failure)
    lines = []
    for (what, error), group in groups.items():
        if len(group) == 1:
            lines.append(f"{update_line(group[0].update)}: {error}")
            continue
        shas = ", ".join(color_short_sha(failure.update.change.commit.short_sha) for failure in group)
        lines.append(f"{what} on {len(group)} commits ({shas}): {error}")
    return lines


def print_push_outcome(result: PushResult, plan: PushPlan | None) -> None:  # noqa: C901
    """What happened after ``git push``: errors, reviewer assignments, what was set, warnings.

    Gerrit refusing an option on a change it already had fails the command, so it is an error.
    """
    if result.set_nothing and not (plan is not None and changes_nothing(plan)):  # else said before it ran
        print(NOTHING_TO_PUSH)
        if plan is not None:
            print_not_sent(plan)
            if drafts := publishable_drafts(plan):
                print(f"{counted(drafts, 'draft')} kept: --publish-comments publishes them")
    if result.error_message:
        print(result.error_message, file=sys.stderr)
    if result.reviewers is not None and plan is not None:
        for issue in result.reviewers.issues:
            print(f"{issue.level}: {issue.message}", file=sys.stderr)
        if result.reviewers.outcomes:
            print_assignment_report(plan, result.reviewers.outcomes)
    for update in result.updated:
        print(f"set {update_line(update)}")
    for line in _failure_lines(result.update_failures):
        print(f"error: could not set {line}", file=sys.stderr)
    if result.warning:
        print(result.warning, file=sys.stderr)
    if plan is not None and result.pushed:
        print_pushed(result, plan)
    if result.chain_reviewers is not None:
        print_chain_reviewers(result.chain_reviewers, result.pushed)


def print_chain_reviewers(added: ReviewerApplyResult, pushed: Sequence[PushedChange]) -> None:
    """Who the changes the push created got as reviewers: the people of the rest of their chain."""
    for issue in added.issues:
        print(f"{issue.level}: {issue.message}", file=sys.stderr)
    numbers = {change.commit.valid_change_id: change.number for change in pushed}
    for outcome in added.outcomes:
        change = numbers.get(outcome.change_id) or outcome.change_id[:9]
        print(f"added {', '.join(outcome.reviewers_assigned)} to change {change}, as on the rest of the chain")


def print_pushed(result: PushResult, plan: PushPlan) -> None:
    """ger's own closing lines: each change the push updated, its patch set page, and your drafts on them.

    The URLs come from ``ger.webUrl``; git's remote output names whatever host the server thinks it is.
    """
    print()
    print(color_text(f"Pushed to refs/for/{plan.push_branch}:", f"{ANSI_BOLD}{ANSI_CYAN}"))
    for change in result.pushed:
        where = f"  {change.url}" if change.url else ""
        print(f"    {update_line_head(change.commit)}  change {change.number}, patchset {change.patch_set}{where}")
    sent = {commit.short_sha for commit in sent_commits(plan)}  # drafts elsewhere went over REST, or stay
    drafts = sum(count for sha, count in plan.drafts.items() if sha in sent)
    if drafts:
        print(drafts_line(drafts, published=bool(plan.options.publish_comments)))


def drafts_line(count: int, *, published: bool) -> str:
    """What became of your drafts on the changes a push updated."""
    if published:
        return f"published {count} draft{'s' if count != 1 else ''} with the push"
    stay = "1 draft stays a draft" if count == 1 else f"{count} drafts stay drafts"
    return f"{stay}; publish with `ger reply --publish`, or push with --publish-comments"


def _emit_push_output(result: PushResult) -> None:
    sys.stdout.flush()  # Git's stderr goes out unbuffered, so the preview has to land first.
    for stream, text in ((sys.stdout, result.stdout), (sys.stderr, result.stderr)):
        if not text:
            continue
        stream.write(text)
        if not text.endswith("\n"):
            stream.write("\n")
        stream.flush()


def finish_push(result: PushResult, plan: PushPlan | None) -> int:
    """Print what git and Gerrit said, then the outcome; the exit code."""
    _emit_push_output(result)
    print_push_outcome(result, plan)
    return int(ExitCode.GERRIT) if result.gerrit_failed else result.returncode


def finish_and_record(cwd: Path, result: PushResult, plan: PushPlan) -> int:
    """:func:`finish_push`, and the push's **step outcome** in one line: sent, Gerrit's refusal, nothing."""
    code = finish_push(result, plan)
    if result.error_message:
        missing = re.search(r"branch (\S+) not found", result.error_message)
        more = (
            [
                f"next: Gerrit has no branch {missing[1]}: "
                "make one it has the upstream (`git branch --set-upstream-to=…`)"
            ]
            if missing
            else []
        )
        record_outcome(cwd, "push", result.error_message.removeprefix("error: "), ok=False, more=more)
    elif result.pushed:
        changes = ", ".join(str(change.number) for change in result.pushed)
        sent = f"pushed {counted(len(result.pushed), 'commit')} to refs/for/{plan.push_branch}: change {changes}"
        record_outcome(cwd, "push", sent, ok=code == 0)
    else:
        record_outcome(cwd, "push", NOTHING_TO_PUSH if result.set_nothing else "push done", ok=code == 0)
    return code


def print_refusal(
    cwd: Path,
    branch: str,
    refusal: PushRefusal,
    *,
    first_parent: bool,
    settings: Settings,
) -> None:
    """Why the push did not go: warnings, the ready boundary, the refusal."""
    for warning in refusal.warnings:
        print(warning, file=sys.stderr)
    if refusal.boundary is not None:
        highlighter = branch_summary_highlighter(cwd, branch, first_parent=first_parent, settings=settings)
        print_ready_boundary_notice(refusal.boundary, summary_highlighter=highlighter)
    print(refusal.message, file=sys.stderr)
