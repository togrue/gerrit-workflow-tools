"""Shared helpers for unit tests."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from gerrit_workflow_tools.core.git.run import _run_git, git, git_out
from gerrit_workflow_tools.server.httpd import GerHttpServer


class Tty:
    """A ``sys.stdin`` stand-in that is a terminal."""

    def isatty(self) -> bool:
        return True


class NotTty:
    """A ``sys.stdin`` stand-in that is not a terminal (a pipe or a file)."""

    def isatty(self) -> bool:
        return False


def ref_exists(repo: Path, ref: str) -> bool:
    p = git("rev-parse", "--verify", ref, cwd=repo, check=False)
    return p.returncode == 0


def add_submodule(repo: Path, tmp_path: Path, name: str = "lib") -> Path:
    """A submodule *name* with two commits, recorded (and checked out) at the second."""
    lib = tmp_path / name
    lib.mkdir()
    git("init", "-b", "main", cwd=lib)
    for text in ("a\n", "b\n"):
        (lib / "a.txt").write_text(text, encoding="utf-8")
        git("add", ".", cwd=lib)
        git("commit", "-m", f"lib {text.strip()}", cwd=lib)
    git("-c", "protocol.file.allow=always", "submodule", "add", str(lib), name, cwd=repo)
    git("commit", "-m", f"add {name}", cwd=repo)
    return repo / name


def write_rebase_head(repo: Path, branch: str, *, state_dir: str = "rebase-merge") -> None:
    """Simulate an in-progress rebase by writing ``head-name`` under ``state_dir``."""
    git_dir = Path(git_out("rev-parse", "--git-dir", cwd=repo))
    if not git_dir.is_absolute():
        git_dir = repo / git_dir
    path = git_dir / state_dir
    path.mkdir(parents=True, exist_ok=True)
    (path / "head-name").write_text(f"refs/heads/{branch}\n", encoding="utf-8")


def force_zero_change_trust_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """Expire the ChangeInfo trust window so tests exercise the freshness probe."""

    from gerrit_workflow_tools.core.gerrit.service import GerritService

    orig_init = GerritService.__init__

    def _init(self: Any, *args: Any, **kwargs: Any) -> None:
        orig_init(self, *args, **kwargs)
        self.trust_window_seconds = 0

    monkeypatch.setattr(GerritService, "__init__", _init)


def in_branch_history(repo: Path, sha: str, branch: str | None = None) -> None:
    """Put *sha* in *branch*'s history (default: the checked-out one) as an earlier position of it, as
    pushing it from here and then amending or rebasing leaves it: in the branch's reflog."""
    ref = f"refs/heads/{branch}" if branch else git_out("symbolic-ref", "HEAD", cwd=repo)
    tip = git_out("rev-parse", ref, cwd=repo)
    git("update-ref", "-m", "test: pushed from here", ref, sha, cwd=repo)
    git("update-ref", "-m", "test: amended since", ref, tip, cwd=repo)


def plain_git(cmd: object) -> list[str]:
    """A git command line without its ``-c key=value`` options, as a test asks what ger ran
    (``git rebase -i base``); empty for anything that is not a list of strings."""
    if not isinstance(cmd, (list, tuple)):
        return []
    args = [str(arg) for arg in cmd]
    out: list[str] = []
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg == "-c" and out == ["git"]:
            skip = True
        else:
            out.append(arg)
    return out


@contextmanager
def count_git() -> Iterator[MagicMock]:
    """Every git subprocess run inside the block, recorded on the yielded mock; git still runs."""
    with patch("gerrit_workflow_tools.core.git.run._run_git", wraps=_run_git) as run:
        yield run


@contextmanager
def serving(server: GerHttpServer) -> Iterator[GerHttpServer]:
    """*server* answering on a background thread; on exit it lets waiting clients go and stops."""
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.api.activity.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def http_json(
    server: GerHttpServer,
    path: str,
    *,
    token: str | None,
    body: Any = None,
    data: bytes | None = None,
    host: str | None = None,
    timeout: float = 10,
) -> tuple[int, Any]:
    """Status and JSON answer of one request to *server*; a *body* or raw *data* makes it a POST."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if host:
        headers["Host"] = host
    if body is not None:
        data = json.dumps(body).encode()
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(server.url + path, headers=headers, data=data)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())
