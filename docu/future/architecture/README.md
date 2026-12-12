# Architecture: one engine, thin shells

The long-term goal, agreed 2026-11-21: one engine with a typed application API, with the
commands, `ger serve`, the editor extension and agents as thin shells over the same operations.

What already holds is in [architecture.md § Two ways into core](../../architecture.md): one
service per checkout, started by its client; commands run in-process and never need a running
service; state lives in git and the Gerrit cache, never in the process
([ADR-0014](../../adr/0014-memos-live-on-the-run.md)).

| Topic | Status | What |
|-------|--------|------|
| [target.md](target.md) | Not started | Operations in core, one generated contract, verdicts in core, shells prompt, capability parity |
| [resolution-block.md](resolution-block.md) | Partial | One `resolution` JSON block on every command that resolves a changeish |
| [service-speed.md](service-speed.md) | Partial | Object-id memos, more reads off the request lock, a "stack changed" event |
| [serve-concurrent-requests.md](serve-concurrent-requests.md) | Partial | Requests side by side in `ger serve`: snapshot reads, a write queue, a deeper Gerrit cache, in steps |
| [shared-host-services.md](shared-host-services.md) | Not started, only when measured | Services of one host share the event stream and listings through the cache database |

The stack-rewrite engine is an architecture move too; it lives with its features in
[stack/rewrite-engine.md](../stack/rewrite-engine.md).
