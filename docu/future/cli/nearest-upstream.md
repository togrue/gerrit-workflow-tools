# Reading commands without an upstream

| | |
|--|--|
| **Status** | Not started |
| **Today** | [SPEC.md § A missing upstream](../../SPEC.md#a-missing-upstream) |

On a terminal a command asks once per branch, with the upstream it would suggest filled in.
Without a terminal, and under `--json`, `--ai` or `--dry-run`, it exits non-zero and names the
`git branch --set-upstream-to` line.

Decided 2026-12-25: only the refusal changes. Where nothing can be asked, commands that only read
(`ger log`, `ger show`) use that suggestion and say so in one line on stderr. On a terminal ger
keeps asking once per branch, and commands that write still need the upstream set.

**It has to be quick** (owner, 2026-12-25), as it would run on every command until an upstream is
set. The branch's reflog answers in one git call. The nearest-branch search
(`infer_nearest_remote_tracking_branch` in `core/git/upstream.py`) took 60 ms over 1,600 remote
branches in a repository of 1,400 commits; measure it on a large one first.
