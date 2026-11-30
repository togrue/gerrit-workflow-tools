"""Which git runs: its version, asked once per git executable and kept in ger's cache.

A feature git gained in a release (``merge-tree --stdin`` answering line by line, 2.49) is used
only where this says the git has it. The answer is kept under the executable's path, size and
modification time, so a new git is asked again and an unchanged one costs no call.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from pathlib import Path

from gerrit_workflow_tools.core.gerrit.paths import xdg_cache_home
from gerrit_workflow_tools.core.git_run import git


logger = logging.getLogger(__name__)

_VERSION = re.compile(r"git version (\d+)\.(\d+)(?:\.(\d+))?")


def _cache_file() -> Path:
    return xdg_cache_home() / "ger" / "git-version.json"


def _executable_key() -> str | None:
    """The git executable ``subprocess`` would run, as path, size and modification time; ``None`` unfound."""
    found = shutil.which("git")
    if not found:
        return None
    try:
        stat = os.stat(found)
    except OSError:
        return None
    return f"{os.path.realpath(found)}|{stat.st_size}|{stat.st_mtime_ns}"


def parse_git_version(text: str) -> tuple[int, int, int] | None:
    """``(major, minor, patch)`` from what ``git version`` says, ``None`` where it says something else."""
    match = _VERSION.search(text)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)) if match else None


def git_version(cwd: Path | str | None = None) -> tuple[int, int, int] | None:
    """The version of the git ger runs; ``None`` where it cannot be told. One ``git version`` the
    first time an executable is met, none after."""
    key = _executable_key()
    path = _cache_file()
    if key is not None:
        try:
            kept = json.loads(path.read_text(encoding="utf-8"))
            if kept.get("key") == key and (version := parse_git_version(str(kept.get("version", "")))):
                return version
        except (OSError, ValueError, AttributeError):
            pass
    said = git("version", cwd=cwd, check=False)
    version = parse_git_version(said.stdout) if said.returncode == 0 else None
    if version is not None and key is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            scratch = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            scratch.write_text(json.dumps({"key": key, "version": said.stdout.strip()}), encoding="utf-8")
            os.replace(scratch, path)
        except OSError as exc:  # a cache that cannot be written only costs the call next time
            logger.debug("git version not kept: %s", exc)
    return version
