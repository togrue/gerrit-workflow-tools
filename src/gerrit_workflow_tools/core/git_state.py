"""Query the repository's current state: branch, HEAD, rebase, upstream, push destination.

Sits one layer above :mod:`gerrit_workflow_tools.core.config`: everything here runs ``git``
to ask what the repo looks like right now, and some of it consults settings to interpret the
answer (e.g. whether the upstream's remote is ``ger.remote``). The dependency runs one way
— ``config`` never asks about repository state.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from gerrit_workflow_tools.core.config import Settings
from gerrit_workflow_tools.core.git_run import GitError, abs_cwd, git, git_out


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Worktree:
    """The repository at a directory as one ``git rev-parse`` answered: toplevel, HEAD branch, git dirs.

    A value, read when asked for (:meth:`from_cwd`), never remembered here. A run reads its
    own once (``run.worktree``); work that switches branches reads again after it does.
    """

    toplevel: Path | None
    checked_out_branch: str | None
    """Named branch at HEAD, or ``None`` when detached (``abbrev-ref`` is ``HEAD``)."""
    git_dir: Path | None
    common_dir: Path | None = None
    """The git dir shared by all worktrees (``--git-common-dir``); ``git_dir`` itself in the main one."""
    cwd: Path | str | None = None
    """Where it was read; git runs here when a reader needs more than the snapshot."""

    @classmethod
    def from_cwd(cls, cwd: Path | str | None) -> Worktree:
        """The repository at *cwd* as it is now."""
        cwd_abs = abs_cwd(cwd)
        p = git(
            "rev-parse",
            "--show-toplevel",
            "--abbrev-ref",
            "HEAD",
            "--git-dir",
            "--git-common-dir",
            cwd=cwd,
            check=False,
        )
        if p.returncode != 0 or not (p.stdout or "").strip():
            return cls(toplevel=None, checked_out_branch=None, git_dir=None, cwd=cwd)
        lines = [line.strip() for line in p.stdout.splitlines() if line.strip()]
        top_raw = lines[0] if lines else ""
        abbrev = lines[1] if len(lines) > 1 else ""
        git_dir_raw = lines[2] if len(lines) > 2 else ""
        common_raw = lines[3] if len(lines) > 3 else ""
        toplevel = Path(top_raw) if top_raw else None
        checked = abbrev if abbrev and abbrev != "HEAD" else None
        git_dir = Path(cwd_abs) / git_dir_raw if git_dir_raw else None
        common_dir = Path(cwd_abs) / common_raw if common_raw else git_dir
        return cls(toplevel=toplevel, checked_out_branch=checked, git_dir=git_dir, common_dir=common_dir, cwd=cwd)

    @property
    def branch(self) -> str | None:
        """The named branch checked out, or ``None`` when HEAD is detached (unborn HEAD too)."""
        if self.toplevel is not None:
            return self.checked_out_branch
        p = git("branch", "--show-current", cwd=self.cwd, check=False)
        if p.returncode != 0:
            return None
        return (p.stdout or "").strip() or None

    @property
    def repository_dir(self) -> Path | None:
        """The git dir, also when HEAD is unborn; ``None`` outside a repository."""
        if self.toplevel is not None:
            return self.git_dir
        p = git("rev-parse", "--git-dir", cwd=self.cwd, check=False)
        raw = (p.stdout or "").strip()
        return Path(abs_cwd(self.cwd)) / raw if p.returncode == 0 and raw else None

    @property
    def common_repository_dir(self) -> Path | None:
        """The git dir all worktrees share (where the attention cursor lives), also when HEAD is unborn."""
        if self.toplevel is not None:
            return self.common_dir
        p = git("rev-parse", "--git-common-dir", cwd=self.cwd, check=False)
        raw = (p.stdout or "").strip()
        return Path(abs_cwd(self.cwd)) / raw if p.returncode == 0 and raw else None

    def rebasing_branch(self) -> str | None:
        """Branch git is rebasing, from its rebase state on disk (read now, not from the snapshot).

        ``None`` for a rebase of a detached HEAD (git writes ``detached HEAD`` as its ``head-name``)
        and during a ``git am``, which keeps its branch checked out.
        """
        repo_dir = self.repository_dir
        if repo_dir is None:
            return None
        for state_dir in ("rebase-merge", "rebase-apply"):
            head_name = repo_dir / state_dir / "head-name"
            if not head_name.exists():
                continue
            try:
                branch = head_name.read_text(encoding="utf-8").strip()
            except OSError:
                continue
            return branch.removeprefix("refs/heads/") or None if branch.startswith("refs/heads/") else None
        return None

    def working_branch(self, *, settings: Settings) -> str | None:
        """Branch whose mode and ``branch.<name>.*`` config apply while HEAD may be detached.

        The checked-out branch when there is one. During a rebase, the branch git is
        rebasing, and ``None`` for a detached HEAD's rebase. Otherwise on a detached HEAD, a local
        branch that points at ``HEAD`` (preferring a Gerrit upstream, then any upstream).
        """
        checked = self.branch
        if checked:
            return checked
        rebasing = self.rebasing_branch()
        if rebasing:
            return rebasing
        if rebase_underway(self.repository_dir):
            # A detached HEAD's rebase: HEAD moves with it, so a branch that happens to point at
            # it now is not the one being worked on. There is none.
            return None
        candidates = _branches_pointing_at_head(self.cwd)
        if not candidates:
            return None
        return min(candidates, key=lambda b: _push_context_branch_rank(self.cwd, b, settings=settings))


def rebase_underway(repo_dir: Path | None) -> bool:
    """``rebase_in_progress`` (core/rebase_state.py) for a git dir already known
    (``run.worktree.repository_dir``).

    ``git am`` keeps its state in ``rebase-apply`` too, marked ``applying``; see :func:`am_underway`.
    """
    if repo_dir is None:
        return False
    return (repo_dir / "rebase-merge").exists() or ((repo_dir / "rebase-apply").exists() and not am_underway(repo_dir))


def am_underway(repo_dir: Path | None) -> bool:
    """True while a ``git am`` is underway: the checked-out branch moves with each patch it applies."""
    return repo_dir is not None and (repo_dir / "rebase-apply" / "applying").exists()


def repo_toplevel(cwd: Path | str | None) -> Path | None:
    """Return ``git rev-parse --show-toplevel``, or ``None`` outside a work tree."""
    return Worktree.from_cwd(cwd).toplevel


def current_branch(cwd: Path | str | None) -> str:
    """Return the current branch name (``git rev-parse --abbrev-ref HEAD``)."""
    wt = Worktree.from_cwd(cwd)
    if wt.toplevel is None:
        return git_out("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd)
    return wt.checked_out_branch or "HEAD"


def is_detached_head(cwd: Path | str | None) -> bool:
    """True when HEAD is checked out directly (not via a branch)."""
    wt = Worktree.from_cwd(cwd)
    if wt.toplevel is None:
        return git("symbolic-ref", "-q", "HEAD", cwd=cwd, check=False).returncode != 0
    return wt.checked_out_branch is None


def checked_out_branch_name(cwd: Path | str | None) -> str | None:
    """Named branch checked out, or ``None`` when HEAD is detached."""
    return Worktree.from_cwd(cwd).branch


def git_dir(cwd: Path | str | None) -> Path | None:
    """The repository's git dir, also when HEAD is unborn; ``None`` outside a repository."""
    return Worktree.from_cwd(cwd).repository_dir


