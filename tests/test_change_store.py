"""Tests for ChangeStore — the payload-backed GerritRest implementation."""

from __future__ import annotations

import inspect
import threading
from collections.abc import Callable
from functools import partial

import pytest

from gerrit_workflow_tools.core.gerrit.rest import BareChangeIdError, GerritApiError, GerritRest, parallel_map
from gerrit_workflow_tools.core.reviewers.accounts import reviewer_accounts_from_change_info
from tests.change_store import ChangeStore
from tests.cli_gerrit_mocks import change_info_for_sha


CID_A = "I" + "a" * 40
CID_B = "I" + "b" * 40


def _store() -> ChangeStore:
    """Two branches carrying the same Change-Id, plus a second change on main."""
    main_a = change_info_for_sha("sha_a_main", CID_A, branch="main", number=1)
    dev_a = change_info_for_sha("sha_a_dev", CID_A, branch="dev", number=2)
    main_b = change_info_for_sha("sha_b_main", CID_B, branch="main", number=3)
    return ChangeStore({str(row["id"]): row for row in (main_a, dev_a, main_b)})


# ---------------------------------------------------------------------------
# Query shapes the project actually issues
# ---------------------------------------------------------------------------


def test_project_scoped_or_returns_every_branch() -> None:
    """The stack overlay queries without branch: and disambiguates client-side."""
    rows = _store().query_changes(f"project:testproj (change:{CID_A} OR change:{CID_B})")
    assert sorted(row["_number"] for row in rows) == [1, 2, 3]


def test_triplet_scope_selects_one_branch() -> None:
    rows = _store().query_changes(f"project:testproj branch:dev change:{CID_A}")
    assert [row["_number"] for row in rows] == [2]


def test_bare_change_id_without_project_scope_matches_all_branches() -> None:
    rows = _store().query_changes(f"change:{CID_A}")
    assert sorted(row["_number"] for row in rows) == [1, 2]


def test_unknown_change_id_returns_empty_not_error() -> None:
    assert _store().query_changes(f"change:{'I' + 'c' * 40}") == []


def test_n_limits_returned_rows() -> None:
    rows = _store().query_changes(f"project:testproj (change:{CID_A} OR change:{CID_B})", n=2)
    assert len(rows) == 2


def test_stub_query_answers_searches_the_payload_engine_cannot_model() -> None:
    store = _store()
    row = change_info_for_sha("sha_x", "I" + "d" * 40, number=99)
    store.stub_query("status:open", [row])
    assert [r["_number"] for r in store.query_changes("status:open")] == [99]


def test_commit_query_matches_current_revision() -> None:
    store = _store()
    rows = store.query_changes("commit:sha_a_main")
    assert [row["_number"] for row in rows] == [1]


def test_query_without_options_omits_optional_fields() -> None:
    """Gerrit sends labels, revisions and submittable only when asked; so does the store."""
    (row,) = _store().query_changes(f"project:testproj branch:main change:{CID_B}")
    assert {"labels", "current_revision", "revisions", "submittable", "reviewers"}.isdisjoint(row)
    assert row["_number"] == 3


def test_query_with_options_keeps_what_they_ask_for() -> None:
    (row,) = _store().query_changes(
        f"project:testproj branch:main change:{CID_B}",
        options=["LABELS", "CURRENT_REVISION", "SUBMITTABLE"],
    )
    assert row["current_revision"] == "sha_b_main"
    assert row["submittable"] is True
    assert "all" not in row["labels"]["Verified"]  # votes per account need DETAILED_LABELS
    assert "reviewers" not in row


def test_get_change_carries_the_batch_row_fields() -> None:
    """``get_change`` is cached beside batch rows, so it must carry what they carry."""
    change = _store().get_change(f"testproj~main~{CID_B}")
    assert change["current_revision"] == "sha_b_main"
    assert "submittable" in change and "labels" in change and "reviewers" in change


# ---------------------------------------------------------------------------
# Lookup by the several things Gerrit accepts as a change id
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ref, expected_number",
    [
        (f"testproj~dev~{CID_A}", 2),
        ("3", 3),
    ],
)
def test_get_change_accepts_triplet_and_number(ref: str, expected_number: int) -> None:
    assert _store().get_change(ref)["_number"] == expected_number


def test_get_change_unknown_raises_gerrit_api_error() -> None:
    """Misses must surface as the seam's error type, so callers map them normally."""
    with pytest.raises(GerritApiError, match="no matching change"):
        _store().get_change("testproj~main~" + "I" + "f" * 40)


