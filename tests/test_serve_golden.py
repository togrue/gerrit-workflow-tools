# Spec: docu/spec/commands/serve.md
"""Golden answers of every ``ger serve`` endpoint: the net under reworking how requests run.

Each endpoint is asked in one fixed world (:func:`tests.serve_golden.review_world`) and its
answer is compared to ``tests/golden/serve/<case>.json``. A change to how the service runs a
request (locks, snapshots, a cache) must leave every answer as it was; a change to what an
endpoint answers updates its golden file in the same commit (``GER_UPDATE_GOLDEN=1``), so the
review shows the difference.

A read is kept whole. An action keeps its own answer and what reads show after it, but a
stack or a commit those carry only by what an action changes (:func:`_digest`): a new field
on a commit row then changes the read cases, not every action's.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from gerrit_workflow_tools.core.gerrit.patchset import changes_ref
from gerrit_workflow_tools.core.git.run import git
from gerrit_workflow_tools.server.api import ROUTES, UNLOCKED_ROUTES
from tests.serve_golden import GOLDEN_DIR, World, check_golden


# --- Reads: one answer each ---------------------------------------------------------

HEAD = "41dc5d5169f42143cafdc59acae0e3693aa04894"
"""The world's top commit: the same on every run, as its dates are fixed (``/file`` takes only an id)."""

READS: dict[str, tuple[str, dict[str, str]]] = {
    "activity": ("/activity", {}),
    "health": ("/health", {}),
    "overview": ("/overview", {}),
    "stack": ("/stack", {}),
    "stack_moves": ("/stack/moves", {}),
    "stack_upstream": ("/stack/upstream", {}),
    "chain_101": ("/chains/101", {}),
    "show_head": ("/show", {"rev": "HEAD"}),
    "show_head_all_comments_files": ("/show", {"rev": "HEAD", "comments": "all", "files": "1"}),
    "show_head_ci_markdown": ("/show", {"rev": "HEAD", "ci": "1", "markdown": "1"}),
    "show_stack_ci": ("/show", {"stack": "1", "ci": "1"}),
    "show_101_comments": ("/show", {"rev": "change:101", "comments": "all"}),
    "diff_head": ("/diff", {"rev": "HEAD"}),
    "diff_103_since_reviewed": ("/diff", {"rev": "change:103", "since": "reviewed"}),
    "file_head": ("/file", {"rev": HEAD, "path": "d.txt"}),
    "patchsets_103": ("/patchsets", {"rev": "change:103"}),
    "rebase_refusal_continue": ("/rebase/refusal", {"action": "continue"}),
    "reviewed_101": ("/reviewed", {"change": "101", "patchset": "1"}),
    "vote_plan_102": ("/vote", {"change": "102"}),
    "vote_plan_chain_101": ("/vote", {"change": "101", "chain": "1"}),
    "review": ("/review", {}),
    "agent_runbook": ("/agent/runbook", {}),
}


@pytest.mark.parametrize("case", sorted(READS))
def test_a_read_answers_what_its_golden_file_holds(serve_world: World, case: str) -> None:
    endpoint, query = READS[case]
    check_golden(f"get_{case}", serve_world.get(endpoint, **query), serve_world.repo)


# --- Actions: the answer, and what the stack reads afterwards -------------------------

_COMMIT_DIGEST = (
    "sha",
    "summary",
    "number",
    "attention_reasons",
    "comments_unresolved",
    "comments_drafted",
    "comments_to_answer",
    "comments_awaiting_reply",
    "comment_chains",
)


def _digest(answer: Any) -> Any:
    """*answer* with each commit it lists cut to what an action changes: which, why it needs you, its comments."""
    if not isinstance(answer, dict) or not isinstance(answer.get("commits"), list):
        return answer
    commits = [{key: commit[key] for key in _COMMIT_DIGEST if key in commit} for commit in answer["commits"]]
    return {**answer, "commits": commits}


def _rewrite_swap(w: World) -> list[Any]:
    order = [row.sha for row in w.rows]
    return [w.post("/stack/rewrite", {"steps": [order[1], order[0], *order[2:]]}), w.get("/stack")]


def _rewrite_fixup_and_drop(w: World) -> list[Any]:
    order = [row.sha for row in w.rows]
    steps = [order[0], order[1], {"sha": order[2], "action": "drop"}, {"sha": order[3], "action": "fixup"}]
    return [w.post("/stack/rewrite", {"steps": steps}), w.get("/stack")]


def _reword_then_undo(w: World) -> list[Any]:
    reworded = w.post("/stack/reword", {"rev": w.rows[1].sha, "message": "A better subject\n\nAnd why.\n"})
    stack = w.get("/stack")
    undone = w.post("/stack/undo", {"head": reworded["head"], "previous_head": reworded["previous_head"]})
    return [reworded, stack, undone, w.get("/stack")]


def _set_upstream(w: World) -> list[Any]:
    return [w.post("/stack/upstream", {"upstream": "origin/main"}), w.get("/stack/upstream")]


def _review_open_and_done(w: World) -> list[Any]:
    for number, row in enumerate(w.rows, start=100):
        git("update-ref", changes_ref(number, 1), row.sha, cwd=w.repo)
    opened = w.post("/review/open", {"change": 102})
    review = w.get("/review")
    return [opened, review, w.post("/review/done", {}), w.get("/review")]


