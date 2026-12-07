# Mutation tiers

| | |
|--|--|
| **Status** | Not started |
| **Today** | [test-redundancy.md](../../test-redundancy.md) |

## Tier 3: mutation of changed lines

A cheap mutation tier for everyday use: mutate only the lines changed against `dev`, and stop at
the first test that kills each mutant. Expected cost: minutes. It answers "does the suite check
what this change touched?" without the full kill matrix of tier 4.

## Re-check the method-only NO_KILLS tests

The next tier 4 run is the first whose `compile_def` compiles mutants inside methods. It should
re-check the 14 NO_KILLS tests that were left alone because they reach only methods. The
`test_gerrit_unavailable.py` MISPLACED verdict is expected to come back; that test is kept on
purpose, as a test that pins agreement between commands.
