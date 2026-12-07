# Introduced findings in the CLI and in attention

| | |
|--|--|
| **Status** | Partial: computed in core (`introduced_fingerprints` in `core/ci/content.py`), served by `ger serve` (`server/views.py`), used by the agent runbook (`core/attention/agent_runbook.py`) and shown in the extension's Change view (on top, with a flame) |
| **Today** | [spec/ci-content.md](../../spec/ci-content.md), [CONTEXT.md](../../CONTEXT.md) (*introduced findings*) |

Introduced findings are a change's CI findings minus its parent's, by fingerprint. Bring them to
`ger ci` and `ger show`, and use them for richer edit-attention stops. Until then, attention and
`ger edit` stops stay Verified/Checks-based.
