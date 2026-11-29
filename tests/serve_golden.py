"""The fixed world the ``ger serve`` golden answers are taken in, and how an answer is made comparable.

The repository is built with fixed author and committer dates, so its commit ids are the same
on every run; a commit made while a test runs (a rewrite) gets the same fixed dates. What
still depends on the moment (``generated``, ages, a ``fetched_at`` stamp) or on where the
test runs (the repository's path) is replaced by a placeholder.
"""

from __future__ import annotations

import difflib
import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from gerrit_workflow_tools.core.git.run import git
from gerrit_workflow_tools.core.stack.local_stack import Commit
from gerrit_workflow_tools.server.api import PREFIX, GerApi
from tests.change_store import ChangeStore
from tests.ci_fakes import FakeCiHttp, jenkins_build
from tests.fixtures import configure_gerrit_target, make_stack_repo
from tests.test_serve import _gerrit


GOLDEN_DIR = Path(__file__).parent / "golden" / "serve"
UPDATE_ENV = "GER_UPDATE_GOLDEN"
"""Set to ``1`` to write the answers as the new golden files instead of comparing to them."""

FIXED_DATE = "2026-11-01T12:00:00+00:00"
_DATE_ENV = {"GIT_AUTHOR_DATE": FIXED_DATE, "GIT_COMMITTER_DATE": FIXED_DATE}
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?")


@contextmanager
def fixed_git_dates() -> Iterator[None]:
    """Every commit made meanwhile, by the test or by ger, gets :data:`FIXED_DATE`."""
    with pytest.MonkeyPatch.context() as patch:
        for name, value in _DATE_ENV.items():
            patch.setenv(name, value)
        yield


def build_template(root: Path) -> Path:
    """``stack_repo``'s graph and settings, with fixed dates and LF files: the same commit ids everywhere."""
    with fixed_git_dates():
        repo = make_stack_repo(root / "repo", newline="\n")
        configure_gerrit_target(repo, "main")
        git("remote", "set-url", "origin", ".", cwd=repo)
        git("config", "ger.project", "testproj", cwd=repo)
    return repo


@dataclass
class World:
    """One repository and the Gerrit and CI it is served with; :meth:`get` and :meth:`post` ask it."""

    repo: Path
    api: GerApi
    store: ChangeStore
    keys: list[str]
    rows: list[Commit]
    asked: list[tuple[str, str]] = field(default_factory=list)
    """Each ``(method, endpoint)`` asked so far, in order."""

    def get(self, endpoint: str, **query: str) -> dict[str, Any]:
        """A read, as ``ger serve`` routes it: a route that runs beside other requests included."""
        self.asked.append(("GET", endpoint))
        asked = {name: [value] for name, value in query.items()}
        unlocked = self.api.handle_unlocked("GET", f"{PREFIX}{endpoint}", asked)
        return unlocked if unlocked is not None else self.api.handle("GET", f"{PREFIX}{endpoint}", asked)

    def post(self, endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
        """An action."""
        self.asked.append(("POST", endpoint))
        return self.api.handle("POST", f"{PREFIX}{endpoint}", {}, body)


def review_world(repo: Path) -> World:
    """The local stack as changes 100-103: comments on 101 and 103, a failed build on 102 and 103.

    The richest answer each endpoint gives: comment chains, CI findings (introduced on 102,
    inherited on 103), the attention reasons and the agent runbook all have something to say.
    """
    overrides = [{}, {"unresolved_comment_count": 2}, {"verified": -1}, {"verified": -1, "unresolved_comment_count": 1}]
    store, keys, rows = _gerrit(repo, overrides)
    store.set_comments(
        keys[1],
        {
            "b.txt": [
                {"id": "c1", "line": 1, "message": "rename this", "unresolved": True, "patch_set": 1},
                {"id": "c2", "line": 1, "message": "is this the right design?", "unresolved": True, "patch_set": 1},
            ]
        },
    )
    store.set_comments(
        keys[3], {"d.txt": [{"id": "c3", "line": 1, "message": "why here?", "unresolved": True, "patch_set": 1}]}
    )
    api = GerApi(repo, gerrit=store, ci_http=FakeCiHttp(jenkins_build()))
    return World(repo=repo, api=api, store=store, keys=keys, rows=rows)


def comparable(answer: Any, repo: Path) -> Any:
    """*answer* with what depends on the moment or on the test's directory replaced by placeholders."""
    places = sorted({str(repo), str(repo.resolve()), repo.as_posix(), repo.resolve().as_posix()}, key=len, reverse=True)
    now = datetime.now(timezone.utc)

    def stamp(match: re.Match[str]) -> str:
        text = match.group(0).replace(" ", "T").rstrip("Z").split(".")[0]
        try:
            when = datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
        except ValueError:
            return match.group(0)
        return "<now>" if abs(now - when) < timedelta(hours=1) else match.group(0)

    def value(item: Any, key: str = "") -> Any:
        if key == "generated" or key.endswith("_seconds"):
            return "<clock>"
        if isinstance(item, dict):
            return {k: value(v, k) for k, v in item.items()}
        if isinstance(item, list):
            return [value(v) for v in item]
        if isinstance(item, str):
            for place in places:
                item = item.replace(place, "<repo>")
            return _STAMP.sub(stamp, item)
        return item

    return value(answer)


def check_golden(name: str, answer: Any, repo: Path) -> None:
    """*answer*, made :func:`comparable`, is what ``golden/serve/<name>.json`` holds (or becomes it)."""
    path = GOLDEN_DIR / f"{name}.json"
    text = json.dumps(comparable(answer, repo), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if os.environ.get(UPDATE_ENV) == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return
    assert path.exists(), f"no golden answer {path.name}: run with {UPDATE_ENV}=1 and review the new file"
    expected = path.read_text(encoding="utf-8")
    diff = "".join(difflib.unified_diff(expected.splitlines(True), text.splitlines(True), path.name, "answer", n=2))
    assert not diff, (
        f"{name}: the answer differs from {path.name}. If the change is intended, run with "
        f"{UPDATE_ENV}=1 and review the diff of the golden file.\n{diff}"
    )
