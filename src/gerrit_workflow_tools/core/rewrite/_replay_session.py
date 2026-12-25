"""A replay of picks in one ``git merge-tree --stdin``: each pick written once the one before answered.

``git rebase`` merges each pick onto the tree the pick before it left, so the picks of a replay
cannot be asked for all at once. From git 2.49 ``merge-tree --stdin`` writes each answer before
it reads the next line: the whole replay is then one git process, the next line written from the
last answer. What the picks mean (a conflict, a pick become empty) is
:mod:`gerrit_workflow_tools.core.rewrite.preview`'s.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from gerrit_workflow_tools.core.git.run import GitPipe, git
from gerrit_workflow_tools.core.git.version import git_version


ANSWERS_LINE_BY_LINE = (2, 49, 0)
"""The first git whose ``merge-tree --stdin`` answers a line before it reads the next (it flushes)."""


def answers_line_by_line(cwd: Path | str | None) -> bool:
    """Whether this git replays in one process (:data:`ANSWERS_LINE_BY_LINE`); no call once its version is kept."""
    return (git_version(cwd) or (0, 0, 0)) >= ANSWERS_LINE_BY_LINE


@dataclass(frozen=True)
class ReplayStop:
    """Where a replay stops: the pick's index, and the files it conflicts in (none: it became empty)."""

    index: int
    files: tuple[str, ...] = ()
    empty: bool = False


@dataclass(frozen=True)
class Replay:
    """What a replay left: the tree after each pick that applied, and where it stopped (``None``: nowhere)."""

    trees: tuple[str, ...]
    stop: ReplayStop | None = None


def replay_in_one(
    cwd: Path | str,
    onto: str,
    onto_tree: str,
    picks: Sequence[tuple[str, str]],
    started_empty: Callable[[int], bool],
) -> Replay | None:
    """Replay *picks* (``(merge base, theirs)`` each, oldest first) onto *onto* (whose tree is *onto_tree*).

    It stops at the first pick that conflicts or becomes empty without having *started_empty*
    (asked with its index; ``git rebase`` keeps such a pick). ``None`` where git did not answer.
    """
    trees: list[str] = []
    answer: list[Replay] = []

    def talk(pipe: GitPipe) -> None:
        tip, tip_tree = onto, onto_tree
        for index, (base, theirs) in enumerate(picks):
            pipe.send(f"{base} -- {tip} {theirs}")
            # Per merge: status NUL tree NUL (conflicted file NUL)* NUL; status is 1 when clean.
            clean, tree = pipe.field(), pipe.field()
            files: list[str] = []
            while (name := pipe.field()) is not None and name:
                files.append(name)
            if clean not in ("0", "1") or not tree or name is None:
                return  # git exited without an answer: untold
            if clean == "0":
                answer.append(Replay(tuple(trees), ReplayStop(index, tuple(dict.fromkeys(files)))))
                return
            if tree == tip_tree and not started_empty(index):
                answer.append(Replay(tuple(trees), ReplayStop(index, empty=True)))
                return
            tip = tip_tree = tree
            trees.append(tree)
        answer.append(Replay(tuple(trees)))

    git("merge-tree", "--stdin", "--name-only", "--no-messages", cwd=cwd, check=False, talk=talk)
    return answer[0] if answer else None
