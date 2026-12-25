"""Asking for a missing upstream at a terminal: the CLI side of ``core/git/upstream.py``."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from gerrit_workflow_tools.cli.terminal import prompt_toolkit_can_run
from gerrit_workflow_tools.core.config.settings import ConfigError, Settings
from gerrit_workflow_tools.core.git.run import GitError, git
from gerrit_workflow_tools.core.git.state import configured_upstream_abbrev, is_detached_head
from gerrit_workflow_tools.core.git.upstream import (
    MissingUpstreamError,
    NeedsUpstreamError,
    branch_has_upstream,
    gone_upstream,
    local_branch_exists,
    missing_upstream_error,
    set_branch_upstream,
    upstream_choice,
)


def prompt_upstream_abbrev_interactive(cwd: Path | str | None, branch: str, *, settings: Settings) -> str | None:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import WordCompleter

    choice_ = upstream_choice(cwd, branch, settings=settings)
    candidates = choice_.candidates
    default = choice_.suggested or (candidates[0] if candidates else "")
    completer = WordCompleter(candidates, ignore_case=False, sentence=True)
    session: PromptSession[str] = PromptSession()
    gone = choice_.gone
    print(
        f"The upstream {gone} of branch {branch!r} is gone."
        if gone
        else f"No upstream configured for branch {branch!r}.",
        file=sys.stderr,
    )
    if default:
        why = f" ({choice_.why})" if choice_.why and default == choice_.suggested else ""
        print(f"Enter accepts {default}{why}, Ctrl-C aborts; TAB completes other remote branches.", file=sys.stderr)
    else:
        print("Type a remote branch (TAB completes), Ctrl-C aborts.", file=sys.stderr)
    try:
        choice = session.prompt(
            f"Set upstream for {branch!r}: ",
            default=default,
            completer=completer,
            complete_while_typing=True,
        )
    except (EOFError, KeyboardInterrupt):
        print("Aborted.", file=sys.stderr)
        return None
    chosen = choice.strip()
    if not chosen:
        print("Aborted.", file=sys.stderr)
        return None
    p = git("rev-parse", "--verify", "--quiet", f"refs/remotes/{chosen}", cwd=cwd, check=False)
    if p.returncode != 0:
        print(f"error: {chosen!r} is not a remote-tracking branch. Run `git fetch` and try again.", file=sys.stderr)
        return None
    return chosen


def ensure_branch_upstream_interactive(cwd: Path | str | None, branch: str, *, settings: Settings) -> bool:
    if is_detached_head(cwd):
        return False
    if branch_has_upstream(cwd, branch):
        return True
    if not prompt_toolkit_can_run():
        return False
    return ask_branch_upstream(cwd, branch, settings=settings)


def ask_branch_upstream(cwd: Path | str | None, branch: str, *, settings: Settings) -> bool:
    """Ask for *branch*'s upstream and set it; ``False`` when the user aborts or names no remote branch."""
    choice = prompt_upstream_abbrev_interactive(cwd, branch, settings=settings)
    if not choice:
        return False
    set_branch_upstream(cwd, branch, choice)
    print(f"Upstream for {branch!r} set to {choice}.", file=sys.stderr)
    return True


def require_branch_upstream(
    cwd: Path | str | None, branch: str, *, settings: Settings, interactive: bool = True, checked_out: bool = False
) -> bool:
    """Return True when *branch* has upstream (possibly set via TTY prompt).

    ``False`` means the user declined the prompt. With no terminal to prompt on, or with
    *interactive* off, raise :class:`ConfigError` with the setup guidance every command shares.
    Non-existent local branches are ignored so downstream git commands can report invalid refs.
    *checked_out*: the caller knows *branch* exists (it is checked out); with its upstream in
    *settings* no git call is made, and reading the upstream's tip says when it is gone.
    """
    if checked_out and configured_upstream_abbrev(settings, branch):
        return True
    if not local_branch_exists(cwd, branch):
        return True
    if branch_has_upstream(cwd, branch):
        return True
    if not interactive:
        raise missing_upstream_error(branch, gone=gone_upstream(cwd, branch))
    if ensure_branch_upstream_interactive(cwd, branch, settings=settings):
        return True
    if not prompt_toolkit_can_run():
        raise missing_upstream_error(branch, gone=gone_upstream(cwd, branch))
    return False


