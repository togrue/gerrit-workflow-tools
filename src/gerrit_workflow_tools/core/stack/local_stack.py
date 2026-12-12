"""Stack inspection helpers for commit ranges and ancestry."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.git.run import (
    GitError,
    commit_sha_or_none,
    git,
    git_out,
    is_unknown_revision,
    unknown_revision_error,
)
from gerrit_workflow_tools.core.git.state import configured_upstream_abbrev, resolve_branch_for_branch_config
from gerrit_workflow_tools.core.git.upstream import gone_upstream, missing_upstream_error
from gerrit_workflow_tools.core.stack.change_id import parse_change_id_footer, validate_change_id_value


logger = logging.getLogger(__name__)


def _resolve_stack_branch(
    cwd: Path | str | None,
    branch: str | None,
    *,
    settings: Settings | None = None,
) -> str:
    """Local branch whose upstream defines the stack, including during rebase."""
    if branch is not None:
        return branch
    snap = settings if settings is not None else Settings.from_cwd(cwd)
    return resolve_branch_for_branch_config(cwd, settings=snap)


def upstream_tracking_tip_and_display(
    cwd: Path | str | None,
    branch: str | None = None,
    *,
    settings: Settings | None = None,
) -> tuple[str, str]:
    """
    Return ``(upstream_tip_sha, display_name)`` for the branch's **upstream** only.

    The local stack is ``<sha>..HEAD`` (same *sha* as the first element here).
    """
    snap = settings if settings is not None else Settings.from_cwd(cwd)
    b = _resolve_stack_branch(cwd, branch, settings=snap)
    display = configured = configured_upstream_abbrev(snap, b)
    if not display:
        upstream_sym = f"{b}@{{upstream}}" if b != "HEAD" else "@{upstream}"
        upstream_name = git("rev-parse", "--abbrev-ref", upstream_sym, cwd=cwd, check=False)
        if upstream_name.returncode != 0:
            raise missing_upstream_error(b, gone=gone_upstream(cwd, b))
        display = upstream_name.stdout.strip()
    upstream_ref = git("rev-parse", "--verify", display, cwd=cwd, check=False)
    if upstream_ref.returncode != 0 and configured and b != "HEAD":
        # Configured, but no such remote-tracking branch: said as gone, as `require_branch_upstream` says it.
        raise missing_upstream_error(b, gone=configured)
    if upstream_ref.returncode != 0:
        raise GitError(
            f"Upstream {display!r} for branch {b!r} does not resolve to a ref. "
            f"Fetch from your remote so the tracking branch exists."
        )
    return (upstream_ref.stdout.strip(), display)


def abbreviated_sha(sha: str) -> str:
    """*sha* as ger shows a commit it did not read through ``git log`` (git's own default length, 7)."""
    return sha[:7]


@dataclass(frozen=True)
class Commit:
    """One commit from a ``git log`` metadata line (subject + full message body)."""

    sha: str
    short_sha: str
    subject: str
    body: str
    change_id: str | None
    """The footer value exactly as written — not necessarily a valid Gerrit id.

    Kept raw so Change-Id validation can report a malformed footer as malformed rather
    than as missing. Anything about to send this to Gerrit reads :attr:`valid_change_id`."""
    tree: str = field(default="", compare=False)
    """The commit's tree, ``""`` where the reader did not ask for it."""
    parents: tuple[str, ...] | None = field(default=None, compare=False)
    """The commit's parents, ``None`` where the reader did not ask for them: a merge has two or more."""

    @property
    def valid_change_id(self) -> str | None:
        """The footer value when it is a well-formed **Change-Id**, else ``None``."""
        return self.change_id if validate_change_id_value(self.change_id)[0] else None


@dataclass(frozen=True)
class StackSnapshot:
    """Upstream tracking tip + ``upstream_tip..HEAD`` commits (one ``git log``)."""

    upstream_tip: str
    commits: tuple[Commit, ...]
    upstream: str = ""
    """The upstream as the user names it (``origin/main``), for advice that quotes it."""

    def carrying(self, change_id: str) -> list[Commit]:
        """The stack commits whose footer is *change_id*, case-insensitively (the grammar accepts either)."""
        want = change_id.lower()
        return [c for c in self.commits if c.valid_change_id and c.valid_change_id.lower() == want]

    def carrying_prefix(self, prefix: str) -> list[Commit]:
        """The stack commits whose footer starts with the **Change-Id prefix** *prefix*, case-insensitively."""
        want = prefix.lower()
        return [c for c in self.commits if c.valid_change_id and c.valid_change_id.lower().startswith(want)]


def get_stack_snapshot(
    cwd: Path | str | None,
    branch: str | None = None,
    *,
    head: str = "HEAD",
    first_parent: bool = True,
    settings: Settings | None = None,
) -> StackSnapshot:
    """The **local stack**: the upstream tip SHA and oldest-first ``upstream_tip..head`` commits.

    The one way to load the stack. It follows first parents only, as Gerrit's relation chain
    does: a merge is one commit of the stack, and the commits it brings in are not walked.
    ``first_parent=False`` is ``--follow-merges``.
    """
    upstream_tip, display = upstream_tracking_tip_and_display(cwd, branch, settings=settings)
    rows_list = commits_in_range(cwd, f"{upstream_tip}..{head}", first_parent=first_parent)
    return StackSnapshot(upstream_tip=upstream_tip, commits=tuple(rows_list), upstream=display)


def merge_base_with_target(
    cwd: Path | str | None,
    branch: str | None = None,
    *,
    head: str = "HEAD",
    settings: Settings | None = None,
) -> tuple[str, str, str]:
    """
    Return ``(rebase_fork, upstream_display, upstream_tip_sha)``.

    *upstream_tip_sha* is ``git rev-parse`` of the branch's ``@{upstream}``; the default
    local stack is ``upstream_tip_sha..head`` (``HEAD`` when *head* is omitted).

    *rebase_fork* is ``merge-base(head, upstream_tip_sha)`` — the onto point for
    ``git rebase -i <fork>`` (not the same commit as *upstream_tip_sha* when histories diverge).
    """
    upstream_tip, display = upstream_tracking_tip_and_display(cwd, branch, settings=settings)
    rebase_fork = git_out("merge-base", head, upstream_tip, cwd=cwd)
    logger.debug(
        "merge_base_with_target: rebase_fork=%s upstream_display=%r upstream_tip=%r",
        rebase_fork[:8],
        display,
        upstream_tip[:8],
    )
    return rebase_fork, display, upstream_tip


def rev_spec_stack_base_to_end(
    cwd: Path | str | None,
    input_arg: str,
    branch: str | None = None,
    *,
    settings: Settings | None = None,
) -> str:
    """``upstream_tip..END`` where END is *input_arg* or the right side of ``left..right``."""
    _fork, _display, upstream_tip = merge_base_with_target(cwd, branch, settings=settings)
    if ".." in input_arg:
        idx = input_arg.index("..")
        right = input_arg[idx + 2 :].strip() or "HEAD"
        logger.debug("rev_spec_stack_base_to_end rev-parse %r (range right)", right)
    else:
        right = input_arg
        logger.debug("rev_spec_stack_base_to_end rev-parse %r (end ref)", right)
    end = git_out("rev-parse", right, cwd=cwd)
    return f"{upstream_tip}..{end}"


# Field separator in `git log --format` (ASCII RS). Avoids NUL in argv (Windows
# subprocess rejects embedded nulls); %x1e is expanded by git, not by the shell.
_RS = "\x1e"
_COMMIT_ROW_FMT = "%H%x1e%h%x1e%T%x1e%P%x1e%s%x1e%B%x1e"
"""Tree and parents ride along: which commits are merges, where a rewrite starts and what a pick
merges onto are then known without asking git again."""
# %ad/%cd are raw "unix_ts tz" under --date=raw (matches commit object / Change-Id hook).
_REWRITE_ROW_FMT = "%H%x1e%T%x1e%P%x1e%an%x1e%ae%x1e%ad%x1e%cn%x1e%ce%x1e%cd%x1e%s%x1e%B%x1e"


def _log_records(cwd: Path | str | None, fmt: str, width: int, *log_args: str) -> list[tuple[str, ...]]:
    """One ``git log`` split into records of *width* fields each.

    %B may contain newlines but not RS, and every record ends with RS, so the text after the
    last RS is the only field to discard. Git puts a newline between commits, so a field after
    RS may start with one. Empty mid-record fields stay: a root commit has an empty %P.
    """
    p = git("log", *log_args, f"--format={fmt}", cwd=cwd, check=False)
    if p.returncode != 0:
        if is_unknown_revision(p.stderr):
            raise unknown_revision_error(cwd, p.stderr, p.returncode)
        raise GitError("git log failed", stderr=p.stderr, returncode=p.returncode)
    fields = [part.lstrip("\n") for part in p.stdout.split(_RS)][:-1]
    if len(fields) % width != 0:
        raise GitError(
            f"git log returned unexpected field count {len(fields)} (not divisible by {width})",
            stderr=p.stdout[:200],
            returncode=1,
        )
    return list(zip(*[iter(fields)] * width, strict=True))


def read_commit_rows(cwd: Path | str | None, *log_args: str) -> list[Commit]:
    """**Commit rows** for whatever *log_args* select (a range, ``--all``, ``--no-walk`` SHAs).

    The one commit reader: a single ``git log`` in ``git log`` order. Raises :class:`GitError`
    when git fails.
    """
    rows = []
    for sha, short_sha, tree, parents, subject, body in _log_records(cwd, _COMMIT_ROW_FMT, 6, *log_args):
        subject, body = squash_cleaned(subject.strip(), body.strip())
        rows.append(
            Commit(
                sha=sha.strip(),
                short_sha=short_sha.strip(),
                subject=subject,
                body=body,
                change_id=parse_change_id_footer(body),
                tree=tree.strip(),
                parents=tuple(parents.split()),
            )
        )
    return rows


_SQUASH_TEMPLATE_HEAD = re.compile(r"# This is a combination of \d+ commits\.")


def squash_cleaned(subject: str, body: str) -> tuple[str, str]:
    """*subject* and *body* as the message will be once a fold underway is done.

    Folding fixups one after the other, ``git rebase`` commits each step with its squash template
    (``# This is a combination of 2 commits.``) and cleans the comments out only at the last.
    Only a message that opens with that template is cleaned: a committed message whose first lines
    merely start with ``# `` is left as it is. A git that says the template in another language
    shows it uncleaned, as git itself does until the fold is done.
    """
    lines = body.splitlines()
    if len(lines) < 2 or not (_SQUASH_TEMPLATE_HEAD.fullmatch(lines[0]) and lines[1].startswith("# ")):
        return subject, body
    kept = "\n".join(line for line in lines if not line.startswith("#")).strip()
    return " ".join(kept.split("\n\n", 1)[0].split()) or subject, kept


@dataclass(frozen=True)
class CommitMeta:
    """Author, date and full message of one commit, as ``ger show`` prints them."""

    author_name: str
    author_email: str | None
    date: str
    body: str

    @property
    def author_line(self) -> str:
        """``Name <email>``, or the name alone without an email."""
        return f"{self.author_name} <{self.author_email}>" if self.author_email else self.author_name


def read_commit_meta(cwd: Path | str | None, sha: str) -> CommitMeta:
    """``Author <email>``, the author date (ISO 8601) and the message body of *sha*, from one ``git show``."""
    lines = git_out("show", "-s", "--no-patch", "--format=%an%n%ae%n%aI%n%B", sha, cwd=cwd).splitlines()
    while lines and lines[-1] == "":
        lines.pop()
    author, email, date = [*lines, "", "", ""][:3]
    body = "\n".join(lines[3:]).rstrip("\n")
    return CommitMeta(author_name=author, author_email=email or None, date=date, body=body)


@dataclass(frozen=True)
class RewriteCommit:
    """One commit with everything a message-only ``commit-tree`` rewrite needs."""

    sha: str
    tree: str
    parents: tuple[str, ...]
    subject: str
    body: str
    ident_env: dict[str, str]
    committer_ident: str


def read_rewrite_rows(cwd: Path | str | None, rev_spec: str) -> list[RewriteCommit]:
    """Oldest-first first-parent commits in *rev_spec* with tree, parents and idents, from one ``git log``.

    A merge's other parents are named in its row but not walked: they stay as they are.
    """
    rows: list[RewriteCommit] = []
    for sha, tree, parents, an, ae, ad, cn, ce, cd, subject, body in _log_records(
        cwd, _REWRITE_ROW_FMT, 11, "--reverse", "--first-parent", "--date=raw", rev_spec
    ):
        rows.append(
            RewriteCommit(
                sha=sha,
                tree=tree,
                parents=tuple(parents.split()),
                subject=subject,
                body=body,
                ident_env={
                    "GIT_AUTHOR_NAME": an,
                    "GIT_AUTHOR_EMAIL": ae,
                    "GIT_AUTHOR_DATE": ad,
                    "GIT_COMMITTER_NAME": cn,
                    "GIT_COMMITTER_EMAIL": ce,
                    "GIT_COMMITTER_DATE": cd,
                },
                committer_ident=f"{cn} <{ce}> {cd}",
            )
        )
    return rows


def commits_in_range(
    cwd: Path | str | None,
    rev_range: str,
    *,
    first_parent: bool = True,
) -> list[Commit]:
    """
    Oldest-first commits in *rev_range* (e.g. ``upstream_tip..HEAD``).

    One ``git log`` call along first-parent edges: the commits a merge brings in are not
    walked. ``first_parent=False`` follows every parent (``--follow-merges``).
    """
    extra: list[str] = ["--first-parent"] if first_parent else []
    return read_commit_rows(cwd, "--reverse", *extra, rev_range)


def merge_commits(cwd: Path | str | None, shas: Sequence[str]) -> frozenset[str]:
    """Which of *shas* are merge commits: one ``git rev-list --no-walk``, none for no *shas*."""
    if not shas:
        return frozenset()
    listed = git("rev-list", "--no-walk", "--min-parents=2", *shas, cwd=cwd, check=False)
    return frozenset(listed.stdout.split())


def pinned_count(cwd: Path | str | None, commits: Sequence[Commit]) -> int:
    """How many of *commits* (oldest first) cannot be replayed elsewhere: the newest merge and all below it.

    ``git rebase`` cannot recreate a merge, so the commits from the bottom up to the newest
    merge stay where they are; the ones above it can still be reordered, folded or dropped.
    No git call when the rows came with their parents (:func:`read_commit_rows`).
    """
    shas = [c.sha for c in commits]
    if all(c.parents is not None for c in commits):  # read with the rows: no git call
        return pinned_below(shas, frozenset(c.sha for c in commits if len(c.parents or ()) > 1))
    return pinned_below(shas, merge_commits(cwd, shas))


def pinned_below(shas: Sequence[str], merges: frozenset[str]) -> int:
    """:func:`pinned_count` for *shas* (oldest first) whose *merges* are already known: no git call."""
    return next((len(shas) - i for i, sha in enumerate(reversed(shas)) if sha in merges), 0)


def rewrite_base(cwd: Path | str | None, snapshot: StackSnapshot, pinned: int) -> str:
    """The commit a rewrite of the local stack replays onto: everything from it down stays as it is.

    The newest merge when the lowest *pinned* commits (:func:`pinned_count`) stay put, else the
    commit the stack sits on. That is not the upstream tip once the upstream has moved on:
    replaying onto the tip would rebase the stack as well, which only ``ger rebase <upstream>`` is
    asked to do. An empty stack sits on ``HEAD``, which is behind the upstream tip or at it.
    """
    if pinned:
        return snapshot.commits[pinned - 1].sha
    if not snapshot.commits:
        return commit_sha_or_none(cwd, "HEAD") or snapshot.upstream_tip
    if (parents := snapshot.commits[0].parents) is not None:  # read with the rows
        return parents[0] if parents else snapshot.upstream_tip
    return commit_sha_or_none(cwd, f"{snapshot.commits[0].sha}^") or snapshot.upstream_tip