LAST_PUSH_PREFIX = "lastPush/"
"""ger's own marker branches, ``lastPush/<branch>``: bookkeeping, never a branch you work on."""


def is_bookkeeping_branch(name: str) -> bool:
    return name.startswith(LAST_PUSH_PREFIX)


def _branches_pointing_at_head(cwd: Path | str | None) -> list[str]:
    p = git("branch", "--points-at", "HEAD", cwd=cwd, check=False)
    if p.returncode != 0:
        return []
    names: list[str] = []
    for line in (p.stdout or "").splitlines():
        name = line.strip().lstrip("* ").strip()
        if not name or name.startswith("(") or is_bookkeeping_branch(name):
            continue
        names.append(name)
    return names


def _push_context_branch_rank(cwd: Path | str | None, branch: str, *, settings: Settings) -> tuple[int, int, str]:
    """Lower is better when choosing a branch for detached-HEAD push config."""
    from gerrit_workflow_tools.core.upstream_interactive import branch_has_upstream

    mode = ger_push_mode(cwd, branch, settings=settings)
    mode_rank = 0 if mode == "gerrit" else (1 if mode == "vanilla" else 2)
    return (mode_rank, 0 if branch_has_upstream(cwd, branch) else 1, branch)


def resolve_working_branch(cwd: Path | str | None, *, settings: Settings) -> str | None:
    """The working branch of the repository at *cwd* as it is now (:meth:`Worktree.working_branch`)."""
    return Worktree.from_cwd(cwd).working_branch(settings=settings)


