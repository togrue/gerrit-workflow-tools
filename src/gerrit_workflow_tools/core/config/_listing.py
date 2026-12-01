"""Git's answer to ``git config --list --show-scope --show-origin``: every effective key, its value,
scope and the file it came from.

The one place ger asks git for its whole configuration. :class:`~gerrit_workflow_tools.core.config.settings.Settings`
is built on it; this module knows the output format and nothing about what the keys mean.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gerrit_workflow_tools.core.config.keys import ConfigScope, canonical_cfg_key
from gerrit_workflow_tools.core.git.run import git


_SCOPE_BY_NAME = {scope.value: scope for scope in ConfigScope}
_FILE_ORIGIN = "file:"
_COMMAND_LINE_ORIGIN = "command line:"


@dataclass(frozen=True)
class ConfigListing:
    """The effective configuration as git listed it: last value wins for each key, keys canonical.

    *files* are the files values came from, as git named them (relative ones from the top level).
    *on_branch* says an ``includeIf.onbranch:`` is among them, so the checked-out branch matters.
    *includes* pairs each ``include.path`` / ``includeIf.<condition>.path`` value with the file
    that names it (``None`` off the command line), taken or not. *complete* is false when git
    failed, or a value came from somewhere other than a file or the command line (a blob):
    then the files do not tell where the configuration came from.
    """

    values: dict[str, str]
    scopes: dict[str, ConfigScope]
    files: frozenset[str] = frozenset()
    includes: tuple[tuple[str | None, str], ...] = ()
    on_branch: bool = False
    complete: bool = True


def _is_include(key: str) -> bool:
    lower = key.lower()
    return lower == "include.path" or (lower.startswith("includeif.") and lower.endswith(".path"))


def read_config_listing(cwd: Path | str | None) -> ConfigListing:
    """Parse effective ``git config --list --show-scope --show-origin -z``; last value wins for each key.

    ``-z`` keeps a value with a line break whole. A key with no value (``[core] bare``) is skipped,
    as before: nothing ger reads is spelled that way.
    """
    p = git("config", "--list", "--show-scope", "--show-origin", "-z", cwd=cwd, check=False)
    values: dict[str, str] = {}
    scopes: dict[str, ConfigScope] = {}
    files: set[str] = set()
    includes: list[tuple[str | None, str]] = []
    on_branch = False
    complete = p.returncode == 0
    fields = (p.stdout or "").split("\0")
    for i in range(0, len(fields) - 2, 3):
        scope_name, origin, entry = fields[i : i + 3]
        key, has_value, value = entry.partition("\n")
        scope = _SCOPE_BY_NAME.get(scope_name.strip().lower())
        source = origin[len(_FILE_ORIGIN) :] if origin.startswith(_FILE_ORIGIN) else None
        if source is not None:
            files.add(source)
        else:
            complete = complete and origin == _COMMAND_LINE_ORIGIN
        if _is_include(key):
            includes.append((source, value))
            on_branch = on_branch or key.lower().startswith("includeif.onbranch:")
        if scope is None or not has_value:
            continue
        canon = canonical_cfg_key(key)
        values[canon] = value
        scopes[canon] = scope
    return ConfigListing(values, scopes, frozenset(files), tuple(includes), on_branch, complete)
