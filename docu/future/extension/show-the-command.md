# Show the command

| | |
|--|--|
| **Status** | Not started as a rule; a few tooltips and messages name a command (the upstream row names `ger rebase`, the missing-upstream row `ger checkout`) |
| **Today** | [flows.md § Extension command parity](../../flows.md#extension-command-parity) |

Each action's tooltip names the `ger` line it runs, or its command-line equivalent where it
calls the service. It teaches the command line and makes the view trustworthy; Sapling's ISL
does the same. The mapping is [flows.md](../../flows.md)'s parity table, which
`tests/test_parity.py` pins, so the tooltips can come from the same source.