def refs_for_push_branch_name(target: str, *, settings: Settings) -> str:
    """Branch segment for Gerrit ``refs/for/<branch>``.

    When *target* is ``<remote>/<branch>`` and *remote* equals ``ger.remote``,
    returns *branch* only (e.g. ``origin/dev`` → ``dev``). Otherwise returns *target*
    unchanged (e.g. ``main``, ``release/1.0``).
    """
    return target.removeprefix(f"{settings.gerrit_remote}/")


def configured_upstream_abbrev(settings: Settings, branch: str) -> str | None:
    """Remote-tracking abbrev from ``branch.<branch>.remote`` + ``merge``, read from *settings* alone.

    Returns ``origin/main`` only when ``merge`` is ``refs/heads/…`` (what
    ``git branch --set-upstream-to`` writes). Any other ``merge`` shape returns
    ``None`` so callers fall back to ``git rev-parse …@{upstream}``.
    """
    remote = settings.branch_remote(branch)
    merge = settings.branch_merge(branch)
    if not remote or not merge or remote == "." or not merge.startswith("refs/heads/"):
        return None
    branch_name = merge.removeprefix("refs/heads/")
    return f"{remote}/{branch_name}" if branch_name else None


def upstream_abbrev_sym(cwd: Path | str | None, branch: str | None = None) -> str | None:
    """Revision expression for a branch's upstream, or ``HEAD``'s when on a named branch."""
    if branch:
        return f"{branch}@{{upstream}}"
    if is_detached_head(cwd):
        return None
    return "@{upstream}"


def resolve_upstream_abbrev_ref(
    cwd: Path | str | None,
    branch: str | None = None,
    *,
    settings: Settings | None = None,
) -> str | None:
    """Return ``git rev-parse --abbrev-ref`` of the upstream, or ``None``."""
    if branch and settings is not None:
        configured = configured_upstream_abbrev(settings, branch)
        if configured:
            return configured
    sym = upstream_abbrev_sym(cwd, branch)
    if sym is None:
        return None
    p = git("rev-parse", "--abbrev-ref", sym, cwd=cwd, check=False)
    if p.returncode != 0:
        return None
    return p.stdout.strip() or None


def resolve_upstream_parsed(
    cwd: Path | str | None,
    branch: str | None = None,
    *,
    settings: Settings | None = None,
) -> tuple[str, str] | None:
    """Parse upstream into ``(remote_name, branch_after_first_slash)``.

    Uses *branch*'s upstream when given; otherwise ``@{upstream}`` for a checked-out branch.
    Returns ``None`` if there is no upstream or the abbrev-ref has no ``/``.
    """
    upstream = resolve_upstream_abbrev_ref(cwd, branch, settings=settings)
    if not upstream or "/" not in upstream:
        return None
    remote_name, rest = upstream.split("/", 1)
    return (remote_name, rest)


def resolve_branch_for_branch_config(cwd: Path | str | None, branch: str | None = None, *, settings: Settings) -> str:
    """Branch whose ``branch.<name>.*`` settings apply, defaulting to the working branch."""
    if branch is not None:
        return branch
    return resolve_working_branch(cwd, settings=settings) or current_branch(cwd)


def effective_gerrit_destination_branch(
    cwd: Path | str | None, branch: str | None = None, *, settings: Settings
) -> str | None:
    """Gerrit destination for push/rebase from branch config or upstream.

    Prefers ``branch.<name>.gerTarget`` when set; otherwise returns upstream ref
    when its remote matches ``ger.remote`` (e.g. ``origin/main``), suitable
    for :func:`refs_for_push_branch_name`. Returns ``None`` when neither is available.
    """
    branch_name = resolve_branch_for_branch_config(cwd, branch, settings=settings)
    override = settings.branch_gerrit_target(branch_name)
    if override:
        return override
    parsed = resolve_upstream_parsed(cwd, branch_name, settings=settings)
    if parsed is None or parsed[0] != settings.gerrit_remote:
        return None
    return "/".join(parsed)


