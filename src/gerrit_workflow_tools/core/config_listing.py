"""Git's answer to ``git config --list --show-scope``: every effective key, its value and scope.

The one place ger asks git for its whole configuration. :class:`~gerrit_workflow_tools.core.config.Settings`
is built on it; this module knows the output format and nothing about what the keys mean.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gerrit_workflow_tools.core.config_keys import ConfigScope, canonical_cfg_key
from gerrit_workflow_tools.core.git_run import git


_SCOPE_BY_NAME = {scope.value: scope for scope in ConfigScope}


@dataclass(frozen=True)
class ConfigListing:
    """The effective configuration as git listed it: last value wins for each key, keys canonical."""

    values: dict[str, str]
    scopes: dict[str, ConfigScope]


def _parse_show_scope_line(raw: str) -> tuple[ConfigScope, str, str] | None:
    """Parse one ``git config --list --show-scope`` line into scope, key, and value."""
    if not raw.strip() or "\t" not in raw or "=" not in raw:
        return None
    scope_name, rest = raw.split("\t", 1)
    scope = _SCOPE_BY_NAME.get(scope_name.strip().lower())
    if scope is None or "=" not in rest:
        return None
    key, value = rest.split("=", 1)
    return scope, key, value


def read_config_listing(cwd: Path | str | None) -> ConfigListing:
    """Parse effective ``git config --list --show-scope``; last value wins for each key."""
    p = git("config", "--list", "--show-scope", cwd=cwd, check=False)
    values: dict[str, str] = {}
    scopes: dict[str, ConfigScope] = {}
    if p.returncode != 0 or not p.stdout:
        return ConfigListing(values, scopes)
    for raw in p.stdout.splitlines():
        parsed = _parse_show_scope_line(raw)
        if parsed is None:
            continue
        scope, key, value = parsed
        canon = canonical_cfg_key(key)
        values[canon] = value
        scopes[canon] = scope
    return ConfigListing(values, scopes)
