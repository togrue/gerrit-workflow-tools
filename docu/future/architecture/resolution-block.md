# One `resolution` block on every resolving command

| | |
|--|--|
| **Status** | Partial: `ger show`, `ger fix` and `ger resolve` emit it; `ger log` emits `stack` and a per-commit `resolution_note` |
| **Today** | [change-and-commit-identifiers.md § 5](../../spec/change-and-commit-identifiers.md) |

Every command that resolves a changeish emits the `resolution` block under `--json`. Left:
`ger push`, `ger edit` and `ger checkout`, which have no `--json` yet (`ger checkout` prints the
resolution note as text, `print_resolution_note` in `cli/notes.py`).