def ger_push_mode(
    cwd: Path | str | None, branch: str | None = None, *, settings: Settings
) -> Literal["gerrit", "vanilla"] | None:
    """Return push mode for current branch destination.

    ``gerrit`` uses ``refs/for/…``, ``vanilla`` uses plain ``git push``.
    Returns ``None`` when destination cannot be determined.
    """
    parsed = resolve_upstream_parsed(cwd, branch, settings=settings)
    if not parsed:
        return None
    return "gerrit" if parsed[0] == settings.gerrit_remote else "vanilla"


def head_is_linear_on_remote_gerrit_target(
    cwd: Path | str | None,
    branch: str | None = None,
    *,
    head: str = "HEAD",
    settings: Settings,
) -> tuple[bool, str]:
    """Return whether *head* contains the remote target tip (linear stack).

    After ``git fetch``, this is equivalent to ``merge-base(head, R) == R`` for *R* the target tip, and to
    ``git merge-base --is-ancestor R head`` (the fetched target tip must be an ancestor of *head*).

    Returns ``(ok, onto_ref)`` where *onto_ref* is the symbolic remote ref (e.g. ``origin/main``).
    """
    onto = resolve_rebase_onto_remote_ref(cwd, branch, settings=settings)
    p = git("merge-base", "--is-ancestor", onto, head, cwd=cwd, check=False)
    ok = p.returncode == 0
    logger.debug(
        "head_is_linear_on_remote_gerrit_target: onto=%r linear=%s (merge-base --is-ancestor rc=%s)",
        onto,
        ok,
        p.returncode,
    )
    return (ok, onto)


def _remote_tracking_ref(remote_name: str, target: str) -> str:
    """The ref ``ger rebase --onto-remote`` tries for the upstream *target*.

    Accepts a bare branch name (``dev`` → ``<remote>/dev``) or an existing remote-tracking
    form (``origin/dev``) without doubling the remote (``origin/origin/dev``).
    ``refs/remotes/origin/dev`` is normalized to ``origin/dev``.
    """
    ref = target.strip().removeprefix("refs/remotes/")
    return ref if "/" in ref else f"{remote_name}/{ref}"


def resolve_rebase_onto_remote_ref(cwd: Path | str | None, branch: str | None = None, *, settings: Settings) -> str:
    """
    Return a ref accepted by ``git rebase -i <ref>`` for rebasing onto the **latest fetched**
    remote-tracking tip of the configured Gerrit target branch (e.g. ``origin/main``).

    Uses the same effective Gerrit destination as :func:`effective_gerrit_destination_branch`
    (upstream when its remote is ``ger.remote``). There is no fallback to
    ``<ger.remote>/main`` when upstream is unavailable.
    """
    b = branch or current_branch(cwd)
    remote_name = settings.gerrit_remote
    eff = effective_gerrit_destination_branch(cwd, b, settings=settings)
    if not eff:
        raise GitError(
            f"No Gerrit destination branch for `ger rebase --onto-remote` on branch {b!r}. "
            f"Set upstream to a branch on `{remote_name}` (ger.remote), "
            f"e.g. `git branch --set-upstream-to={remote_name}/<branch>` after `git fetch`. "
            f"Fetch so `refs/remotes/{remote_name}/<branch>` exists."
        )

    ref = _remote_tracking_ref(remote_name, eff)
    logger.debug("resolve_rebase_onto_remote_ref: branch=%r remote=%r effective=%r ref=%s", b, remote_name, eff, ref)
    if git("rev-parse", "--verify", ref, cwd=cwd, check=False).returncode == 0:
        return ref

    hint = (
        f"Fetch from your Gerrit remote (`ger.remote`, often `{remote_name}`), e.g. "
        f"`git fetch {remote_name}` so `refs/remotes/{remote_name}/<branch>` exists."
    )
    raise GitError(f"No remote-tracking ref found for `ger rebase --onto-remote` (tried {ref}). {hint}")
