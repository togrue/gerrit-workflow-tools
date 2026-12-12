# Diff the local commit against the patchset CI checked

| | |
|--|--|
| **Status** | Partial: the service diffs any patchset against the local commit, and core pairs a local commit with the patchset whose CI it shows; nothing offers that comparison |
| **Today** | [spec/commands/serve.md](../../spec/commands/serve.md) (`GET /diff`), [flows.md § Rework flow](../../flows.md) |

A diff of the local commit against the patchset CI ran on, so you see what changed since the
failing build.

What exists:

- `GET /diff?since=<n>&local=<sha>` compares any patchset with the local commit
  (`server/_diff_views.py`), and the Change view's *From* picker can choose any patchset by hand.
- Core already pairs a commit ahead of Gerrit with the patchset whose CI it shows:
  `LogCommit.ci_patchset` (`core/stack/change_status.py`, Gerrit's current patchset), which
  `core/ci/service.py` uses to map that patchset's findings onto the local lines.

Missing: a one-step way to it. The *Gerrit vs. local* mode compares Gerrit's *current* patchset
(`since=current`), which is not always the one CI ran on, and `ger show`/`ger ci` have no
such diff.
