"""``ger serve`` keeps one Settings snapshot while no configuration file changed, and only then."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from gerrit_workflow_tools.core.config import settings_reuse
from gerrit_workflow_tools.core.config._listing import ConfigListing, read_config_listing
from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.config.settings_reuse import SettingsReuse
from gerrit_workflow_tools.core.git_run import git
from gerrit_workflow_tools.server.api import PREFIX, GerApi
from tests.change_store import ChangeStore


@pytest.fixture
def config_reads(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The ``git config --list`` reads made meanwhile, by the directory each ran in."""
    seen: list[Path] = []

    def counted(cwd: Path | str | None) -> ConfigListing:
        seen.append(Path(cwd or "."))
        return read_config_listing(cwd)

    monkeypatch.setattr(settings_reuse, "read_config_listing", counted)
    return seen


@pytest.fixture(autouse=True)
def _no_racy_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every file here was just written; the racy window has its own test."""
    monkeypatch.setattr(settings_reuse, "RACY_SECONDS", 0.0)


def _held(reuse: SettingsReuse) -> Settings:
    """The snapshot once it is held. A read that finds files beyond the fixed ones (an include,
    ``HEAD``) only learns them, so a first read is not always the one held."""
    reuse.current()
    held = reuse.current()
    assert reuse.current() is held
    return held


def test_the_snapshot_is_kept_while_no_config_file_changes(stack_repo: Path, config_reads: list[Path]) -> None:
    reuse = SettingsReuse(stack_repo)
    first = reuse.current()
    assert reuse.current() is first
    assert reuse.current() is first
    assert len(config_reads) == 1


def test_a_local_write_is_seen_by_the_next_call(stack_repo: Path, config_reads: list[Path]) -> None:
    reuse = SettingsReuse(stack_repo)
    assert reuse.current().get("ger.stopPattern") is None
    git("config", "ger.stopPattern", "^hold:", cwd=stack_repo)
    assert reuse.current().get("ger.stopPattern") == "^hold:"
    assert len(config_reads) == 2


def test_a_global_write_is_seen_too(stack_repo: Path) -> None:
    reuse = SettingsReuse(stack_repo)
    reuse.current()
    git("config", "--global", "ger.inboxLimit", "7", cwd=stack_repo)
    assert reuse.current().get("ger.inboxLimit") == "7"


def test_a_global_file_that_did_not_exist_is_watched(
    stack_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "no-such-global"
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(missing))
    reuse = SettingsReuse(stack_repo)
    assert reuse.current().get("ger.inboxLimit") is None
    missing.write_text("[ger]\n\tinboxLimit = 9\n", encoding="utf-8")
    assert reuse.current().get("ger.inboxLimit") == "9"


def test_an_included_file_is_watched_before_and_after_it_exists(stack_repo: Path) -> None:
    included = stack_repo.parent / "extra.cfg"
    git("config", "include.path", "../../extra.cfg", cwd=stack_repo)  # relative to .git/config
    reuse = SettingsReuse(stack_repo)
    assert _held(reuse).get("ger.remote") is None
    included.write_text("[ger]\n\tremote = gerrit\n", encoding="utf-8")
    assert reuse.current().get("ger.remote") == "gerrit"
    included.write_text("[ger]\n\tremote = upstream\n", encoding="utf-8")  # in place, as an editor saves
    assert reuse.current().get("ger.remote") == "upstream"


def test_an_on_branch_include_follows_the_checked_out_branch(stack_repo: Path) -> None:
    (stack_repo.parent / "main.cfg").write_text("[ger]\n\tremote = on-main\n", encoding="utf-8")
    git("config", "includeIf.onbranch:main.path", "../../main.cfg", cwd=stack_repo)
    reuse = SettingsReuse(stack_repo)
    assert _held(reuse).get("ger.remote") is None
    git("checkout", "-q", "main", cwd=stack_repo)
    assert reuse.current().get("ger.remote") == "on-main"


def test_a_file_written_within_the_racy_window_is_read_again(
    stack_repo: Path, tmp_path: Path, config_reads: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    system = tmp_path / "system"  # this test's own: the shared stub must keep its stamp
    system.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(system))
    monkeypatch.setattr(settings_reuse, "RACY_SECONDS", 60.0)
    reuse = SettingsReuse(stack_repo)
    reuse.current()
    reuse.current()
    assert len(config_reads) == 2, "the local config was written a moment ago: its stamp may not move"
    old = time.time() - 120
    for path in (stack_repo / ".git" / "config", Path(os.environ["GIT_CONFIG_GLOBAL"]), system):
        os.utime(path, (old, old))
    reuse.current()
    reuse.current()
    assert len(config_reads) == 3


def test_reread_always_reads(stack_repo: Path, config_reads: list[Path]) -> None:
    reuse = SettingsReuse(stack_repo)
    reuse.current()
    reuse.current(reread=True)
    assert len(config_reads) == 2


def test_the_listing_keeps_a_value_with_a_line_break_whole(stack_repo: Path) -> None:
    git("config", "ger.note", "one\ntwo", cwd=stack_repo)
    listing = read_config_listing(stack_repo)
    assert listing.values["ger.note"] == "one\ntwo"
    assert ".git/config" in listing.files
    assert listing.complete


def test_ger_serve_reads_the_configuration_once_across_requests(stack_repo: Path, config_reads: list[Path]) -> None:
    api = GerApi(stack_repo, gerrit=ChangeStore({}))
    for _ in range(3):
        api.handle("GET", f"{PREFIX}/health")
    assert len(config_reads) == 1
    git("config", "ger.project", "other", cwd=stack_repo)
    assert api.handle("GET", f"{PREFIX}/health") is not None
    api.handle("GET", f"{PREFIX}/health", {"refresh": ["1"]})
    assert len(config_reads) == 3, "a write, then refresh=1, each read it again"


def test_a_relative_global_file_is_watched_where_git_reads_it(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Started in a subdirectory, git still reads a relative ``GIT_CONFIG_GLOBAL`` from the top level."""
    sub = stack_repo / "sub"
    sub.mkdir()
    monkeypatch.chdir(sub)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "global.cfg")
    reuse = SettingsReuse(sub)
    assert reuse.current().get("ger.inboxLimit") is None
    (stack_repo / "global.cfg").write_text("[ger]\n\tinboxLimit = 5\n", encoding="utf-8")
    assert reuse.current().get("ger.inboxLimit") == "5"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_an_include_through_a_symlinked_directory_is_watched_where_git_reads_it(
    stack_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``link/../extra`` with ``link`` -> ``dotfiles/git`` is ``dotfiles/extra``, not ``extra`` beside ``link``."""
    real = tmp_path / "dotfiles" / "git"
    real.mkdir(parents=True)
    (real / "global").write_text("[include]\n\tpath = ../extra\n", encoding="utf-8")
    link = tmp_path / "config"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(link / "global"))
    extra = tmp_path / "dotfiles" / "extra"
    extra.write_text("[ger]\n\tremote = one\n", encoding="utf-8")
    reuse = SettingsReuse(stack_repo)
    assert _held(reuse).get("ger.remote") == "one"
    extra.write_text("[ger]\n\tremote = second\n", encoding="utf-8")
    assert reuse.current().get("ger.remote") == "second"
