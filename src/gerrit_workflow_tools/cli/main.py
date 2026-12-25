"""Unified CLI entry: ``ger <command>`` dispatches to the workflow tool CLIs."""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING

from gerrit_workflow_tools.render.style import ensure_utf8_stdio


if TYPE_CHECKING:
    from gerrit_workflow_tools.core.gerrit.rest import GerritRest


_Handler = Callable[..., int]

# Lazy import paths: only the invoked command module is loaded.
_COMMANDS: dict[str, tuple[str, str]] = {
    "bash-completion": (
        "Print or install bash tab-completion for ger.",
        "gerrit_workflow_tools.cli.commands.bash_completion:main",
    ),
    "ci": (
        "Fetch the CI logs behind failed CI links and list why CI failed.",
        "gerrit_workflow_tools.cli.commands.ci:main",
    ),
    "cache": ("Inspect or clear the local Gerrit API cache.", "gerrit_workflow_tools.cli.commands.cache:main"),
    "checkout": (
        "Check a change out on a branch tracking its target branch, or update its local version.",
        "gerrit_workflow_tools.cli.commands.checkout:main",
    ),
    "comment": (
        "Start a comment chain on a line or range of a change, as a draft.",
        "gerrit_workflow_tools.cli.commands.comment:main",
    ),
    "config": (
        "Edit ger settings in your git editor, as a key=value file grouped by command.",
        "gerrit_workflow_tools.cli.commands.config:main",
    ),
    "change-id": (
        "Print or validate Change-Ids for commits or ranges.",
        "gerrit_workflow_tools.cli.commands.change_id:main",
    ),
    "edit": (
        "Interactive rebase: edit, reword, or drop a stack commit.",
        "gerrit_workflow_tools.cli.commands.edit:main",
    ),
    "reword": (
        "Reword a stack commit, no rebase (-m / -F, or your editor); or edit or drop it.",
        "gerrit_workflow_tools.cli.commands.edit:main_reword",
    ),
    "fetch-api": (
        "GET a Gerrit REST path with configured user and token.",
        "gerrit_workflow_tools.cli.commands.fetch_api:main",
    ),
    "fix": ("Create a git fixup commit for a ref or Gerrit change.", "gerrit_workflow_tools.cli.commands.fix:main"),
    "inbox": (
        "Open review chains: waiting on your review, and your own (outgoing). Current project; --all for every.",
        "gerrit_workflow_tools.cli.commands.inbox:main",
    ),
    "log": (
        "Overview of the local stack vs Gerrit (CI, votes, comments).",
        "gerrit_workflow_tools.cli.commands.log:main",
    ),
    "push": (
        "Push the local stack up to its ready boundary, or all of it, to Gerrit.",
        "gerrit_workflow_tools.cli.commands.push:main",
    ),
    "rebase": ("Interactive rebase with Gerrit status annotations.", "gerrit_workflow_tools.cli.commands.rebase:main"),
    "reply": (
        "Answer a comment chain with a draft reply (published with ger push).",
        "gerrit_workflow_tools.cli.commands.reply:main",
    ),
    "review": (
        "Check a change out to review it (diff staged), walk its chain, vote.",
        "gerrit_workflow_tools.cli.commands.review:main",
    ),
    "resolve": (
        "Resolve a changeish to a local commit and/or Gerrit change.",
        "gerrit_workflow_tools.cli.commands.resolve:main",
    ),
    "serve": (
        "Serve review state as JSON over local HTTP, for editor integrations.",
        "gerrit_workflow_tools.cli.commands.serve:main",
    ),
    "setup": (
        "Interactively configure ger.webUrl, user, and token in git config.",
        "gerrit_workflow_tools.cli.commands.setup:main",
    ),
    "undo": (
        "Take back the last rewrite of the stack (reorder, rebase, edit, reword, drop); again: the one before.",
        "gerrit_workflow_tools.cli.commands.undo:main",
    ),
    "oplog": (
        "List the rewrites ger made on this branch, newest first: what ger undo takes back.",
        "gerrit_workflow_tools.cli.commands.undo:main_oplog",
    ),
    "vscode": (
        "Install the VS Code extension that came with this ger.",
        "gerrit_workflow_tools.cli.commands.vscode:main",
    ),
    "sha": ("Resolve a Change-Id to a commit SHA.", "gerrit_workflow_tools.cli.commands.sha:main"),
    "show": ("One commit vs Gerrit (status and unresolved comments).", "gerrit_workflow_tools.cli.commands.show:main"),
}

# Alternate spellings; not listed in ``ger --help``.
_ALIASES: dict[str, str] = {
    "changeid": "change-id",
}

# The sections of `ger --help`: daily work first, one-time setup and scripting after it.
# Each entry is a group of commands sharing one line (and one handler); the first names the description.
# Every command in _COMMANDS appears in exactly one group.
_SECTIONS: tuple[tuple[str, tuple[tuple[str, ...], ...]], ...] = (
    (
        "daily commands",
        (
            ("log",),
            ("show",),
            ("edit", "reword"),
            ("fix",),
            ("inbox",),
            ("push",),
            ("rebase",),
            ("undo", "oplog"),
            ("reply",),
            ("review",),
            ("checkout",),
            ("comment",),
            ("ci",),
        ),
    ),
    ("setup", (("setup",), ("config",), ("vscode",), ("bash-completion",))),
    (
        "scripting and agents",
        (("resolve",), ("sha",), ("change-id",), ("fetch-api",), ("serve",), ("cache",)),
    ),
)

