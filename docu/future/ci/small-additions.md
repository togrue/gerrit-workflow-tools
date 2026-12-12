# Smaller CI additions

| | |
|--|--|
| **Status** | Not started |
| **Today** | [spec/ci-content.md](../../spec/ci-content.md), [spec/commands/ci.md](../../spec/commands/ci.md) |

## Project-keyed provider matching

CI content providers match by URL host or pattern. Revisit project-keyed matching if the same
host needs different *fetch* behaviour per project. Parse diversity stays with finders, not
project keys.

## `ger ci --full -o path`

Write the raw log to a file instead of stdout.