# ---------------------------------------------------------------------------
# Stateful writes
# ---------------------------------------------------------------------------


def test_added_reviewers_are_visible_to_a_later_read() -> None:
    store = _store()
    triplet = f"testproj~main~{CID_A}"
    store.set_reviewers_batch(triplet, reviewers=["alice"], ccs=["bob"])

    rows = store.list_change_reviewers(triplet)
    by_state = {row["account"]["username"]: row["state"] for row in rows}
    assert by_state["alice"] == "REVIEWER"
    assert by_state["bob"] == "CC"

    # and through the ChangeInfo the production normalizer reads
    slugs = [account.slug for account in reviewer_accounts_from_change_info(store.get_change(triplet))]
    assert "alice" in slugs and "bob" in slugs


def test_adding_the_same_reviewer_twice_does_not_duplicate() -> None:
    store = _store()
    triplet = f"testproj~main~{CID_A}"
    store.set_reviewers_batch(triplet, reviewers=["alice"])
    store.set_reviewers_batch(triplet, reviewers=["alice"])
    usernames = [row["account"]["username"] for row in store.list_change_reviewers(triplet)]
    assert usernames.count("alice") == 1


def test_delete_reviewer_removes_by_account_id() -> None:
    store = _store()
    triplet = f"testproj~main~{CID_A}"
    store.set_reviewers_batch(triplet, reviewers=["alice"])
    alice = next(r for r in store.list_change_reviewers(triplet) if r["account"]["username"] == "alice")

    store.delete_reviewer(triplet, alice["account"]["_account_id"])

    usernames = [row["account"]["username"] for row in store.list_change_reviewers(triplet)]
    assert "alice" not in usernames


def test_writes_touch_only_the_addressed_branch() -> None:
    """Same Change-Id on two branches must not share reviewer state."""
    store = _store()
    store.set_reviewers_batch(f"testproj~main~{CID_A}", reviewers=["alice"])
    dev_usernames = [row["account"]["username"] for row in store.list_change_reviewers(f"testproj~dev~{CID_A}")]
    assert "alice" not in dev_usernames


def test_topic_wip_and_private_are_observable() -> None:
    store = _store()
    triplet = f"testproj~main~{CID_A}"
    store.set_topic(triplet, "my-topic")
    store.set_wip(triplet, True)
    store.set_private(triplet, True)

    change = store.get_change(triplet)
    assert change["topic"] == "my-topic"
    assert change["work_in_progress"] is True
    assert change["is_private"] is True

    store.set_topic(triplet, None)
    assert store.get_change(triplet)["topic"] is None


# ---------------------------------------------------------------------------
# Call recording
# ---------------------------------------------------------------------------


def test_queries_are_recorded_in_order() -> None:
    store = _store()
    store.query_changes(f"change:{CID_A}")
    store.query_changes(f"project:testproj change:{CID_B}")
    assert store.queries() == [f"change:{CID_A}", f"project:testproj change:{CID_B}"]


def _interleaved(store: ChangeStore, turns: list[str], jobs: dict[str, list[str]]) -> None:
    """Ask *store* a root query, then run *jobs* in a ``parallel_map`` whose calls land in *turns* order."""
    turn = threading.Condition()
    order = iter(turns)
    current = [next(order)]

    def ask(query: str) -> None:
        with turn:
            turn.wait_for(lambda: current[0] == query, timeout=5)
            store.query_changes(query)
            current[0] = next(order, "")
            turn.notify_all()

    def job(queries: list[str]) -> None:
        for query in queries:
            ask(query)

    store.query_changes("before")
    parallel_map(partial(job, queries) for queries in jobs.values())
    store.query_changes("after")


def _query_order(store: ChangeStore) -> list[tuple[object, str]]:
    return [(call.job, call.args[0]) for call in store.ordered_calls()]


@pytest.mark.usefixtures("parallel_jobs")
def test_ordered_calls_do_not_depend_on_how_parallel_jobs_interleave() -> None:
    jobs = {"a": ["a1", "a2"], "b": ["b1", "b2"]}
    one, other = _store(), _store()
    _interleaved(one, ["a1", "b1", "a2", "b2"], jobs)
    _interleaved(other, ["b1", "b2", "a1", "a2"], jobs)

    assert one.queries() == ["before", "a1", "b1", "a2", "b2", "after"]
    assert other.queries() == ["before", "b1", "b2", "a1", "a2", "after"]
    expected = [
        ((), "before"),
        (((0, 0),), "a1"),
        (((0, 0),), "a2"),
        (((0, 1),), "b1"),
        (((0, 1),), "b2"),
        ((), "after"),
    ]
    assert _query_order(one) == _query_order(other) == expected


