"""Attention cursor: walk position for iterative edit-attention rework.

Owns branch-local Change-Id cursor storage (``.git/ger/attention-cursor.json``), TTL reset,
lazy cross-branch adopt, ``.git/ger/attention-history.jsonl``, and pure target selection for
resume / next / first. Both files sit in the git dir all worktrees share and only ger writes
them, so reading and writing them costs no ``git`` call.
Attention *reasons* stay in :mod:`gerrit_workflow_tools.core.attention.reasons`.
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

from gerrit_workflow_tools.core.attention.reasons import (
    commit_needs_edit_attention,
    find_commit_by_change_id,
    first_commit_needing_edit_attention,
    next_commit_needing_edit_attention_after,
)
from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.gerrit.change_view import parse_gerrit_time
from gerrit_workflow_tools.core.git.state import Worktree
from gerrit_workflow_tools.core.stack.change_status import LogCommit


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


def _cursor_from_json(raw: object) -> AttentionCursor | None:
    if not isinstance(raw, dict):
        return None
    change_id, at = raw.get("change_id"), raw.get("at")
    touched = parse_gerrit_time(at) if isinstance(at, str) else None
    if not isinstance(change_id, str) or not change_id or touched is None:
        return None
    return AttentionCursor(change_id=change_id, touched_at=touched)


def _cursor_to_json(cursor: AttentionCursor) -> dict[str, str]:
    return {"change_id": cursor.change_id, "at": format_iso_utc(cursor.touched_at)}


def _event_from_json(raw: object) -> CursorHistoryEvent | None:
    if not isinstance(raw, dict):
        return None
    ts, branch, change_id, action, sha = (raw.get(k) for k in ("ts", "branch", "change_id", "action", "sha"))
    if not (isinstance(ts, str) and isinstance(branch, str) and isinstance(change_id, str) and isinstance(action, str)):
        return None
    return CursorHistoryEvent(ts, branch, change_id, action, sha=sha if isinstance(sha, str) else None)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _write_whole(path: Path, text: str) -> None:
    """Replace *path* with *text* in one step, so a reader never sees half of it.

    Not locked: two runs writing at the same moment keep the later one's file. Only ger writes
    here, and rarely two at once.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        for attempt in range(_REPLACE_TRIES):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == _REPLACE_TRIES - 1:
                    raise
                time.sleep(_REPLACE_WAIT)
    finally:
        tmp.unlink(missing_ok=True)


