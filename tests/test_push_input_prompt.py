"""Tests for push-options prompt history and navigation helpers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from gerrit_workflow_tools.cli.push import _input_prompt as pip, options_history as hist
from gerrit_workflow_tools.cli.push._input_line import apply_session_strategy, format_canonical, parse
from gerrit_workflow_tools.core.gerrit.paths import push_options_history_path


WEB = "https://gerrit.example.com"
PROJECT_A = "group/repo-a"
PROJECT_B = "group/repo-b"


@pytest.fixture
def history_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    return tmp_path


def test_load_push_options_history_empty(history_cache: Path) -> None:
    assert hist.load_push_options_history(web_base=WEB, project=PROJECT_A) == []


def test_load_push_options_history_missing_identity_is_empty(history_cache: Path) -> None:
    assert hist.load_push_options_history(web_base=None, project=PROJECT_A) == []
    assert hist.load_push_options_history(web_base=WEB, project=None) == []


def test_prepend_skips_when_identity_missing(history_cache: Path) -> None:
    hist.prepend_push_options_history("r=alice", web_base=None, project=PROJECT_A)
    hist.prepend_push_options_history("r=alice", web_base=WEB, project=None)
    assert list(history_cache.rglob("*.txt")) == []


def test_prepend_push_options_history_dedupes(history_cache: Path) -> None:
    hist.prepend_push_options_history("r=alice", web_base=WEB, project=PROJECT_A)
    hist.prepend_push_options_history("r=bob", web_base=WEB, project=PROJECT_A)
    hist.prepend_push_options_history("r=alice", web_base=WEB, project=PROJECT_A)
    assert hist.load_push_options_history(web_base=WEB, project=PROJECT_A) == ["r=alice", "r=bob"]


def test_prepend_push_options_history_caps(history_cache: Path) -> None:
    for i in range(25):
        hist.prepend_push_options_history(f"r=user{i}", web_base=WEB, project=PROJECT_A)
    loaded = hist.load_push_options_history(web_base=WEB, project=PROJECT_A)
    assert len(loaded) == 20
    assert loaded[0] == "r=user24"


def test_history_is_scoped_per_project(history_cache: Path) -> None:
    hist.prepend_push_options_history("r=alice", web_base=WEB, project=PROJECT_A)
    hist.prepend_push_options_history("r=bob", web_base=WEB, project=PROJECT_B)
    assert hist.load_push_options_history(web_base=WEB, project=PROJECT_A) == ["r=alice"]
    assert hist.load_push_options_history(web_base=WEB, project=PROJECT_B) == ["r=bob"]


def test_history_path_uses_xdg_and_host(history_cache: Path) -> None:
    path = push_options_history_path(WEB, PROJECT_A)
    assert path == history_cache / "ger" / "gerrit.example.com" / "push_options_history" / "group_repo-a.txt"


def test_prepend_strips_strategy_from_history(history_cache: Path) -> None:
    hist.prepend_push_options_history("r=alice topic=t wip lazy", web_base=WEB, project=PROJECT_A)
    assert hist.load_push_options_history(web_base=WEB, project=PROJECT_A) == ["r=alice topic=t wip"]


def test_prepend_dedupes_after_stripping_strategy(history_cache: Path) -> None:
    hist.prepend_push_options_history("r=alice", web_base=WEB, project=PROJECT_A)
    hist.prepend_push_options_history("r=alice lazy", web_base=WEB, project=PROJECT_A)
    assert hist.load_push_options_history(web_base=WEB, project=PROJECT_A) == ["r=alice"]


def test_apply_session_strategy_merges_non_default() -> None:
    assert apply_session_strategy("r=alice topic=t", "lazy") == "r=alice topic=t lazy"
    assert apply_session_strategy("r=alice", "overwrite") == "r=alice overwrite"
    assert apply_session_strategy("r=alice", "push") == "r=alice"
    assert apply_session_strategy("r=alice", None) == "r=alice"


def test_format_canonical_can_omit_strategy() -> None:
    state = parse("r=alice lazy").state
    assert format_canonical(state) == "r=alice lazy"
    assert format_canonical(state, include_strategy=False) == "r=alice"


def test_history_cursor_up_walks_back_and_down_returns_to_the_typed_line() -> None:
    cursor = hist.HistoryCursor(["r=new", "r=old"])
    assert cursor.up("") == "r=new"
    assert cursor.up("r=new") == "r=old"
    assert cursor.up("r=old") == "r=old"  # past the oldest: stays
    assert cursor.down("r=old") == "r=new"
    assert cursor.down("r=new") == ""
    assert cursor.down("") == ""


def test_history_cursor_keeps_the_line_typed_before_recall() -> None:
    cursor = hist.HistoryCursor(["r=new"])
    assert cursor.up("topic=x") == "r=new"
    assert cursor.down("r=new") == "topic=x"


def test_history_cursor_edited_entry_becomes_the_current_line() -> None:
    cursor = hist.HistoryCursor(["r=new", "r=old"])
    assert cursor.up("") == "r=new"
    assert cursor.up("r=new,dave") == "r=new"  # edit is the current line: Up restarts at the newest entry
    assert cursor.down("r=new") == "r=new,dave"


def test_history_cursor_without_entries_changes_nothing() -> None:
    cursor = hist.HistoryCursor([])
    assert cursor.up("abc") == "abc"
    assert cursor.down("abc") == "abc"


def test_should_navigate_with_the_cursor_anywhere_in_the_line() -> None:
    buffer = MagicMock()
    buffer.complete_state = None
    buffer.document.is_cursor_at_the_end = False
    assert pip.should_navigate_push_options_history(buffer) is True


def test_should_navigate_false_when_completions_active() -> None:
    buffer = MagicMock()
    buffer.complete_state = MagicMock(completions=["one", "two"])
    buffer.document.is_cursor_at_the_end = True
    assert pip.should_navigate_push_options_history(buffer) is False


def test_should_navigate_true_at_end_without_completions() -> None:
    buffer = MagicMock()
    buffer.complete_state = None
    buffer.document.is_cursor_at_the_end = True
    assert pip.should_navigate_push_options_history(buffer) is True


def test_should_navigate_true_when_complete_state_empty() -> None:
    buffer = MagicMock()
    buffer.complete_state = MagicMock(completions=[])
    buffer.document.is_cursor_at_the_end = True
    assert pip.should_navigate_push_options_history(buffer) is True


def test_a_starting_line_ends_in_a_space_so_typing_starts_a_new_word(
    history_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-filled `publish-drafts` and a typed `y` became the reviewer `publish-draftsy`."""
    seen: list[str] = []

    class _Session:
        def __init__(self, **_kw: object) -> None:
            self.default_buffer = MagicMock(text="")

        def prompt(self, *, default: str) -> str:
            seen.append(default)
            return default + "y"

    monkeypatch.setattr(pip, "PromptSession", _Session)
    from gerrit_workflow_tools.core.config.settings import Settings

    res = pip.prompt_push_options_line(default="publish-drafts", settings=Settings.from_map({}))
    empty = pip.prompt_push_options_line(default="", settings=Settings.from_map({}))

    assert seen == ["publish-drafts ", ""]
    assert res.state.publish_drafts and res.state.answer == "push" and not res.state.reviewers
    assert empty.state.answer == "push"


