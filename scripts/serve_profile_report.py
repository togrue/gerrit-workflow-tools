#!/usr/bin/env python3
"""Sum up a ``ger serve --profile`` file: where the time and the subprocesses go.

Usage: ``python scripts/serve_profile_report.py PROFILE.jsonl [--top N]``

Prints, per endpoint, how often it was asked and how long it queued and ran, with its git,
Gerrit and CI calls per request; then the git commands and the Gerrit/CI requests that cost
the most in total. A request whose caller left while it queued never ran and is left out.
Commit ids, change numbers and paths are folded, so the same call on another change counts
as the same call.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any


_SHA = re.compile(r"\b[0-9a-f]{7,64}\b")
_CHANGE = re.compile(r"changes/[^/ ?]+")
_NUMBER = re.compile(r"(?<=[/=~ ])\d+\b")


def _fold(kind: str, what: str) -> str:
    """The call with what varies between changes taken out."""
    what = _SHA.sub("<sha>", what)
    if kind != "git":
        what = _CHANGE.sub("changes/<change>", what)
    return _NUMBER.sub("<n>", what)


def _read(path: Path) -> Iterable[dict[str, Any]]:
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            if line.strip():
                yield json.loads(line)


def _pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("profile", type=Path)
    parser.add_argument("--top", type=int, default=25, help="rows per call table (default 25)")
    args = parser.parse_args(argv)

    requests: dict[str, list[dict[str, Any]]] = defaultdict(list)
    calls: dict[tuple[str, str], list[float]] = defaultdict(list)
    background: dict[str, int] = defaultdict(int)
    for line in _read(args.profile):
        if line["ev"] == "req" and not line.get("unlocked") and not line.get("dropped"):
            requests[f"{line['method']} {line['path']}"].append(line)
        elif line["ev"] == "call":
            calls[(line["kind"], _fold(line["kind"], line["what"]))].append(line["ms"])
            if line["req"] is None:
                background[line["kind"]] += 1

    print(
        f"{'endpoint':<40} {'n':>5} {'run p50':>8} {'p90':>7} {'max':>7} {'queued p90':>10} {'git/req':>8} "
        f"{'git ms/req':>10} {'gerrit/req':>10} {'ci/req':>7}"
    )
    for endpoint, lines in sorted(requests.items(), key=lambda item: -sum(r["run_ms"] for r in item[1])):
        run = [r["run_ms"] for r in lines]
        n = len(lines)
        print(
            f"{endpoint:<40} {n:>5} {statistics.median(run):>8.0f} {_pct(run, 0.9):>7.0f} {max(run):>7.0f} "
            f"{_pct([r['queued_ms'] for r in lines], 0.9):>10.0f} {sum(r.get('git', 0) for r in lines) / n:>8.1f} "
            f"{sum(r.get('git_ms', 0) for r in lines) / n:>10.0f} {sum(r.get('gerrit', 0) for r in lines) / n:>10.1f} "
            f"{sum(r.get('ci', 0) for r in lines) / n:>7.1f}"
        )
    for kind in ("git", "gerrit", "ci"):
        rows = sorted(((sum(ms), len(ms), what) for (k, what), ms in calls.items() if k == kind), reverse=True)
        if not rows:
            continue
        print(
            f"\n{kind}: {sum(n for _, n, _ in rows)} calls, {sum(t for t, _, _ in rows):.0f} ms "
            f"({background.get(kind, 0)} outside a request)"
        )
        for total, count, what in rows[: args.top]:
            print(f"  {total:>8.0f} ms {count:>6}x {total / count:>7.1f} ms  {what}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
