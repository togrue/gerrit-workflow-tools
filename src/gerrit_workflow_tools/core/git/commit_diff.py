"""What one commit changed: its files against the first parent, and a file's text at a revision.

The commit message counts as a file of a comparison, under Gerrit's name for it (:data:`COMMIT_MSG`).
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from gerrit_workflow_tools.core.git.run import (
    GitError,
    UnknownRevisionError,
    commit_sha_or_none,
    git,
    is_unknown_revision,
)
from gerrit_workflow_tools.core.stack.local_stack import CommitMeta


EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
"""Git's empty tree: what a root commit is diffed against."""

COMMIT_MSG = "/COMMIT_MSG"
"""Gerrit's name for the commit message as a file: the path comments on it carry, and what a
comparison lists it as (:meth:`FileChange.commit_message`, :func:`file_text`)."""

_DIFF_FLAGS = ("-M", "-z", "--no-color", "--no-relative", "--no-ext-diff")


@dataclass(frozen=True)
class FileChange:
    """One file a commit touched."""

    path: str
    status: str
    """Git's status letter: ``A``, ``M``, ``D``, ``R`` (renamed), ``C`` (copied), ``T`` (type changed)."""
    old_path: str | None = None
    """Where a renamed or copied file came from."""
    insertions: int | None = None
    deletions: int | None = None
    """Line counts; both ``None`` for a binary file."""

    @classmethod
    def commit_message(cls, old: str | None, new: str) -> FileChange | None:
        """The commit message as a file of a comparison, from *old* to *new*; ``None`` when unchanged.

        *old* ``None``: compared with the base commit, which has no message of the change, so all
        of *new* is added, as Gerrit shows it.
        """
        if old == new:
            return None
        before, after = (old or "").splitlines(), new.splitlines()
        insertions = deletions = 0
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
            deletions += i2 - i1 if tag in ("replace", "delete") else 0
            insertions += j2 - j1 if tag in ("replace", "insert") else 0
        return cls(COMMIT_MSG, "A" if old is None else "M", insertions=insertions, deletions=deletions)


@dataclass(frozen=True)
class CommitDiff:
    """The files one commit changed against its first parent."""

    commit: str
    base: str
    """The first parent, or :data:`EMPTY_TREE` for a root commit."""
    files: list[FileChange]


def _changed_files(fields: list[str]) -> list[FileChange]:
    """The files of one ``git diff --raw --numstat -z``: its raw records, then its line counts.

    A raw record is ``:<modes> <ids> <letter>[score]`` followed by the path (old and new path
    for a rename or copy). A count is ``<added>\t<deleted>\t<path>``, or for a rename
    ``<added>\t<deleted>\t`` followed by the old and new path; ``-`` counts mean binary.
    """
    rows: list[tuple[str, str, str | None]] = []
    counts: dict[str, tuple[int | None, int | None]] = {}
    i = 0
    while i < len(fields) and fields[i]:
        field = fields[i]
        if field.startswith(":"):
            letter = field.rsplit(" ", 1)[-1][:1]
            if letter in "RC" and i + 2 < len(fields):
                rows.append((letter, fields[i + 2], fields[i + 1]))
                i += 3
            elif i + 1 < len(fields):
                rows.append((letter, fields[i + 1], None))
                i += 2
            else:
                break
            continue
        added, _, rest = field.partition("\t")
        deleted, _, path = rest.partition("\t")
        if not path and i + 2 < len(fields):  # rename: counts, then old and new path as own fields
            path = fields[i + 2]
            i += 2
        counts[path] = (int(added) if added.isdigit() else None, int(deleted) if deleted.isdigit() else None)
        i += 1
    return [FileChange(path, letter, old_path, *counts.get(path, (None, None))) for letter, path, old_path in rows]


def diff_between(cwd: Path | str | None, base: str, commit: str, paths: Sequence[str] = ()) -> list[FileChange]:
    """The files that differ from *base* to *commit*, renames detected; only *paths* when given.

    One ``git diff`` gives the status letters and the line counts: on Windows, starting git
    costs more than the diff itself.
    """
    limit = ("--", *paths) if paths else ()
    fields = git("diff", "--raw", "--numstat", *_DIFF_FLAGS, base, commit, *limit, cwd=cwd).stdout.split("\0")
    return _changed_files(fields)


def commit_diff(cwd: Path | str | None, rev: str) -> CommitDiff:
    """The files *rev* changed against its first parent, renames detected."""
    commit = commit_sha_or_none(cwd, rev)
    if commit is None:
        raise UnknownRevisionError(f"unknown revision {rev!r}")
    base = commit_sha_or_none(cwd, f"{commit}^") or EMPTY_TREE
    return CommitDiff(commit=commit, base=base, files=diff_between(cwd, base, commit))