def ask_for_needed_upstream(error: NeedsUpstreamError, asked: set[str]) -> bool | None:
    """Ask for the upstream *error* lacks: ``True`` once set, ``False`` when declined, ``None`` when no one can ask.

    Asks once per branch (*asked* collects them), for an existing local branch still without an
    upstream, when the error allows it and a prompt can run. The caller decides whether the
    command may ask at all (``cli_common.run_cli_command``).
    """
    branch = error.branch
    if not error.askable or branch in asked or not prompt_toolkit_can_run():
        return None
    cwd = Path.cwd()
    if not local_branch_exists(cwd, branch) or branch_has_upstream(cwd, branch):
        return None
    asked.add(branch)
    sys.stdout.flush()  # What the command showed before it stopped comes before the question.
    return ask_branch_upstream(cwd, branch, settings=Settings.from_cwd(cwd))


def _suggestion(branch: str) -> tuple[str, str, str | None] | None:
    """The upstream the prompt would offer *branch*, why, and the configured one that is gone, if any;
    ``None`` with nothing to suggest."""
    cwd = Path.cwd()
    try:
        choice = upstream_choice(cwd, branch, settings=Settings.from_cwd(cwd))
    except (GitError, ConfigError):
        return None
    return (choice.suggested, choice.why or "", choice.gone) if choice.suggested else None


def with_suggested_upstream(error: NeedsUpstreamError) -> NeedsUpstreamError:
    """*error* naming the concrete ``git branch --set-upstream-to=…`` when there is a remote branch to
    suggest (what the prompt would offer), for where nobody can be asked."""
    found = _suggestion(error.branch) if isinstance(error, MissingUpstreamError) else None
    if found is None or not isinstance(error, MissingUpstreamError):
        return error
    suggested, why, gone = found
    return missing_upstream_error(
        error.branch, askable=error.askable, suggested=suggested, why=why, gone=gone or error.gone
    )


def assume_suggested_upstream(branch: str, assumed: set[str]) -> bool:
    """Let this process read *branch* as if its upstream were the suggested one, and say so on stderr.

    For a command that only reads, where nobody can be asked. Nothing is written: git takes the two
    ``branch.<name>`` keys from its environment (``GIT_CONFIG_COUNT``), so every git call and the next
    :class:`Settings` snapshot agree. *assumed* collects the branches; the caller puts the
    environment back with :func:`git_config_environment`.

    ``False``, and nothing assumed: a second time for a branch, one whose configured upstream is gone,
    nothing to suggest, or the branch's own copy on the remote, above which nothing would be shown.
    """
    found = None if branch in assumed else _suggestion(branch)
    if found is None:
        return False
    suggested, why, gone = found
    remote, _, target = suggested.partition("/")
    if gone or target == branch:
        return False
    assumed.add(branch)
    count = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
    for key, value in (("remote", remote), ("merge", f"refs/heads/{target}")):
        os.environ[f"GIT_CONFIG_KEY_{count}"] = f"branch.{branch}.{key}"
        os.environ[f"GIT_CONFIG_VALUE_{count}"] = value
        count += 1
    os.environ["GIT_CONFIG_COUNT"] = str(count)
    sys.stdout.flush()
    print(
        f"note: {branch} has no upstream, shown against {suggested} ({why}); "
        f"set it with `git branch --set-upstream-to={suggested} {branch}`",
        file=sys.stderr,
    )
    return True


@contextmanager
def git_config_environment() -> Iterator[None]:
    """Put git's environment configuration (``GIT_CONFIG_*``) back on leaving as it was on entering."""
    before = {key: value for key, value in os.environ.items() if key.startswith("GIT_CONFIG_")}
    try:
        yield
    finally:
        for key in [key for key in os.environ if key.startswith("GIT_CONFIG_") and key not in before]:
            del os.environ[key]
        os.environ.update(before)
