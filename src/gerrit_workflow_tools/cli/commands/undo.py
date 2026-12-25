"""CLI for ``ger undo`` and ``ger oplog``: take a rewrite of the local stack back, and list them.

Spec: ``docu/spec/commands/undo.md``.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time

from gerrit_workflow_tools.cli.args import (
    add_color_args,
    add_output_format_args,
    add_verbose_and_debug_log_args,
    output_format,
)
from gerrit_workflow_tools.cli.common import ExitCode, init_cli_runtime, run_cli_command
from gerrit_workflow_tools.core.git.run import commit_sha_or_none
from gerrit_workflow_tools.core.review.chain import format_age
from gerrit_workflow_tools.core.rewrite.undo import OperationLog


__all__ = ["main", "main_oplog"]


def _build_parser() -> argparse.ArgumentParser:
    """Build and return the command-line parser for ``ger undo``."""
    p = argparse.ArgumentParser(
        prog="ger undo",
        description="Take back the last rewrite ger made of the checked-out branch's stack: a reorder, fold, "
        "drop, reword, edit or rebase. Again, and it takes back the one before. Uncommitted changes stay; "
        "nothing on Gerrit changes.",
    )
    add_color_args(p)
    add_verbose_and_debug_log_args(p, refresh=False)
    return p


def _build_parser_oplog() -> argparse.ArgumentParser:
    """Build and return the command-line parser for ``ger oplog``."""
    p = argparse.ArgumentParser(
        prog="ger oplog",
        description="List the rewrites ger made of the checked-out branch's stack, newest first; "
        "'*' marks the one ger undo takes back.",
    )
    add_output_format_args(p)
    add_color_args(p)
    add_verbose_and_debug_log_args(p, refresh=False)
    return p


def _undo(argv: list[str] | None) -> int:
    run = init_cli_runtime(_build_parser().parse_args(argv))
    done = OperationLog.read(run.cwd, run.repo.working_branch).undo(run.cwd)
    print(f"undone: {done.what}; {done.branch} is back at {done.old_head[:9]}", file=sys.stderr)
    print(f"to redo it: git reset --keep {done.new_head[:9]}", file=sys.stderr)
    return int(ExitCode.OK)


def _oplog(argv: list[str] | None) -> int:
    args = _build_parser_oplog().parse_args(argv)
    run = init_cli_runtime(args)
    log = OperationLog.read(run.cwd, run.repo.working_branch)
    undoable = log.undoable(commit_sha_or_none(run.cwd, "HEAD"))
    if output_format(args) == "json":
        rows = [{**dataclasses.asdict(op), "undoable": op is undoable} for op in log.operations]
        print(json.dumps({"branch": log.branch, "operations": rows}, indent=2))
        return int(ExitCode.OK)
    if not log.operations:
        print(f"ger has not rewritten {log.branch}")
    now = time.time()
    for op in log.operations:
        mark = "*" if op is undoable else " "
        print(f"{mark} {format_age(int(now - op.when)):>4}  {op.old_head[:9]} → {op.new_head[:9]}  {op.what}")
    return int(ExitCode.OK)


def main(argv: list[str] | None = None) -> int:
    """Run ``ger undo``."""
    return run_cli_command(lambda: _undo(argv))


def main_oplog(argv: list[str] | None = None) -> int:
    """Run ``ger oplog``."""
    return run_cli_command(lambda: _oplog(argv))


if __name__ == "__main__":
    raise SystemExit(main())
