"""Change-Id parsing and validation helpers for local commits."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from gerrit_workflow_tools.core.git.run import GitError, git_out
from gerrit_workflow_tools.core.stack.changeish import CHANGE_ID_RE


# Gerrit Change-Id line value: I + 40 hex digits, either case. The grammar itself lives in
# core.stack.changeish; this alias keeps footer validation reading naturally at its call sites.
CHANGE_ID_VALUE_RE = CHANGE_ID_RE

# Footer line: the trailer key is case-insensitive (as git treats trailer keys), and the
# value is captured verbatim so callers can tell a *malformed* Change-Id from a missing one.
# Judging the value is validate_change_id_value's job, not the regex's.
CHANGE_ID_FOOTER_RE = re.compile(r"^Change-Id:\s*(\S+)\s*$", re.IGNORECASE)
CHANGE_ID_ANY_LINE_RE = re.compile(r"^\s*Change-Id:\s*\S+\s*$", re.IGNORECASE)
# A line of a trailer block (``Token: value``), as git interpret-trailers reads one.
TRAILER_LINE_RE = re.compile(r"^[A-Za-z0-9-]+:\s")
EMPTY_TREE_HASH = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


@dataclass
class ChangeIdIssue:
    """Represents a single Change-Id validation issue for one commit."""

    kind: ChangeIdIssueKind
    sha: str
    short_sha: str
    detail: str
    severity: IssueSeverity


@dataclass(frozen=True)
class ChangeIdRow:
    """Named row used by Change-Id validators."""

    sha: str
    short_sha: str
    change_id: str | None


class ChangeIdIssueKind(str, Enum):
    """Bounded issue categories for Change-Id validation."""

    MISSING = "missing"
    DUPLICATE = "duplicate"
    MALFORMED = "malformed"


class IssueSeverity(str, Enum):
    """Bounded severities for validation issues."""

    ERROR = "error"
    WARNING = "warning"


class ChangeIdIssuesError(Exception):
    """Local commits whose Change-Id is missing or malformed (``MISSING_CHANGE_ID``); one line per issue.

    Raised through :func:`change_id_issues_error`, which picks :class:`DuplicateChangeIdError`
    when the first issue is a duplicate: the exit code is the first issue's.
    """

    def __init__(self, message: str, issues: Sequence[ChangeIdIssue]) -> None:
        super().__init__(message)
        self.issues = list(issues)


class DuplicateChangeIdError(ChangeIdIssuesError):
    """The same Change-Id on more than one local commit (``DUPLICATE_CHANGE_ID``)."""


def change_id_issues_error(issues: Sequence[ChangeIdIssue], message: str) -> ChangeIdIssuesError:
    """The error *issues* are worth, saying *message*: a duplicate first is a duplicate, else a missing one."""
    duplicate = bool(issues) and issues[0].kind == ChangeIdIssueKind.DUPLICATE
    return (DuplicateChangeIdError if duplicate else ChangeIdIssuesError)(message, issues)


def parse_change_id_footer(msg: str) -> str | None:
    """Return the raw Change-Id footer value from the last non-empty line of *msg*.

    Extraction only — the value comes back exactly as written, valid or not. That is what
    lets :func:`classify_issues` report ``Change-Id: garbage`` as *malformed* rather than
    silently as *missing*. Callers that want a usable id want
    :func:`extract_valid_change_id`.
    """
    body = msg.rstrip("\n")
    newline = body.rfind("\n")
    line = (body[newline + 1 :] if newline >= 0 else body).strip()
    if not line:
        return None
    match = CHANGE_ID_FOOTER_RE.match(line)
    return match.group(1) if match else None


def extract_valid_change_id(msg: str) -> str | None:
    """Return *msg*'s footer Change-Id only when it is a well-formed Gerrit id.

    Extraction plus validation. Use this wherever the value is about to be sent to Gerrit
    or compared against one; use :func:`parse_change_id_footer` when a malformed value
    still needs reporting.
    """
    raw = parse_change_id_footer(msg)
    valid, _malformed = validate_change_id_value(raw)
    return raw if valid else None


def change_id_of_rev(cwd: Path | str | None, rev: str) -> str | None:
    """The valid Change-Id in *rev*'s commit message, or ``None`` (also when *rev* is no commit)."""
    try:
        return extract_valid_change_id(git_out("log", "-1", "--format=%B", rev, cwd=cwd))
    except GitError:
        return None


def split_change_id_footer(msg: str) -> tuple[str, str | None]:
    """*msg* without its valid Change-Id footer, and that Change-Id; ``(msg, None)`` without one.

    The footer is the last non-empty line, as :func:`extract_valid_change_id` reads it. Trailing
    whitespace goes, and :func:`append_change_id_trailer` puts the footer back where it was. A
    malformed footer stays in the text: nothing would put it back.
    """
    change_id = extract_valid_change_id(msg)
    if change_id is None:
        return msg, None
    return "\n".join(msg.rstrip().splitlines()[:-1]).rstrip(), change_id


