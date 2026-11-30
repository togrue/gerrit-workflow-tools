"""Integration: HttpGerritRest.set_topic sets and clears the topic on a change."""

from __future__ import annotations

import secrets
from pathlib import Path

import pytest

from gerrit_workflow_tools.cli.commands.push import main as ger_push_main
from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.gerrit.http_rest import HttpGerritRest
from tests.conftest import run_cli
from tests.integration.conftest import GerritIntegrationContext
from tests.integration.gerrit_http import GerritHttpSession, quote_change_id
from tests.integration.integration_helpers import (
    first_change_triplet_from_tip,
    prepare_topic_repo,
)
from tests.integration.repo_builder import build_linear_chain


def test_set_topic_sets_and_clears(
    tmp_path: Path,
    gerrit_integration_context: GerritIntegrationContext,
    gerrit_admin_session: GerritHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HttpGerritRest.set_topic must set a non-empty topic and clear it without raising."""
    ctx = gerrit_integration_context
    topic_branch = f"st_{secrets.token_hex(4)}"
    repo = prepare_topic_repo(ctx, tmp_path, topic_branch)
    build_linear_chain(repo, ["feat: set_topic integration test"])

    code, _out, err = run_cli(repo, ger_push_main, ["--yes", "--no-rebase-check"], monkeypatch)
    assert code == 0, err

    change_ref = first_change_triplet_from_tip(gerrit_admin_session, ctx.project_verified, topic_branch)
    assert change_ref, "expected an open change after push"

    # HttpGerritRest reads credentials from the git config set by prepare_topic_repo.
    client = HttpGerritRest.from_settings(Settings.from_cwd(repo), web_base=ctx.http_base)

    # --- set a non-empty topic ---
    new_topic = f"my-topic-{secrets.token_hex(3)}"
    client.set_topic(change_ref, new_topic)  # must not raise

    enc = quote_change_id(change_ref)
    detail = gerrit_admin_session.get_json(f"changes/{enc}/detail")
    assert isinstance(detail, dict)
    assert detail.get("topic") == new_topic, f"expected topic {new_topic!r} on Gerrit, got {detail.get('topic')!r}"

    # --- clear the topic ---
    client.set_topic(change_ref, None)  # must not raise

    detail_after = gerrit_admin_session.get_json(f"changes/{enc}/detail")
    assert isinstance(detail_after, dict)
    assert not detail_after.get("topic"), f"expected no topic after clearing, got {detail_after.get('topic')!r}"
