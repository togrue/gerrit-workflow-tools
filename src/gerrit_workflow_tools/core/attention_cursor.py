"""Attention cursor: walk position for iterative edit-attention rework.

Owns branch-local Change-Id cursor storage (``.git/ger/attention-cursor.json``), TTL reset,
lazy cross-branch adopt, ``.git/ger/attention-history.jsonl``, and pure target selection for
resume / next / first. Both files sit in the git dir all worktrees share and only ger writes
them, so reading and writing them costs no ``git`` call.
Attention *reasons* stay in :mod:`gerrit_workflow_tools.core.attention`.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from gerrit_workflow_tools.core.attention import (
    commit_needs_edit_attention,
    find_commit_by_change_id,
    first_commit_needing_edit_attention,
    next_commit_needing_edit_attention_after,
)
from gerrit_workflow_tools.core.config import Settings
from gerrit_workflow_tools.core.gerrit.change_view import parse_gerrit_time
from gerrit_workflow_tools.core.gerrit_change_status import LogCommit
from gerrit_workflow_tools.core.git_state import Worktree


EditAttentionMode = Literal["resume", "next", "first"]
CursorAction = Literal["resume", "next", "first", "set", "adopt", "clear-ttl", "clear-missing"]

_HISTORY_NAME = "attention-history.jsonl"
_CURSOR_NAME = "attention-cursor.json"
# Windows refuses to replace a file another process has open; a ger run reading the cursor holds it
# for well under a millisecond.
_REPLACE_TRIES = 20
_REPLACE_WAIT = 0.025
_HISTORY_CAP = 200
_DEFAULT_TTL = timedelta(days=14)
_TTL_RE = re.compile(
    r"^\s*(?:(?P<weeks>\d+)\s*w)?(?:(?P<days>\d+)\s*d)?(?:(?P<hours>\d+)\s*h)?(?:(?P<minutes>\d+)\s*m)?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AttentionCursor:
    """Branch-local walk position: a Change-Id and when it was last touched."""

    change_id: str
    touched_at: datetime


@dataclass(frozen=True)
class CursorState:
    """Everything in ``attention-cursor.json``: each branch's cursor and the repo's last walk stop."""

    branches: Mapping[str, AttentionCursor] = field(default_factory=dict)
    last: AttentionCursor | None = None
    """The last cursor written on any branch, for lazy adopt."""


@dataclass(frozen=True)
class CursorHistoryEvent:
    """One append-only history line under ``.git/ger/``."""

    ts: str
    branch: str
    change_id: str
    action: str
    sha: str | None = None


@dataclass(frozen=True)
class PrepareCursorResult:
    """Outcome of :func:`prepare_usable_cursor` (Change-Id may be absent)."""

    change_id: str | None
    notes: tuple[str, ...] = ()


def parse_attention_cursor_ttl(raw: str | None) -> timedelta:
    """Parse ``ger.attentionCursorTtl`` (e.g. ``14d``, ``2w``, ``48h``). Default 14 days."""
    if raw is None or not raw.strip():
        return _DEFAULT_TTL
    text = raw.strip()
    if text.isdigit():
        return timedelta(days=int(text))
    m = _TTL_RE.fullmatch(text)
    if not m:
        return _DEFAULT_TTL
    weeks = int(m.group("weeks") or 0)
    days = int(m.group("days") or 0)
    hours = int(m.group("hours") or 0)
    minutes = int(m.group("minutes") or 0)
    delta = timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes)
    return delta if delta.total_seconds() > 0 else _DEFAULT_TTL


def format_iso_utc(when: datetime) -> str:
    """Format *when* as a UTC ISO-8601 string with a ``Z`` suffix."""
    return when.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _now_utc(now: datetime | None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc)


def _ger_dir(cwd: Path | str | None, common_dir: Path | None) -> Path | None:
    common = common_dir if common_dir is not None else Worktree.from_cwd(cwd).common_repository_dir
    return None if common is None else common / "ger"


def history_path(cwd: Path | str | None, *, common_dir: Path | None = None) -> Path | None:
    """Path to ``.git/ger/attention-history.jsonl``, or ``None`` outside a git repo.

    *common_dir* is the shared git dir when the caller already knows it (``run.worktree.common_repository_dir``).
    """
    ger_dir = _ger_dir(cwd, common_dir)
    return None if ger_dir is None else ger_dir / _HISTORY_NAME


def cursor_path(cwd: Path | str | None, *, common_dir: Path | None = None) -> Path | None:
    """Path to ``.git/ger/attention-cursor.json``, or ``None`` outside a git repo."""
    ger_dir = _ger_dir(cwd, common_dir)
    return None if ger_dir is None else ger_dir / _CURSOR_NAME


def _cursor_from_json(raw: object) -> AttentionCursor | None:
    if not isinstance(raw, dict):
        return None
    change_id = raw.get("change_id")
    touched = parse_gerrit_time(raw.get("at")) if isinstance(raw.get("at"), str) else None
    if not isinstance(change_id, str) or not change_id or touched is None:
        return None
    return AttentionCursor(change_id=change_id, touched_at=touched)


def _cursor_to_json(cursor: AttentionCursor) -> dict[str, str]:
    return {"change_id": cursor.change_id, "at": format_iso_utc(cursor.touched_at)}


def read_cursor_state(cwd: Path | str | None, *, common_dir: Path | None = None) -> CursorState:
    """The stored cursors; empty when the file is missing or unreadable (the walk starts over)."""
    path = cursor_path(cwd, common_dir=common_dir)
    if path is None:
        return CursorState()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return CursorState()
    if not isinstance(raw, dict):
        return CursorState()
    branches_raw = raw.get("branches")
    branches: dict[str, AttentionCursor] = {}
    if isinstance(branches_raw, dict):
        for name, value in branches_raw.items():
            cursor = _cursor_from_json(value)
            if isinstance(name, str) and cursor is not None:
                branches[name] = cursor
    return CursorState(branches=branches, last=_cursor_from_json(raw.get("last")))


def _write_cursor_state(cwd: Path | str | None, state: CursorState, *, common_dir: Path | None) -> None:
    """Replace the cursor file whole, so a reader never sees half of it.

    Not locked: two runs writing at the same moment keep the later one's file, and the other
    branch's walk starts over. Only ger writes here, and rarely two at once.
    """
    path = cursor_path(cwd, common_dir=common_dir)
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, object] = {"branches": {name: _cursor_to_json(c) for name, c in sorted(state.branches.items())}}
    if state.last is not None:
        data["last"] = _cursor_to_json(state.last)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        _replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _replace(src: Path, dst: Path) -> None:
    for attempt in range(_REPLACE_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == _REPLACE_TRIES - 1:
                raise
            time.sleep(_REPLACE_WAIT)


def append_cursor_history(
    cwd: Path | str | None,
    *,
    branch: str,
    change_id: str,
    action: CursorAction,
    sha: str | None = None,
    now: datetime | None = None,
    common_dir: Path | None = None,
) -> None:
    """Append one history event; keep at most :data:`_HISTORY_CAP` lines."""
    path = history_path(cwd, common_dir=common_dir)
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "ts": format_iso_utc(_now_utc(now)),
        "branch": branch,
        "change_id": change_id,
        "action": action,
    }
    if sha:
        event["sha"] = sha
    existing: list[str] = []
    if path.exists():
        try:
            existing = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            existing = []
    existing.append(json.dumps(event, separators=(",", ":")))
    if len(existing) > _HISTORY_CAP:
        existing = existing[-_HISTORY_CAP:]
    path.write_text("\n".join(existing) + "\n", encoding="utf-8")


def read_cursor_history(
    cwd: Path | str | None, *, limit: int = 50, common_dir: Path | None = None
) -> list[CursorHistoryEvent]:
    """Return the newest *limit* history events (oldest first within the window)."""
    path = history_path(cwd, common_dir=common_dir)
    if path is None or not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events: list[CursorHistoryEvent] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            continue
        change_id = raw.get("change_id")
        action = raw.get("action")
        branch = raw.get("branch")
        ts = raw.get("ts")
        if not isinstance(change_id, str) or not isinstance(action, str):
            continue
        if not isinstance(branch, str) or not isinstance(ts, str):
            continue
        sha = raw.get("sha")
        events.append(
            CursorHistoryEvent(
                ts=ts,
                branch=branch,
                change_id=change_id,
                action=action,
                sha=sha if isinstance(sha, str) else None,
            )
        )
    if limit > 0:
        events = events[-limit:]
    return events


def load_branch_cursor(
    cwd: Path | str | None, branch: str, *, common_dir: Path | None = None
) -> AttentionCursor | None:
    """The stored cursor for *branch*, if any."""
    return read_cursor_state(cwd, common_dir=common_dir).branches.get(branch)


def write_branch_cursor(
    cwd: Path | str | None,
    branch: str,
    change_id: str,
    *,
    action: CursorAction,
    sha: str | None = None,
    now: datetime | None = None,
    common_dir: Path | None = None,
) -> None:
    """Persist branch cursor, repo last Change-Id, and a history line.

    *common_dir* is the shared git dir when the caller already knows it (``run.worktree.common_repository_dir``).
    """
    when = _now_utc(now)
    cursor = AttentionCursor(change_id=change_id, touched_at=when)
    state = read_cursor_state(cwd, common_dir=common_dir)
    _write_cursor_state(
        cwd, CursorState(branches={**state.branches, branch: cursor}, last=cursor), common_dir=common_dir
    )
    append_cursor_history(
        cwd, branch=branch, change_id=change_id, action=action, sha=sha, now=when, common_dir=common_dir
    )


def clear_branch_cursor(
    cwd: Path | str | None,
    branch: str,
    *,
    change_id: str,
    action: Literal["clear-ttl", "clear-missing"],
    now: datetime | None = None,
    common_dir: Path | None = None,
    drop_last: bool = False,
) -> None:
    """Unset the branch cursor (and the repo last one with *drop_last*) and record why."""
    state = read_cursor_state(cwd, common_dir=common_dir)
    branches = {name: c for name, c in state.branches.items() if name != branch}
    _write_cursor_state(
        cwd, CursorState(branches=branches, last=None if drop_last else state.last), common_dir=common_dir
    )
    append_cursor_history(cwd, branch=branch, change_id=change_id, action=action, now=now, common_dir=common_dir)


def resolve_edit_attention_target(
    commits: Sequence[LogCommit],
    *,
    mode: EditAttentionMode,
    cursor_change_id: str | None = None,
    after_change_id: str | None = None,
) -> LogCommit | None:
    """Pick the edit-attention commit for *mode* without reading or writing storage."""
    ordered = list(commits)
    if mode == "first":
        return first_commit_needing_edit_attention(ordered)
    if mode == "next":
        after = after_change_id or cursor_change_id
        if not after:
            return first_commit_needing_edit_attention(ordered)
        return next_commit_needing_edit_attention_after(ordered, after)
    # resume
    if not cursor_change_id:
        return first_commit_needing_edit_attention(ordered)
    current = find_commit_by_change_id(ordered, cursor_change_id)
    if current is None:
        return first_commit_needing_edit_attention(ordered)
    if commit_needs_edit_attention(current):
        return current
    return next_commit_needing_edit_attention_after(ordered, cursor_change_id)


def prepare_usable_cursor(
    cwd: Path | str | None,
    *,
    branch: str,
    commits: Sequence[LogCommit],
    settings: Settings,
    now: datetime | None = None,
    common_dir: Path | None = None,
) -> PrepareCursorResult:
    """Load cursor for *branch*, applying TTL clear, missing clear, and lazy adopt.

    Mutates storage when clearing or adopting. *common_dir* is the shared git dir when the
    caller already knows it (``run.worktree.common_repository_dir``); *settings* gives the TTL.
    """
    when = _now_utc(now)
    notes: list[str] = []
    state = read_cursor_state(cwd, common_dir=common_dir)
    cursor = state.branches.get(branch)
    ttl = parse_attention_cursor_ttl(settings.attention_cursor_ttl)

    if cursor is not None and when - cursor.touched_at > ttl:
        # Drop repo last too so lazy adopt does not revive an expired walk.
        clear_branch_cursor(
            cwd, branch, change_id=cursor.change_id, action="clear-ttl", now=when, common_dir=common_dir, drop_last=True
        )
        notes.append(f"attention cursor expired (TTL {settings.attention_cursor_ttl or '14d'}); cleared")
        return PrepareCursorResult(change_id=None, notes=tuple(notes))

    if cursor is not None:
        if find_commit_by_change_id(commits, cursor.change_id) is None:
            clear_branch_cursor(
                cwd, branch, change_id=cursor.change_id, action="clear-missing", now=when, common_dir=common_dir
            )
            notes.append(f"attention cursor Change-Id {cursor.change_id} not in stack; cleared")
        else:
            return PrepareCursorResult(change_id=cursor.change_id, notes=tuple(notes))

    last_id = state.last.change_id if state.last is not None else None
    if last_id and find_commit_by_change_id(commits, last_id) is not None:
        write_branch_cursor(cwd, branch, last_id, action="adopt", now=when, common_dir=common_dir)
        notes.append(f"adopted attention cursor Change-Id {last_id} from last walk")
        return PrepareCursorResult(change_id=last_id, notes=tuple(notes))

    return PrepareCursorResult(change_id=None, notes=tuple(notes))