def append_change_id_trailer(msg: str, change_id: str) -> str:
    """*msg* with ``Change-Id: <change_id>`` as its last trailer, without a trailing newline.

    It joins the last paragraph when that is a trailer block (``Bug: 12``, ``Signed-off-by: …``)
    and not the subject; otherwise it is a paragraph of its own. The inverse of
    :func:`split_change_id_footer`.
    """
    text = msg.rstrip()
    if not text:
        return f"Change-Id: {change_id}"
    paragraphs = text.split("\n\n")
    last = paragraphs[-1].splitlines()
    trailers = len(paragraphs) > 1 and all(TRAILER_LINE_RE.match(line) for line in last)
    gap = "\n" if trailers else "\n\n"
    return f"{text}{gap}Change-Id: {change_id}"


def strip_change_id_lines(msg: str) -> str:
    """Remove all ``Change-Id: ...`` lines from *msg* while preserving other content."""
    lines = msg.splitlines()
    kept = [line for line in lines if not CHANGE_ID_ANY_LINE_RE.match(line.strip())]
    if not kept:
        return ""
    out = "\n".join(kept)
    if msg.endswith("\n"):
        out += "\n"
    return out


def append_change_id_footer(msg: str, change_id: str) -> str:
    """Append ``Change-Id: ...`` as the last non-empty line of *msg*."""
    base = msg.rstrip("\n")
    if not base.strip():
        return f"Change-Id: {change_id}\n"
    return f"{base}\n\nChange-Id: {change_id}\n"


def generate_change_id_like_hook(committer_ident: str, refhash: str, message: str) -> str:
    """Return ``I<sha1>`` using the Gerrit ``commit-msg`` hook input payload format."""
    payload = f"{committer_ident}\n{refhash}\n{message}".encode()
    blob_header = f"blob {len(payload)}\0".encode()
    digest = hashlib.sha1(blob_header + payload).hexdigest()
    return f"I{digest}"


def generate_change_id_from_idents(committer_ident: str, first_parent: str | None, message: str) -> str:
    """A Gerrit-style Change-Id from the commit-msg hook's inputs, already read from the commit (no git)."""
    refhash = first_parent if first_parent else EMPTY_TREE_HASH
    return generate_change_id_like_hook(committer_ident, refhash, message)


def validate_change_id_value(raw: str | None) -> tuple[bool, bool]:
    """Return whether ``raw`` is a valid Gerrit Change-Id value and whether it is malformed vs missing."""
    if raw is None:
        return False, False
    s = raw.strip()
    if not s:
        return False, False
    if CHANGE_ID_VALUE_RE.match(s):
        return True, False
    return False, True


def classify_issues(
    items: Iterable[ChangeIdRow],
    *,
    strict: bool = True,
) -> list[ChangeIdIssue]:
    """Scan commit Change-Ids for missing, malformed, or duplicate values, in *items* order."""
    issues: list[ChangeIdIssue] = []
    seen: dict[str, str] = {}
    for item in items:
        full_sha, short_sha, cid = item.sha, item.short_sha, item.change_id
        ok, malformed = validate_change_id_value(cid)
        if malformed:
            sev = IssueSeverity.ERROR if strict else IssueSeverity.WARNING
            issues.append(
                ChangeIdIssue(
                    kind=ChangeIdIssueKind.MALFORMED,
                    sha=full_sha,
                    short_sha=short_sha,
                    detail=f"invalid Change-Id: {cid!r}",
                    severity=sev,
                )
            )
            continue
        if not ok:
            issues.append(
                ChangeIdIssue(
                    kind=ChangeIdIssueKind.MISSING,
                    sha=full_sha,
                    short_sha=short_sha,
                    detail="no Change-Id in commit message",
                    severity=IssueSeverity.ERROR,
                )
            )
            continue
        c = cid.strip() if cid else ""
        if c in seen:
            issues.append(
                ChangeIdIssue(
                    kind=ChangeIdIssueKind.DUPLICATE,
                    sha=full_sha,
                    short_sha=short_sha,
                    detail=f"duplicate Change-Id {c} (also on {seen[c]})",
                    severity=IssueSeverity.ERROR,
                )
            )
        else:
            seen[c] = short_sha
    assert all(i.kind for i in issues), "each issue must set kind"
    return issues


def first_change_id_boundary(
    items: Sequence[ChangeIdRow],
    *,
    strict: bool = True,
) -> tuple[int | None, str]:
    """Return ``(block_index, reason)`` for the first Change-Id ERROR, or ``(None, …)``.

    Index is into *items* (oldest-first). Duplicate Change-Ids block at the second
    commit that reuses an id already seen earlier in the list.
    """
    rows = list(items)
    if not rows:
        return None, "no Change-Id issues"
    sha_to_idx = {row.sha: i for i, row in enumerate(rows)}
    issues = classify_issues(rows, strict=strict)
    for issue in issues:
        if issue.severity != IssueSeverity.ERROR:
            continue
        idx = sha_to_idx.get(issue.sha)
        if idx is not None:
            return idx, issue.detail
    return None, "no Change-Id issues"