def test_a_short_terminal_gets_the_bare_prompt_and_is_told_where_the_preview_is() -> None:
    """State 19 of the outside-the-happy-path run: a panel 2 rows high showed only "Window too small..."."""
    full = pip.prompt_room(24)
    assert (full.menu, full.toolbar, full.note) == (8, True, None)
    short = pip.prompt_room(2)
    assert (short.menu, short.toolbar) == (0, False)
    note = "too low to show what is pushed: make it taller and Enter pushes; Ctrl-C cancels)"
    assert short.note == f"(the terminal is 2 rows high, {note}"
    assert pip.prompt_room(1).note == f"(the terminal is 1 row high, {note}"
    # Enter pushes only once the preview is on screen (state 19: a 2-row panel showed only the line).
    assert not pip.preview_fits(2) and pip.preview_fits(12)


def test_enter_does_not_push_while_the_terminal_is_too_low_to_show_the_preview(
    history_cache: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """State 19: in a 2-row panel only the options line was on screen, and Enter would have pushed unseen."""
    import threading
    import time

    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.data_structures import Size
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from gerrit_workflow_tools.core.config.settings import Settings

    rows = [2]
    told: list[tuple[str, str]] = []
    monkeypatch.setattr(pip, "record_outcome", lambda _cwd, command, text, **_kw: told.append((command, text)))

    class Sized(DummyOutput):
        def get_size(self) -> Size:
            return Size(rows=rows[0], columns=80)

    monkeypatch.setattr(pip.shutil, "get_terminal_size", lambda _fallback=None: __import__("os").terminal_size((80, 2)))
    with create_pipe_input() as keys, create_app_session(input=keys, output=Sized()):

        def press() -> None:
            keys.send_text("\r")  # too low: Enter waits
            time.sleep(0.3)
            rows[0] = 24  # the panel made taller
            keys.send_text("\r")

        threading.Thread(target=press, daemon=True).start()
        res = pip.prompt_push_options_line(default="", settings=Settings.from_map({}), cwd=Path("."))
    assert told == [("push", pip.PUSH_WAITS)], "an editor that started it is told, and makes the terminal taller"
    assert res.valid_for_apply and res.state.answer is None, "the empty line, accepted once the panel was taller"
    assert capsys.readouterr().err.count("too low to show what is pushed") == 2, "said before, and at the refused Enter"
