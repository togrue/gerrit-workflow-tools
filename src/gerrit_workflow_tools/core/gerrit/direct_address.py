"""Fetching the one change a directly-addressed **changeish** names: triplet, change number,
``refs/changes/…`` ref, URL or query. The Change-Id kinds go through narrowing instead."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from gerrit_workflow_tools.core.changeish import Changeish, address_problem, unresolved_change_message
from gerrit_workflow_tools.core.gerrit.change_view import ChangeView
from gerrit_workflow_tools.core.gerrit.rest import (
    LIGHT_QUERY_OPTIONS,
    GerritApiError,
    GerritRest,
    pick_change_from_query_result,
)
from gerrit_workflow_tools.core.gerrit.stack_context import ChangeResolutionError


def _fetch_change_row(get_change: Callable[[str], dict[str, Any]], change_key: str, raw: str) -> dict[str, Any]:
    """Only Gerrit's 404 means "not found"; any other failure is Gerrit's and says so."""
    try:
        return get_change(change_key)
    except GerritApiError as e:
        if e.status != 404:
            raise
        raise ChangeResolutionError(unresolved_change_message(raw)) from e


def _fetch_single_from_query(client: GerritRest, query: str) -> dict[str, Any]:
    rows = client.query_changes(query, options=list(LIGHT_QUERY_OPTIONS))
    try:
        return pick_change_from_query_result(rows)
    except GerritApiError as e:
        raise ChangeResolutionError(str(e)) from e


def fetch_addressed_change(
    parsed: Changeish, client: GerritRest, get_change: Callable[[str], dict[str, Any]], *, web_base: str | None
) -> dict[str, Any]:
    """Fetch the one ChangeInfo a directly-addressed changeish names.

    Triplet, change number, ``refs/changes/…`` ref, URL and query all name exactly one change
    and differ only in how the address is spelled — which the grammar has already worked out.
    """
    if problem := address_problem(parsed, web_base=web_base):
        raise ChangeResolutionError(problem)
    if parsed.kind == "triplet":
        return _fetch_change_row(get_change, parsed.raw, parsed.raw)

    if parsed.kind == "query":
        if not parsed.query:
            raise ChangeResolutionError("empty Gerrit query")
        return _fetch_single_from_query(client, parsed.query)

    number = parsed.number
    if parsed.kind == "change-number" and not (number and number.isdigit() and int(number) > 0):
        raise ChangeResolutionError(f"invalid change number: {parsed.raw!r}")
    if number is None:
        raise ChangeResolutionError(f"cannot parse Gerrit change number from URL: {parsed.raw!r}")
    row = _fetch_change_row(get_change, number, parsed.raw)
    if problem := ChangeView.from_payload(row).contradicts(parsed):
        raise ChangeResolutionError(problem)
    return row