@dataclass(frozen=True)
class AttentionCursors:
    """The attention cursors of one repository and their history, under ``.git/ger/``.

    They sit in the git dir all worktrees share, so a branch keeps its cursor in whichever
    worktree it is checked out. Outside a repository (*ger_dir* ``None``) they read empty and
    writes go nowhere.
    """

    ger_dir: Path | None

    @classmethod
    def of(cls, worktree: Worktree) -> AttentionCursors:
        """The cursors of *worktree*'s repository (``run.worktree``, read once per run)."""
        common = worktree.common_repository_dir
        return cls(None if common is None else common / "ger")

    @property
    def path(self) -> Path | None:
        return None if self.ger_dir is None else self.ger_dir / _CURSOR_NAME

    @property
    def history_path(self) -> Path | None:
        return None if self.ger_dir is None else self.ger_dir / _HISTORY_NAME

    def state(self) -> CursorState:
        """Every stored cursor; empty when the file is missing or unreadable (the walk starts over)."""
        text = None if self.path is None else _read_text(self.path)
        try:
            raw = json.loads(text) if text else None
        except ValueError:
            raw = None
        if not isinstance(raw, dict):
            return CursorState()
        found = raw.get("branches")
        branches = {
            name: cursor
            for name, value in (found.items() if isinstance(found, dict) else ())
            if isinstance(name, str) and (cursor := _cursor_from_json(value)) is not None
        }
        return CursorState(branches=branches, last=_cursor_from_json(raw.get("last")))

    def get(self, branch: str) -> AttentionCursor | None:
        """The stored cursor for *branch*, if any."""
        return self.state().branches.get(branch)

    def move(
        self,
        branch: str,
        change_id: str,
        *,
        action: CursorAction,
        sha: str | None = None,
        now: datetime | None = None,
    ) -> None:
        """Set *branch*'s cursor (and the repo's last one) to *change_id*, and record it."""
        cursor = AttentionCursor(change_id=change_id, touched_at=_now_utc(now))
        state = self.state()
        self._save(CursorState(branches={**state.branches, branch: cursor}, last=cursor))
        self._record(branch, change_id, action, sha=sha, when=cursor.touched_at)

    def clear(
        self,
        branch: str,
        *,
        change_id: str,
        action: Literal["clear-ttl", "clear-missing"],
        now: datetime | None = None,
        drop_last: bool = False,
    ) -> None:
        """Unset *branch*'s cursor (and the repo's last one with *drop_last*), and record why."""
        state = self.state()
        branches = {name: c for name, c in state.branches.items() if name != branch}
        self._save(CursorState(branches=branches, last=None if drop_last else state.last))
        self._record(branch, change_id, action, when=_now_utc(now))

    def history(self, limit: int = 50) -> list[CursorHistoryEvent]:
        """The newest *limit* history events, oldest first."""
        text = None if self.history_path is None else _read_text(self.history_path)
        events: list[CursorHistoryEvent] = []
        for line in (text or "").splitlines():
            try:
                event = _event_from_json(json.loads(line)) if line.strip() else None
            except ValueError:
                event = None
            if event is not None:
                events.append(event)
        return events[-limit:] if limit > 0 else events

    def _save(self, state: CursorState) -> None:
        if self.path is None:
            return
        data: dict[str, object] = {"branches": {name: _cursor_to_json(c) for name, c in sorted(state.branches.items())}}
        if state.last is not None:
            data["last"] = _cursor_to_json(state.last)
        _write_whole(self.path, json.dumps(data, indent=2) + "\n")

    def _record(
        self, branch: str, change_id: str, action: CursorAction, *, when: datetime, sha: str | None = None
    ) -> None:
        """Append one history event, keeping at most :data:`_HISTORY_CAP` lines."""
        if self.history_path is None:
            return
        event = {"ts": format_iso_utc(when), "branch": branch, "change_id": change_id, "action": action}
        if sha:
            event["sha"] = sha
        lines = (_read_text(self.history_path) or "").splitlines()
        lines.append(json.dumps(event, separators=(",", ":")))
        _write_whole(self.history_path, "\n".join(lines[-_HISTORY_CAP:]) + "\n")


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
    cursors: AttentionCursors,
    *,
    branch: str,
    commits: Sequence[LogCommit],
    settings: Settings,
    now: datetime | None = None,
) -> PrepareCursorResult:
    """Load cursor for *branch*, applying TTL clear, missing clear, and lazy adopt.

    Mutates *cursors* when clearing or adopting; *settings* gives the TTL.
    """
    when = _now_utc(now)
    state = cursors.state()
    cursor = state.branches.get(branch)
    ttl = parse_attention_cursor_ttl(settings.attention_cursor_ttl)

    if cursor is not None and when - cursor.touched_at > ttl:
        # Drop repo last too so lazy adopt does not revive an expired walk.
        cursors.clear(branch, change_id=cursor.change_id, action="clear-ttl", now=when, drop_last=True)
        note = f"attention cursor expired (TTL {settings.attention_cursor_ttl or '14d'}); cleared"
        return PrepareCursorResult(change_id=None, notes=(note,))

    notes: tuple[str, ...] = ()
    if cursor is not None:
        if find_commit_by_change_id(commits, cursor.change_id) is not None:
            return PrepareCursorResult(change_id=cursor.change_id)
        cursors.clear(branch, change_id=cursor.change_id, action="clear-missing", now=when)
        notes = (f"attention cursor Change-Id {cursor.change_id} not in stack; cleared",)

    last_id = state.last.change_id if state.last is not None else None
    if last_id and find_commit_by_change_id(commits, last_id) is not None:
        cursors.move(branch, last_id, action="adopt", now=when)
        return PrepareCursorResult(
            change_id=last_id, notes=(*notes, f"adopted attention cursor Change-Id {last_id} from last walk")
        )

    return PrepareCursorResult(change_id=None, notes=notes)
