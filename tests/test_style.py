"""Tests for OSC 8 hyperlinks and ANSI stripping in ``render.style``."""

from __future__ import annotations

import pytest

from gerrit_workflow_tools.render.style import (
    ANSI_DIM,
    GERRIT_LINK_LABEL,
    color_text,
    format_link,
    init_color_mode,
    init_hyperlink_mode,
    set_color_mode,
    set_hyperlink_mode,
    strip_ansi,
    terminal_supports_hyperlinks,
    visible_len,
)


_HYPERLINK_ENV_KEYS = (
    "WT_SESSION",
    "TERM_PROGRAM",
    "VTE_VERSION",
    "KITTY_WINDOW_ID",
    "ALACRITTY_SOCKET",
    "KONSOLE_VERSION",
    "DOMTERM",
    "TERM",
    "FORCE_HYPERLINK",
    "NO_HYPERLINKS",
)


def _clear_hyperlink_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _HYPERLINK_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({"WT_SESSION": "1"}, True),
        ({"TERM_PROGRAM": "iTerm.app"}, True),
        ({"TERM_PROGRAM": "WezTerm"}, True),
        ({"TERM_PROGRAM": "ghostty"}, True),
        ({"TERM_PROGRAM": "vscode"}, True),
        ({"VTE_VERSION": "5000"}, True),
        ({"VTE_VERSION": "6800"}, True),
        ({"VTE_VERSION": "4999"}, False),
        ({"KITTY_WINDOW_ID": "1"}, True),
        ({"TERM": "xterm-kitty"}, True),
        ({"ALACRITTY_SOCKET": "/tmp/a"}, True),
        ({"TERM": "alacritty"}, True),
        ({"KONSOLE_VERSION": "220400"}, True),
        ({"DOMTERM": "1"}, True),
        ({"TERM": "dumb"}, False),
        ({"TERM": "dumb", "WT_SESSION": "1"}, False),
        ({"TERM": "xterm-256color"}, False),
        ({}, False),
    ],
)
def test_terminal_supports_hyperlinks(environ: dict[str, str], expected: bool) -> None:
    assert terminal_supports_hyperlinks(environ) is expected


def test_format_link_off_returns_raw_url() -> None:
    set_hyperlink_mode(False)
    url = "https://g.example/c/testproj/+/42"
    assert format_link(url) == url


def test_format_link_on_wraps_label() -> None:
    set_hyperlink_mode(True)
    url = "https://g.example/c/testproj/+/42"
    wrapped = format_link(url)
    assert wrapped.startswith(f"\x1b]8;;{url}\x1b\\")
    assert wrapped.endswith("\x1b]8;;\x1b\\")
    assert GERRIT_LINK_LABEL in wrapped
    assert strip_ansi(wrapped) == GERRIT_LINK_LABEL
    assert visible_len(wrapped) == len(GERRIT_LINK_LABEL)


def test_format_link_empty_url() -> None:
    set_hyperlink_mode(True)
    assert format_link("") == ""


def test_format_link_rejects_osc_in_url() -> None:
    set_hyperlink_mode(True)
    url = "https://g.example/c/1\x1b]8;;evil"
    assert format_link(url) == url


def test_visible_len_strips_osc8_and_sgr() -> None:
    set_hyperlink_mode(True)
    set_color_mode(True)
    try:
        url = "https://g.example/c/testproj/+/42"
        text = color_text(format_link(url), ANSI_DIM)
        assert visible_len(text) == len(GERRIT_LINK_LABEL)
        assert "https://" not in strip_ansi(text)
    finally:
        set_color_mode(False)


def test_init_hyperlink_mode_always_and_never(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_hyperlink_env(monkeypatch)
    monkeypatch.setattr("gerrit_workflow_tools.render.style._stdout_is_tty", lambda: False)
    assert init_hyperlink_mode(hyperlinks="always") is True
    assert init_hyperlink_mode(hyperlinks="never") is False


@pytest.mark.parametrize(
    ("env", "tty", "expected"),
    [
        ({"WT_SESSION": "1"}, False, False),
        ({"WT_SESSION": "1"}, True, True),
        ({"TERM": "xterm-256color"}, True, False),
        ({"FORCE_HYPERLINK": "1"}, True, True),
        ({"FORCE_HYPERLINK": "1"}, False, False),
        ({"WT_SESSION": "1", "NO_HYPERLINKS": "1"}, True, False),
        ({"WT_SESSION": "1", "FORCE_HYPERLINK": "0"}, True, False),
    ],
    ids=["non-tty", "tty-capable", "tty-unknown", "force", "force-non-tty", "no-hyperlinks", "force-off"],
)
def test_init_hyperlink_mode_auto(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], tty: bool, expected: bool
) -> None:
    _clear_hyperlink_env(monkeypatch)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("gerrit_workflow_tools.render.style._stdout_is_tty", lambda: tty)
    assert init_hyperlink_mode(hyperlinks="auto") is expected


@pytest.mark.parametrize(
    ("color", "no_color", "expected"),
    [
        ("auto", None, True),
        ("auto", "1", False),
        ("auto", "", True),  # set but empty: no-color.org says it does not count
        ("always", "1", True),
        ("never", None, False),
    ],
)
def test_no_color_turns_auto_off_but_not_always(
    color: str, no_color: str | None, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gerrit_workflow_tools.render.style._stdout_is_tty", lambda: True)
    if no_color is None:
        monkeypatch.delenv("NO_COLOR", raising=False)
    else:
        monkeypatch.setenv("NO_COLOR", no_color)
    try:
        assert init_color_mode(color=color) is expected
        assert (color_text("x", ANSI_DIM) != "x") is expected
    finally:
        set_color_mode(False)
