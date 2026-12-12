# `ger assign`: change metadata without a new patchset

| | |
|--|--|
| **Status** | Not started; there is no `ger assign` command |
| **Today** | [spec/commands/push.md](../../spec/commands/push.md): `ger push` sets reviewers, topic, WIP and private on push, and over REST on the changes it pushes that Gerrit already has at that commit. Nothing changes them on changes that get no new patchset |

`ger assign` sets or updates Gerrit metadata on **existing** changes without re-pushing code.
It replaces an earlier standalone `ger move` idea.

Usage: `ger assign [options] <targets>`. Targets are a SHA range, Change-Id(s), or the implicit
current stack. A target accepts one or many changeishes; mutations act on resolved
**triplets**, so each target is unambiguous before any REST write
([change-and-commit-identifiers.md](../../spec/change-and-commit-identifiers.md)).

Capabilities:

- set reviewers (one or more changes);
- set topic;
- set WIP / private;
- move to a different target branch (absorbs the `ger move` recovery workflow).

Implementation notes: share the REST mutation paths with push: reviewers in
`core/reviewers/after_push.py`, topic, WIP and private in `core/push/unchanged.py` (which already
sets them over REST on changes a push leaves unchanged). Reuse stack resolution from
`core/stack/local_stack.py` and change lookup from `GerritService`; document exit codes and
`--dry-run`. When it ships its spec in `spec/commands/` describes it and it gets a row in the
[SPEC.md](../../SPEC.md) command registry.
