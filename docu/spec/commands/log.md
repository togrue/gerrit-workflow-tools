# `ger log`

| | |
|--|--|
| **Status** | Implemented |
| **Module** | `src/gerrit_workflow_tools/cli/commands/log.py` |
| **Requires** | `ger.webUrl`, credentials |

Compact overview of the local stack vs Gerrit (CI, votes, unresolved comment counts, patchset alignment). Answers: *what needs attention next?*

---

## Usage

```
ger log [options] [REV_RANGE]
```

`REV_RANGE` — optional (e.g. `origin/main..HEAD`). Commits the upstream already contains and Gerrit has no change for count as merged (`m`), not as `not pushed`. Default: `branch@{upstream}..branch` when upstream exists; otherwise error with hint to set upstream (`git branch --set-upstream-to=…`). While a rebase is underway, the default is the **local stack** as the rebase has it so far (see [During a rebase](#during-a-rebase)); an explicit `REV_RANGE` is taken as given. On a TTY, `ger log` asks for a missing upstream (`require_stack_upstream` in `cli/attention.py`; [SPEC § A missing upstream](../../SPEC.md#a-missing-upstream)); with `--json` or `--ai` it never prompts and gives the hint instead.

### Change resolution

`ger log` enriches each local commit against the Gerrit change on the **target branch** (stack context). Changeishes in `REV_RANGE` endpoints use the same shared grammar as other commands; resolution goes through **`core/gerrit/change_resolution.py`**. When a footer Change-Id matches multiple server changes, the resolver narrows to the target branch and reports the pick transparently; a duplicate on another branch is ignored for status and surfaces as a note on stderr. Full rules: [change-and-commit-identifiers.md](../change-and-commit-identifiers.md). With `--json`, output includes a top-level `stack` object (project, target branch, push branch) and per-commit `resolution_note` when narrowing applied ([§5](../change-and-commit-identifiers.md#5-machine-readable-resolution-for-automation)).

---

## Options

| Option | Description |
|--------|-------------|
| `--json` | Machine-readable JSON: one object, with the commits under `commits` ([JSON fields](#json-fields)) |
| `--ai`, `--format {human,ai}` | `ai`: one plain line per commit for a model to read (see [Output (`--ai`)](#output---ai)) |
| `--color WHEN` | `always` \| `auto` \| `never`; `auto` honours `NO_COLOR` ([Configuration.md](../../Configuration.md#colour)) |
| `--hyperlinks WHEN` | `always` \| `auto` \| `never`. When on, text URLs become a clickable `Open in gerrit` (OSC 8) and that compact link is shown by default. JSON always includes the raw `gerrit_url`. |
| `--url`, `--show-url` | Gerrit web URL per line (forced on). Default: on when hyperlinks are on, otherwise `ger.logShowUrl`. |
| `--show-change-id` / `--no-show-change-id` | Show full Change-Id on an indented continuation line (default: `ger.logShowChangeId`; `-vv` shows it too) |
| `-v`, `--verbose` | Add indented `CI:` pipeline lines and a `Reviewers:` line (`alice, bob (cc: carol)`; omitted when Gerrit lists nobody) below each commit, and every attention hint on the primary line instead of only the most important one. Repeat (`-vv`) to also show Change-Id. |
| `--debug-log` | Standard helpers: diagnostics to stderr |
| `--refresh` | Ask Gerrit again instead of serving the cache inside its trust window; same as `ger --refresh log` |
| `--follow-merges` | Follow every parent of a merge commit, not only the first-parent chain (`cli.args.add_follow_merges_args`) |

`ger log --help` ends with examples and a legend of the status columns, generated from where the tokens are defined (`render/status_fmt.py`: `PATCHSET_TOKENS`, `VOTE_LEGEND`, `status_legend`), so the two cannot drift.

---

## Output (text)

An empty stack prints `nothing above origin/main` (the upstream's name), an empty explicit range `no commits in A..B`.

Default: one primary line per commit, optional `# …` detail lines, trailing **summary** line.

**User guide (columns, tokens, examples):** [Reading-ger-log.md](../../Reading-ger-log.md). With hyperlinks on, each line gets a clickable `Open in gerrit` instead of the raw address. `--url` forces the URL column even when hyperlinks are off.

Columns: commit label, patchset token (`p`/`n`/`o`/`-`), Verified, Code-Review, comment marker, subject, attention hint.
The commit label is a **Change-Id prefix** (`I` + hex) that every command resolves back to that commit, when the
default stack is shown outside a rebase; otherwise, and for a commit without a unique valid Change-Id, it is the
SHA. All labels have one length: the longest short SHA, longer when the Change-Ids need it to differ.
Only the most important attention hint is shown (most severe by `REASON_SEVERITY`, the first of equals);
`-v` shows them all. Patchset tokens: [Reading-ger-log.md](../../Reading-ger-log.md#status-columns).

**Summary example:** `summary: 4 on Gerrit · 1 to upload · 2 held back · 1 failed CI · 1 commit with comments`

Each count names what it counts, and only counts above zero are shown: `on Gerrit` (open changes), `to upload` (what `ger push` would upload: commits below the **ready boundary** that Gerrit does not have, or is behind on; `StackOverview.to_upload`), `held back` (at or above the ready boundary), `merged`, `abandoned`, `failed CI`, `commits with comments` (commits, not threads; the row's hint counts the threads) and `WIP`.

Below the summary, dim **next lines** (`StackOverview.next_steps` in core, put into words by `render/stack_log.py` `next_steps`) name the ger command for a state the stack is in, in this order: the upstream moved on after a fetch (`origin/main has 1 new commit; rebase onto it with `ger rebase origin/main``; when a commit would stop that rebase, `; "Refactor parser init" would conflict in a.txt` or `; "Refactor parser init" would become empty: its change is already upstream`; and `; 1 commit is already upstream and will be dropped` for what the rebase leaves out: previewed without touching the worktree, as `GET /stack` serves it), a merged commit (`ger rebase --onto-remote --drop-merged-equivalent`; once the upstream moved on, the one line above names the rebase instead, `ger rebase origin/main --drop-merged-equivalent`, its `argv`), an abandoned change (`1a2b3c4 is abandoned on Gerrit; restore it there or drop the commit (`ger edit --drop 1a2b3c4`)`), a **diverged** change (`ger checkout change:<n> --update`), changes with a newer patchset on Gerrit (`2 commits have a newer patchset on Gerrit: take them with `ger checkout --update``, which updates the whole local stack; `ger checkout change:<n> --update` for the lowest when the commits shown are not the checked-out branch's local stack: a revision range, a rebase underway, a detached HEAD; `next[].shas` lists every outdated commit in the first case, the lowest in the second), commits without a Change-Id, which `ger push` holds back (`2 commits have no Change-Id: add them with `ger change-id --fix``; on the checked-out branch's local stack only, which is what that command fixes), commits to upload (`1 commit to upload with `ger push``), WIP changes on Gerrit (`ger push --ready`, or `ger push --all --ready` when one sits above the ready boundary, where a plain push does not reach), and last the commit that blocks the chain: `chain blocked by 1a2b3c4 (awaiting review)`, or, held back only by comments your drafts answer, `chain waits on your push: 1a2b3c4 has 2 drafts to publish`. One line per state, none when there is nothing to do.

**Chain blocked.** A commit that Gerrit will not submit holds back every change above it. That commit, the first one, carries why on its own row (`# awaiting review`, `# build failed`, `# review issues`, `# 2 unresolved comments`, `# WIP`, `# no reviewers`; `# not submittable` when none of its reasons says), the rows above it do not repeat it, and the last line names it. JSON keeps `chain-blocked` in each blocked commit's `attention_reasons`, and marks the blocker `blocks_chain: true`.

**Terminal width.** When stdout is a terminal, each row is fitted to its width, one column spare (a row ending in the last column wraps in some terminals): the subject is cut with `…` so the row, its hints (and URL) included, fits; hints and URLs keep their aligned columns, and a subject keeps at least 20 characters even if the row then wraps. The summary breaks between its parts and the closing lines wrap at word boundaries (a `` `command` `` is never broken), as every command's `next:` lines do ([SPEC.md](../../SPEC.md#output-formats)). Piped output and `--ai` are never cut.

Subject highlighting uses `ger.stopPattern` / `ger.warningPattern` when color is on.

### During a rebase

While a rebase is stopped, the stack is what it has made so far, then what it has still to do:
the commits on `HEAD` above the upstream as they are now — a replayed or amended commit with its
new id, compared with Gerrit by its Change-Id like any other — then the commit it stopped at
while that is not applied, and the commits still to replay, as they were. A note on stderr says
on which branch, where and why it stopped, and how many commits are shown as they were:

```
note: a rebase is in progress on feature, stopped on a conflict at 1a2b3c4 "Add e.txt" in e.txt; 1 commit still to replay, shown as before.
```

The stop reads `to edit it`, `to edit it, and HEAD has moved on from it: the commits above it were
made at the stop` (a split), `on a conflict … in <paths>`, `with its conflicts resolved, ready for
`ger rebase --continue`` (nothing unmerged any more) or `between commits`; just `stopped` when
that cannot be told. Stopped on a fixup or squash, the stop is named by the commit it folds into:
`stopped on a conflict while folding fixup 9f8e7d6 into 1a2b3c4 "Add e.txt" in e.txt`, and
`ger rebase` says `stopped while folding fixup 9f8e7d6 into 1a2b3c4 Add e.txt (conflict)`. Folding
two fixups one after the other, git commits the first fold with its squash template (`# This is a
combination of 2 commits.`) and cleans it up only at the last: every commit row is read as the
message will be (`stack.squash_cleaned`), so that commit keeps its subject and its Change-Id, and
with them its change. A conflict git rerere resolved from a recorded resolution adds `; git reused
a recorded resolution for e.txt (rerere): check it` ([rebase](rebase.md#going-on-with-a-rebase-underway)). Where `HEAD` is, by git's own state files:

- At an edit stop, `HEAD` is the commit it stopped at, or an amend of it (on the same commit,
  with the same Change-Id, or the same subject without one): that commit is `current`. With
  commits made on top of it, it stays `current` and they are `done`. Reset away (`git reset
  HEAD~`, to split it), it is not shown at all; the commits made in its place are `done`, and no
  commit is `current`.
- A conflict resolved and committed by hand (`git commit` instead of `--continue`) is applied:
  the new commit is `current`, shown once, and the stop reads `to edit it`. It is found by its
  Change-Id, else its subject (git keeps its `# Conflicts:` lines below the footer). Committed
  with another subject and no Change-Id, it is no telling which commit it is: `HEAD` is not where
  git left it, so the stop reads just `stopped`, and the new commit is `done`.
- On a detached HEAD there is no upstream: the stack is the commits above the rebase's `onto`,
  with no Gerrit state (no push branch to find their changes on), and the note says `on a
  detached HEAD`.

The todo is shown one row per commit it replays: a `fixup` or `squash` line is its own row,
counted in `N commits still to replay`. With `--rebase-merges`, the todo's merge lines are not
shown and its commits are drawn on one line.

A rebase git runs through `am` (`git rebase --apply`, `rebase-apply`) keeps no todo: the stack
is then the branch as it was before, and the note says so; it stops only on a conflict, which
the note names as for any other. A `git am` underway is no rebase: `ger log` shows the branch as
it is, with no note.

---

## Output (`--ai`)

[Output formats](../../SPEC.md#output-formats): the same commits, states and next steps as the text view, in words, with no colour, hyperlinks or padding.

```text
stack: testproj, branch main, 6 commits, ger push uploads nothing
1. 63568e8 Refactor parser init — change 100, V+1, CR+2, submittable
2. 10aa08b Extract command routing — change 101, V-1, build failed (unit-tests)
3. 06da828 test! temporary experiment — change 102, V+1, CR+1, 2 unresolved comments
4. f638488 Cleanup after experiment — change 103, ahead of gerrit
5. 4808c06 Wip: cache — not pushed
6. 9692134 No footer here — missing Change-Id
next: 9692134 has no Change-Id: add it with `ger change-id --fix`
chain blocked by 10aa08b (build failed)
```

The first line names the project, the push branch, the commit count and what `ger push` would upload, by line number (`ger push uploads 2: commits 4, 5`; `uploads nothing` when Gerrit already has every commit below the **ready boundary**). Each commit line is numbered oldest first: short SHA, subject, then only the facts that have a value: `change N`, the votes cast (`V+1`, `CR+2`: the text view's tokens), and the text view's trailing hints (`merged` among them), with the failed Checks named after `build failed`. The `next:` lines (`next_steps`) close it.

---

## Attention & exit codes

`0` whether or not a commit requires attention. `0` when the command completed, non-zero when something went wrong ([exit-codes.md](../exit-codes.md)); the non-zero value is not part of the contract.

**Gerrit unreachable or credentials rejected:** the local stack is still printed, but every change's Gerrit state is shown as unknown (patchset `~`, hint `Gerrit state unknown`, JSON `patchset_status: "unknown"` and reason `gerrit-unknown`), never as `not pushed`. One line on stderr says what happened (`gerrit error: Gerrit unreachable at host:port (connection refused)` or `gerrit error: Gerrit at host rejected the credentials (HTTP 401); …`), and it exits non-zero. A batch that fails this way is not retried change by change. Cached state inside the [trust window](../../adr/0001-offline-is-a-trust-window-not-a-gerritrest.md) is still served as valid; once any change needs Gerrit, the whole overlay is unknown.

Attention rules: shared `determine_attention()` in `core/attention/reasons.py` (same family as `ger edit --first-attention-commit`). The trailing hints are a rendering of `attention_reasons`, so a project attention strategy changes both. `ci-failed` means a failed Checks run or `Verified <= -1`.

A commit with no Change-Id footer must include `missing-change-id` in `attention_reasons`, and one whose footer value is not a valid Change-Id `invalid-change-id`, each with a matching attention hint in text output (`missing Change-Id`, `invalid Change-Id`: the words `ger push` and `ger change-id` use for the same commit) (see [Reading-ger-log.md](../../Reading-ger-log.md#attention-hints-trailing--)). Prefer this over only `not pushed` when the root cause is a bad/absent footer — Gerrit overlay cannot identify the change without one. A `fixup!`/`squash!` commit without a footer reports `unsquashed-fixup` instead (hint `unsquashed fixup commit`): the same test, `is_unsquashed_fixup` in `core/stack/fixups.py`, that makes `ger push` stop there.

---

## JSON fields

Top level: `stack`, `rebase` (`null` without a rebase underway; else as `GET /stack` serves it: `branch`, `onto`, `orig_head`, `stop`, `applied`, `current`, `folding_into`, `reused`, `unmerged`, `uncommitted`, `staged`, `as_before`, `actions`, `refused` — [serve.md](serve.md#get-stack)), `upstream` (how far the upstream moved on, and where rebasing onto it would stop: `name`, `behind`, `argv`, `conflict`, `preview`, `reason`, `dropped`, as `GET /stack` serves it; `null` with an explicit `REV_RANGE`, without an upstream and during a rebase), `commits`, `next` (the next steps, oldest state first as the text view lists them: `[{kind, shas, beyond_boundary, reason}]`; `kind` is `upstream-moved` \| `merged` \| `abandoned` \| `diverged` \| `outdated-patchset` \| `missing-change-id` \| `upload` \| `wip` \| `chain-blocked`, `shas` the commits it is about (all of them for `missing-change-id`, `upload` and `wip`, and for `outdated-patchset` when the commits shown are the checked-out branch's local stack; else the first), `beyond_boundary` true for `wip` when one sits above the ready boundary, `reason` the blocker's attention reason for `chain-blocked` (`null` when none says, and for every other kind)). During a detached HEAD's rebase there is no working branch: `stack.target_branch` and `stack.push_branch` are `null`, and every commit's Gerrit state is unknown.

Per commit: `sha`, `summary`, `rebase` (where the rebase underway stands on it: `done` \| `current` \| `todo`, `null` without one or for a commit it does not replay), `pushed`, `patchset_status`, `verified`, `code_review`, `comments_unresolved` (Gerrit's count of unresolved comment chains, whoever's turn), `comments_awaiting_reply` (of those, the chains whose last published comment is yours: they wait on the other side; with none waiting on you the reason is `awaiting-reply`, `pending`, instead of `unresolved-comments`), `comments_drafted` (of those, the chains somebody else spoke last on that a draft of yours answers: they wait on your push; the reason `drafts-to-publish`, `pending`, which the attention walk passes), `comments_total` (every comment chain, resolved or not: the share `comments_unresolved` is of; counted where the comments were read, `0` when Gerrit counts none (or does not say), `null` when there are some, all resolved, that were not read), `comments_to_answer` (what is left: neither waiting on the other side nor drafted; `unresolved-comments` while it is above zero; telling drafted chains apart costs one `has:draft` query among the commented changes, then the drafts of those it names, every run), `ci_failures`, `ci_links`, `ci_pipelines`, `gerrit_url`, `number` (the change number, `null` before the first push), `current_patch_set` (the number of Gerrit's current patchset, `null` before the first push), `last_pushed_votes` (`{verified, code_review}` of the pushed patchset while the commit is `newer` with different code, else `null`; Gerrit may not carry them to the next push. A commit that is only rebased keeps its votes in `verified` and `code_review`), `code_change` (only while `newer`, else `null`: `rebased` when its code is the pushed patchset's by `git patch-id`, which leaves out whitespace and the commit message, so Gerrit usually keeps its votes (whether it does is the project's label rules); `changed` when it is not; `unknown` when that cannot be told here: either side is a merge, a root or an empty commit, or Gerrit's patchset is not in this repository, which shows as diverged), `submittable`, `votes` (`[{label, value, by}]`: every non-zero vote on the current patchset, `by` the voter's name, else username; empty while the commit is `newer` with other code), `reviewers` (`[{name, cc}]`: every account Gerrit lists as reviewer or CC, `cc` true for a CC), `work_in_progress`, `private`, `change_id`, `attention_reasons`, `blocks_chain` (true on the one commit that holds the changes above it back: the chain blocker), `severity` (the most urgent of the reasons: `error` \| `warning` \| `pending` \| `ok`, from `REASON_SEVERITY` in `core/attention/reasons.py`; a reason a project strategy made up is a `warning`), etc. (`patchset_status`: `active` \| `newer` \| `outdated` \| `absent` \| `unknown` \| a merged variant). `attention_reasons` includes `missing-change-id` when the local footer is absent and `invalid-change-id` when it is malformed. `ci_links` is a list of `{label, url, build_url, source, verdict}` (`source`: `checks` \| `message`; `verdict`: `failed` \| `unstable`, an unstable build counts as a failure and the text view names it `(unstable)`) from the project CI registry when present, otherwise from the built-in Jenkins message parser when Verified is −1; otherwise `[]`. `ci_pipelines` lists Checks-plugin rows as `{label, state, url?, verdict?}` when fetched (verbose log / show). `ci_patch_set` is the patchset number those three are about while the commit is `newer` with other code (`last_pushed_votes` is set): its builds are kept for their findings, but raise no `ci-failed` ([while you fix it](../ci-content.md#while-you-fix-it)); `null` otherwise.

---

## Configuration

| Key | Effect |
|-----|--------|
| `ger.logShowUrl` | Force Gerrit URLs in text output even when hyperlinks are off (same as `--url` / `--show-url`). Compact `Open in gerrit` links are already shown by default when OSC 8 hyperlinks are on. |
| `ger.logShowChangeId` | Default for `--show-change-id` |
| `ger.webUrl`, auth | Required for API |
| `ger.stopPattern`, `ger.warningPattern` | Subject highlighting |

Full list: [Configuration.md](../../Configuration.md).

---

## See also

- [Reading-ger-log.md](../../Reading-ger-log.md) — user guide for text output
- [change-and-commit-identifiers.md](../change-and-commit-identifiers.md) — changeish grammar and resolution contract
- [`ger show`](show.md)
- [`ger edit`](edit.md) (`--first-attention-commit`)
- [architecture.md](../../architecture.md)
