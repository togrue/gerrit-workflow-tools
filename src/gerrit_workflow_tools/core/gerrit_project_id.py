"""Resolve Gerrit project name from config or remote URL."""

from __future__ import annotations

import re
from pathlib import Path

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.git_run import GitError, git_out


def parse_project_name_from_remote_url(remote_url: str) -> str | None:
    """Return Gerrit project path from a git remote URL."""
    s = remote_url.strip()
    if not s:
        return None

    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", s):
        m_url = re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://[^/]+/(.+)$", s)
        if not m_url:
            return None
        path = m_url.group(1)
    else:
        # scp-like syntax: user@host:path/to/repo(.git)
        m = re.match(r"^[^@]+@[^:]+:(.+)$", s)
        if not m:
            return None
        path = m.group(1)

    path = path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")]
    if path.startswith("a/"):
        path = path[2:]
    # scp-style URL with non-default SSH port: user@host:29418/project → project
    port_prefix = re.match(r"^(\d{1,5})/(.+)$", path)
    if port_prefix and 0 < int(port_prefix.group(1)) <= 65535:
        path = port_prefix.group(2)
    return path or None


def resolve_gerrit_project_name(cwd: Path | str | None, *, settings: Settings) -> str | None:
    """Resolve project name for this repo, preferring ``ger.project``."""
    override = settings.gerrit_project
    if override:
        return override
    remote = settings.gerrit_remote
    url = settings.remote_url(remote)
    if url:
        return parse_project_name_from_remote_url(url)
    try:
        url = git_out("remote", "get-url", remote, cwd=cwd)
    except GitError:
        return None
    return parse_project_name_from_remote_url(url)