@pytest.mark.usefixtures("parallel_jobs")
def test_ordered_calls_keep_batches_apart_and_number_nested_ones_per_caller() -> None:
    store = _store()

    def nested(name: str) -> Callable[[], object]:
        return lambda: parallel_map(
            [partial(store.query_changes, f"{name}.0"), partial(store.query_changes, f"{name}.1")]
        )

    parallel_map([partial(store.query_changes, "first")])
    parallel_map([nested("x"), nested("y")])

    order = _query_order(store)
    assert order[0] == (((0, 0),), "first")
    assert order[1:] == [
        (((1, 0), (0, 0)), "x.0"),
        (((1, 0), (0, 1)), "x.1"),
        (((1, 1), (0, 0)), "y.0"),
        (((1, 1), (0, 1)), "y.1"),
    ]


def test_ordered_calls_refuse_pool_calls_that_are_not_tagged() -> None:
    store = _store()
    parallel_map([partial(store.query_changes, "q")])
    with pytest.raises(AssertionError, match="parallel_jobs fixture"):
        store.ordered_calls()


def test_calls_to_records_arguments() -> None:
    store = _store()
    store.set_topic(f"testproj~main~{CID_A}", "t")
    calls = store.calls_to("set_topic")
    assert len(calls) == 1
    assert calls[0].args == (f"testproj~main~{CID_A}", "t")


def test_comments_and_checks_default_empty_and_can_be_seeded() -> None:
    store = _store()
    triplet = f"testproj~main~{CID_A}"
    assert store.get_comments(triplet) == {}
    assert store.get_checks(triplet) == []
    assert store.get_messages(triplet) == []

    store.set_comments(triplet, {"a.py": [{"id": "c1", "message": "hi"}]})
    store.set_checks(triplet, [{"state": "FAILED", "checker_name": "build"}])
    store.set_messages(triplet, [{"message": "Build failed"}])
    assert store.get_comments(triplet)["a.py"][0]["message"] == "hi"
    assert store.get_checks(triplet)[0]["checker_name"] == "build"
    assert store.get_messages(triplet)[0]["message"] == "Build failed"


def test_comments_seeded_by_number_are_found_by_triplet() -> None:
    """Seeding and reading may use different aliases for the same change."""
    store = _store()
    store.set_comments("1", {"a.py": [{"id": "c1", "message": "hi"}]})
    assert store.get_comments(f"testproj~main~{CID_A}")["a.py"][0]["message"] == "hi"


@pytest.mark.parametrize("bare", [CID_A, CID_B])
def test_every_per_change_operation_refuses_a_bare_change_id(bare: str) -> None:
    """Like HttpGerritRest's URL seam: a bare Change-Id, ambiguous (CID_A) or not (CID_B), is a bug."""
    store = _store()
    for call in (
        lambda: store.get_change(bare),
        lambda: store.get_comments(bare),
        lambda: store.list_drafts(bare),
        lambda: store.suggest_change_reviewers(bare, query="al"),
        lambda: store.set_reviewers_batch(bare, reviewers=["alice"]),
    ):
        with pytest.raises(BareChangeIdError, match="bare Change-Id"):
            call()


# ---------------------------------------------------------------------------
# Conformance to the seam
# ---------------------------------------------------------------------------


def _protocol_operations() -> dict[str, inspect.Signature]:
    return {
        name: inspect.signature(member)
        for name, member in vars(GerritRest).items()
        if callable(member) and not name.startswith("_")
    }


def test_change_store_implements_every_gerrit_rest_operation() -> None:
    """ChangeStore must satisfy GerritRest.

    mypy only runs over ``src/`` and ChangeStore lives here, so the type checker cannot
    catch drift between the two. This asserts it instead — without it, adding an operation
    to the seam would silently leave ChangeStore behind and every test using it would keep
    passing against a stale surface.
    """
    operations = _protocol_operations()
    assert len(operations) >= 14, f"expected the full seam, discovered {sorted(operations)}"

    for name, signature in operations.items():
        implementation = getattr(ChangeStore, name, None)
        assert implementation is not None, f"ChangeStore does not implement GerritRest.{name}"
        assert inspect.signature(implementation) == signature, f"ChangeStore.{name} has drifted from GerritRest.{name}"


def test_change_store_exposes_web_base() -> None:
    """``web_base`` is part of the seam, not just an implementation detail."""
    assert ChangeStore({}, web_base="https://g.example/").web_base == "https://g.example"