@dataclass(frozen=True)
class ShownCommitDiff:
    """A commit's files against its first parent, with its author and message."""

    diff: CommitDiff
    meta: CommitMeta

    @property
    def message_change(self) -> FileChange | None:
        """The commit message against the base commit: all of it added."""
        return FileChange.commit_message(None, self.meta.body)


# Commit id, parents, author name, email and date, message: NUL-separated, as the -z diff after them.
_SHOW_FORMAT = "%H%x00%P%x00%an%x00%ae%x00%aI%x00%B%x00"


def show_commit_diff(cwd: Path | str | None, rev: str) -> ShownCommitDiff:
    """:func:`commit_diff` and ``local_stack.read_commit_meta`` in one ``git show``.

    Starting git is what costs on Windows: one call instead of four (resolve, parent, diff, message).
    A merge is diffed against its first parent, a root commit against the empty tree.
    """
    shown = git(
        "show",
        "--raw",
        "--numstat",
        "--root",
        "--diff-merges=first-parent",
        *_DIFF_FLAGS,
        f"--format={_SHOW_FORMAT}",
        f"{rev}^{{commit}}",
        "--",
        cwd=cwd,
        check=False,
    )
    if shown.returncode != 0:
        unknown = is_unknown_revision(shown.stderr) or "bad revision" in shown.stderr
        raise (UnknownRevisionError if unknown else GitError)(
            f"unknown revision {rev!r}" if unknown else f"git show {rev} failed: {shown.stderr.strip()}",
            stderr=shown.stderr,
            returncode=shown.returncode,
        )
    commit, parents, author, email, date, message, rest = shown.stdout.split("\0", 6)
    base = parents.split(" ", 1)[0] or EMPTY_TREE
    files = _changed_files(rest.lstrip("\0\n").split("\0"))
    meta = CommitMeta(author_name=author, author_email=email or None, date=date, body=message.rstrip("\n"))
    return ShownCommitDiff(CommitDiff(commit=commit, base=base, files=files), meta)


def file_text(cwd: Path | str | None, rev: str, path: str) -> str | None:
    """Text of *path* at *rev* (a commit or tree); ``None`` when the file is not there.

    :data:`COMMIT_MSG` is the commit's message, ending in a newline; a tree has none.
    """
    if path == COMMIT_MSG:
        shown = git("log", "-1", "--format=%B", rev, "--", cwd=cwd, check=False)
        return f"{shown.stdout.rstrip(chr(10))}\n" if shown.returncode == 0 and rev != EMPTY_TREE else None
    shown = git("show", f"{rev}:{path}", cwd=cwd, check=False)
    return shown.stdout if shown.returncode == 0 else None


@dataclass(frozen=True)
class DiffLine:
    """One line of a commit's unified diff, numbered on each side as ``ger comment`` counts lines (from 1)."""

    kind: str
    """``file`` (a file's header lines), ``hunk`` (``@@ … @@``), ``context``, ``added``, ``removed``, ``note``."""
    text: str
    old: int | None = None
    new: int | None = None
    """The line's number in the new version, where it has one: what ``ger comment PATH:LINE`` takes."""


_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_IN_HUNK = {"+": "added", "-": "removed", " ": "context"}


def numbered_diff(cwd: Path | str | None, rev: str) -> list[DiffLine]:
    """*rev*'s changes against its first parent, as ``git show`` diffs them, each line numbered."""
    flags = ("--format=", "--patch", "-M", "--no-color", "--no-ext-diff", "--no-relative", "--diff-merges=first-parent")
    return number_diff(git("show", *flags, f"{rev}^{{commit}}", "--", cwd=cwd).stdout.splitlines())


def number_diff(lines: Sequence[str]) -> list[DiffLine]:
    """Unified diff *lines*, each with its old and new line number where it has one."""
    out: list[DiffLine] = []
    old = new = 0
    in_hunk = False
    for line in lines:
        if match := _HUNK.match(line):
            old, new, in_hunk = int(match[1]), int(match[2]), True
            out.append(DiffLine("hunk", line))
            continue
        kind = _IN_HUNK.get(line[:1] or " ") if in_hunk else None
        if kind is None:  # a file's header, or "\ No newline at end of file"
            in_hunk = in_hunk and line.startswith("\\")
            out.append(DiffLine("note" if in_hunk else "file", line))
            continue
        out.append(DiffLine(kind, line, None if kind == "added" else old, None if kind == "removed" else new))
        old += kind != "added"
        new += kind != "removed"
    return out
