"""One **Settings** snapshot for a long-lived service, read again only when its configuration can have changed.

``ger serve`` opens a run per request, and a run's snapshot costs a ``git config --list``: a
process spawn, the dearest thing on Windows. Yet git's configuration is nothing but files —
the system and global ones, the repository's ``config`` and ``config.worktree``, and what they
include — so whether a snapshot still holds is a question a ``stat`` of each answers exactly
(ADR-0015). A file that did not exist when the snapshot was read is watched too: creating it
changes the answer.

A snapshot is served again only when every one of those files stats as it did *before* the read
(a write during the read shows next time), none was written within :data:`RACY_SECONDS` of it
(a write within the file system's timestamp resolution could keep the same stamp), and git
said where every value came from. Anything else, and the next call reads again.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path

from gerrit_workflow_tools.core.config._listing import ConfigListing, read_config_listing
from gerrit_workflow_tools.core.config.keys import FALSY
from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.git.run import git


logger = logging.getLogger(__name__)

RACY_SECONDS = 2.0
"""A file written this recently may change again within the same timestamp; FAT's resolution."""

_Stamp = tuple[int, int, int, int] | None
"""``(mtime_ns, ctime_ns, size, inode)`` of a file, ``None`` when it does not exist."""


def _stamp(path: Path) -> _Stamp:
    try:
        st = os.stat(path)
    except OSError:
        return None
    # ctime is the inode's change time on POSIX (any write, even one that resets mtime); on
    # Windows it is the creation time, which a rename-over (how git writes config) changes too.
    return st.st_mtime_ns, st.st_ctime_ns if os.name != "nt" else 0, st.st_size, st.st_ino


@dataclass(frozen=True)
class _Places:
    """Where git looks for configuration in this repository; fixed for the life of the process."""

    toplevel: Path
    git_dir: Path
    fixed: frozenset[Path]
    """System, global, the repository's ``config`` and ``config.worktree``, existing or not."""


def _places(cwd: Path) -> _Places | None:
    """Where the configuration of *cwd* can live, ``None`` when git does not say (an old git)."""
    where = git(
        "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir", "--git-common-dir", cwd=cwd, check=False
    )
    known = git("var", "-l", cwd=cwd, check=False)
    lines = where.stdout.splitlines()
    # Without a system file git var names none, and none is needed.
    no_system = os.environ.get("GIT_CONFIG_NOSYSTEM", "").strip().lower() not in {"", *FALSY}
    names = dict.fromkeys(("GIT_CONFIG_GLOBAL",) if no_system else ("GIT_CONFIG_SYSTEM", "GIT_CONFIG_GLOBAL"), 0)
    named: list[str] = []
    for line in known.stdout.splitlines():
        name, _, value = line.partition("=")
        if name in names and value:
            names[name] += 1
            named.append(value)
    if where.returncode != 0 or len(lines) != 3 or not all(names.values()):
        return None
    top, git_dir, common = (Path(line) for line in lines)
    # A relative GIT_CONFIG_GLOBAL is read from the top level, where git works from.
    fixed = {top / os.path.expanduser(value) for value in named}
    fixed |= {common / "config", git_dir / "config.worktree"}
    return _Places(top, git_dir, frozenset(fixed))


def _files(listing: ConfigListing, places: _Places) -> frozenset[Path] | None:
    """Every file *listing* depends on, ``None`` when that cannot be told."""
    if not listing.complete:
        return None

    def at(name: str, base: Path) -> Path:
        # Joined, never normalised: ``dir/../x`` is where git opens it only when the file system
        # walks ``..`` after following a symlinked ``dir``, as stat does and normpath does not.
        return base / os.path.expanduser(name)

    found = {at(name, places.toplevel) for name in listing.files}
    for source, target in listing.includes:
        if target.startswith("%(") or (source is None and not os.path.isabs(os.path.expanduser(target))):
            return None  # relative to git's install prefix, or to nothing
        found.add(at(target, at(source, places.toplevel).parent if source is not None else places.toplevel))
    if listing.on_branch:
        found.add(places.git_dir / "HEAD")
    return frozenset(found | places.fixed)


@dataclass(frozen=True)
class _Held:
    settings: Settings
    stamps: dict[Path, _Stamp]


class SettingsReuse:
    """The **Settings** snapshot of *cwd*, kept while no file it came from changes.

    Not safe for concurrent calls; ``ger serve`` calls it under its request lock.
    """

    def __init__(self, cwd: Path | str) -> None:
        self.cwd = Path(cwd)
        self._places: _Places | None | bool = False  # False: not asked yet
        self._watch: frozenset[Path] = frozenset()
        self._held: _Held | None = None

    def current(self, *, reread: bool = False) -> Settings:
        """The snapshot as of now: the held one while it still holds, else a new read. *reread* always reads."""
        held = self._held
        if not reread and held is not None and all(_stamp(path) == was for path, was in held.stamps.items()):
            return held.settings
        if self._places is False:
            self._places = _places(self.cwd)
        places = self._places
        watch = self._watch | (places.fixed if isinstance(places, _Places) else frozenset())
        before = {path: _stamp(path) for path in watch}
        read_at = time.time_ns()
        listing = read_config_listing(self.cwd)
        settings = Settings(values=listing.values, scopes=listing.scopes)
        files = _files(listing, places) if isinstance(places, _Places) else None
        self._watch, self._held = files or frozenset(), None
        if files is not None and files <= before.keys():
            racy = read_at - int(RACY_SECONDS * 1e9)
            if all(stamp is None or stamp[0] < racy for stamp in before.values()):
                self._held = _Held(settings, {path: before[path] for path in files})
        logger.debug("settings read; %s", "held while unchanged" if self._held else "read again next time")
        return settings