def _comment_new_edit_discard(w: World) -> list[Any]:
    draft = w.post("/comments/new", {"rev": "HEAD", "location": "d.txt:1", "message": "Why?"})
    note = w.post("/comments/new", {"rev": "HEAD", "location": "d.txt", "message": "mine", "state": "note"})
    edited = w.post("/comments/edit", {"rev": "HEAD", "comment_id": note["id"], "message": "ours"})
    shown = w.get("/show", rev="HEAD", comments="all")
    discarded = w.post("/comments/discard", {"rev": "HEAD", "comment_id": note["id"]})
    # Ids made up here (a local note's) are not part of the contract: keep only that they agree.
    return _named_ids([draft, note, edited, shown, discarded, w.get("/show", rev="HEAD", comments="all")])


def _comment_reply(w: World) -> list[Any]:
    reply = w.post("/comments/reply", {"rev": "HEAD", "comment_id": "c3", "message": "Done", "resolved": True})
    return [reply, w.get("/show", rev="HEAD", comments="all")]


def _comment_hold(w: World) -> list[Any]:
    held = w.post("/comments/hold", {"root_id": "c2", "held": True})
    runbook = w.get("/agent/runbook")
    return [held, runbook, w.post("/comments/hold", {"root_id": "c2", "held": False})]


def _mark_reviewed(w: World) -> list[Any]:
    marked = w.post("/reviewed", {"change": 101, "patchset": 1, "paths": ["b.txt"]})
    unmarked = w.post("/reviewed", {"change": 101, "patchset": 1, "path": "b.txt", "reviewed": False})
    return [marked, unmarked, w.get("/reviewed", change="101", patchset="1")]


def _vote_with_a_message(w: World) -> list[Any]:
    body = {"change": 102, "votes": {}, "message": "lgtm", "patch_sets": {"102": 1}}
    return [w.post("/vote", body), w.get("/vote", change="102")]


@dataclass(frozen=True)
class Action:
    run: Callable[[World], list[Any]]
    posts: tuple[str, ...]
    """The endpoints it posts to: its test checks it posts to exactly these."""


ACTIONS: dict[str, Action] = {
    "stack_rewrite_swap": Action(_rewrite_swap, ("/stack/rewrite",)),
    "stack_rewrite_fixup_and_drop": Action(_rewrite_fixup_and_drop, ("/stack/rewrite",)),
    "stack_reword_then_undo": Action(_reword_then_undo, ("/stack/reword", "/stack/undo")),
    "stack_upstream_set": Action(_set_upstream, ("/stack/upstream",)),
    "review_open_and_done": Action(_review_open_and_done, ("/review/open", "/review/done")),
    "comments_new_edit_discard": Action(
        _comment_new_edit_discard, ("/comments/new", "/comments/edit", "/comments/discard")
    ),
    "comments_reply": Action(_comment_reply, ("/comments/reply",)),
    "comments_hold": Action(_comment_hold, ("/comments/hold",)),
    "reviewed_mark": Action(_mark_reviewed, ("/reviewed",)),
    "vote_with_a_message": Action(_vote_with_a_message, ("/vote",)),
}

_MADE_UP_ID = re.compile(r"^(?!c\d+$)[A-Za-z0-9_-]{8,}$")


def _named_ids(answers: list[Any]) -> list[Any]:
    """*answers* with each comment ``id`` that ger or the fake made up named by first appearance."""
    names: dict[str, str] = {}

    def walk(item: Any, key: str = "") -> Any:
        if isinstance(item, dict):
            return {k: walk(v, k) for k, v in item.items()}
        if isinstance(item, list):
            return [walk(v, key) for v in item]
        if key in ("id", "comment_id", "root_id", "in_reply_to") and isinstance(item, str) and _MADE_UP_ID.match(item):
            return names.setdefault(item, f"<id{len(names) + 1}>")
        return item

    return [walk(answer) for answer in answers]


@pytest.mark.parametrize("case", sorted(ACTIONS))
def test_an_action_answers_and_leaves_what_its_golden_file_holds(serve_world: World, case: str) -> None:
    action = ACTIONS[case]
    answers = action.run(serve_world)
    assert sorted({endpoint for method, endpoint in serve_world.asked if method == "POST"}) == sorted(action.posts)
    check_golden(f"post_{case}", [_digest(answer) for answer in answers], serve_world.repo)


# --- Every endpoint has one ----------------------------------------------------------------


def test_every_endpoint_has_a_golden_answer() -> None:
    """A new endpoint gets its golden case with it: this net only helps if it covers everything."""
    asked = {("GET", endpoint) for endpoint, _query in READS.values()}
    asked |= {("POST", endpoint) for action in ACTIONS.values() for endpoint in action.posts}
    routes = {(method, pattern) for method, pattern, _ in (*ROUTES, *UNLOCKED_ROUTES)}
    unasked = {
        f"{method} {pattern}"
        for method, pattern in routes
        if not any(method == m and re.fullmatch(pattern, endpoint) for m, endpoint in asked)
    }
    assert unasked == set(), f"endpoints without a golden case: {sorted(unasked)}"


def test_every_golden_file_belongs_to_a_case() -> None:
    """A case removed with its endpoint takes its golden file along."""
    cases = {f"get_{case}.json" for case in READS} | {f"post_{case}.json" for case in ACTIONS}
    files = {path.name for path in GOLDEN_DIR.glob("*.json")}
    assert files - cases == set(), f"golden files without a case: {sorted(files - cases)}"