_HANDLER_CACHE: dict[str, _Handler] = {}


def run_show(argv: list[str] | None = None, *, gerrit: GerritRest | None = None) -> int:
    """Run ``ger show`` for another command, passing the same Gerrit seam through."""
    return _load_handler(_COMMANDS["show"][1])(argv, gerrit=gerrit)


def _load_handler(import_path: str) -> _Handler:
    module_name, _, attr = import_path.partition(":")
    handler: _Handler = getattr(importlib.import_module(module_name), attr)
    return handler


def _usage() -> str:
    lines = [
        "usage: ger <command> [options]",
        "",
        "Gerrit workflow tools for stacked reviews.",
    ]
    width = max(len(", ".join(group)) for _title, groups in _SECTIONS for group in groups)
    for title, groups in _SECTIONS:
        lines.extend(["", f"{title}:"])
        for group in groups:
            lines.append(f"  {', '.join(group):{width}} {_COMMANDS[group[0]][0]}")
    lines.extend(["", "common tasks:", *(f"  {task:38} {how}" for task, how in _TASKS)])
    lines.extend(
        [
            "",
            "Without a terminal, commands that ask (push, checkout, reply --publish, review --vote) take -y,",
            "or set GER_ASSUME_YES=1 once. Commands that report state (log, show, inbox, resolve, ...) take --json,",
            "and with it --ai: compact text for agents. Run ger <command> --help for its options; ger --version.",
        ]
    )
    return "\n".join(lines)


# The job to command index of `ger --help`: what someone who knows Gerrit but not ger looks for.
_TASKS = (
    ("state of my stack, what blocks it", "ger log  |  ger show [REV] (votes, comments; --ai for agents)"),
    ("upload my stack", "ger push -y  (--wip-from REV: only the top WIP)"),
    ("change an older commit of the stack", "edit the files, ger fix REV -a, ger rebase --autosquash"),
    ("bottom merged / target moved on", "ger rebase --onto-remote --drop-merged-equivalent"),
    ("take back a rewrite of the stack", "ger undo  (ger oplog lists them)"),
    ("take over newer patchsets from Gerrit", "ger checkout CHANGE --update (merges a local amend)"),
    ("answer a comment", "ger reply PATH:LINE -m TEXT | --done; sent by ger push or ger reply --publish"),
    ("post a note or vote", "ger reply --publish CHANGE --keep-drafts -m TEXT [--vote CR+1]"),
    (
        "publish your drafts",
        "ger reply --publish [CHANGE] [--only ID]  (or with the push: ger push --publish-comments)",
    ),
    ("review someone else's change", "ger inbox  |  ger review CHANGE  |  ger comment PATH:LINE -m TEXT"),
    ("why did CI fail", "ger ci [REV]"),
)

# Words people (and agents) try that are not commands, and the command that does the job.
_SYNONYMS = {
    "status": "log",
    "st": "log",
    "list": "inbox",
    "incoming": "inbox",
    "changes": "inbox",
    "comments": "show",
    "vote": "review",
    "publish": "reply",
    "upload": "push",
    "amend": "fix",
    "sync": "checkout",
}


def _did_you_mean(cmd: str) -> str:
    import difflib

    if cmd in _SYNONYMS:
        return f"; did you mean {_SYNONYMS[cmd]!r}?"
    close = difflib.get_close_matches(cmd, [*_COMMANDS, *_ALIASES], n=1)
    return f"; did you mean {close[0]!r}?" if close else ""


_UNTRACED = frozenset({"serve", "bash-completion"})
"""Not traced with ``GER_TRACE``: ``ger serve`` traces each request instead, completion must stay fast."""


def main(argv: list[str] | None = None) -> int:
    """CLI entry for ``ger``: dispatch ``ger <command>`` to the matching tool."""
    try:
        # Before any command's argparse: `--help` prints before init_cli_runtime runs.
        ensure_utf8_stdio()
        argv = list(sys.argv[1:] if argv is None else argv)
        refresh = False
        while "--refresh" in argv:
            argv.remove("--refresh")
            refresh = True
        if not argv:
            print(_usage())
            return 2
        if argv[0] in ("-h", "--help"):
            print(_usage())
            return 0
        if argv[0] in ("-V", "--version"):
            from gerrit_workflow_tools import __version__

            print(f"ger {__version__}")
            return 0
        cmd = _ALIASES.get(argv[0], argv[0])
        if cmd not in _COMMANDS:
            print(f"error: unknown command {cmd!r}{_did_you_mean(cmd)}", file=sys.stderr)
            print("Run `ger --help` for a list of commands.", file=sys.stderr)
            return 2  # ExitCode.USAGE; cli_common is not imported here, to keep dispatch light
        if refresh:
            os.environ["GER_CACHE_REFRESH"] = "1"
        _, import_path = _COMMANDS[cmd]
        handler = _HANDLER_CACHE.get(cmd)
        if handler is None:
            handler = _load_handler(import_path)
            _HANDLER_CACHE[cmd] = handler
        trace_file = os.environ.get("GER_TRACE")
        if trace_file and cmd not in _UNTRACED:
            from gerrit_workflow_tools.core.call_trace import run_traced

            return run_traced(trace_file, [cmd, *argv[1:]], lambda: handler(argv[1:]))
        return handler(argv[1:])
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
