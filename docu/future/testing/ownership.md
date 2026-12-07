# Explicit test-to-module ownership

| | |
|--|--|
| **Status** | Partial: ownership is derived from file names by `scripts/test_redundancy/verdicts.py owners`, with `OWNER_OVERRIDES` correcting it |
| **Today** | [test-redundancy.md](../../test-redundancy.md) |

A full explicit mapping from each test file to the modules it owns would make tier 1 (the
ownership rule) checkable by a tool, and the ownership-aware verdicts exact instead of
heuristic.
