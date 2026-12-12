# Reading `ger log` output

User guide for the default text output of `ger log`. For flags, JSON schema, and exit codes, see the command spec: [spec/commands/log.md](spec/commands/log.md).

---

## What `ger log` shows

One line per **local commit** in your stack (default range: `branch@{upstream}..branch`). Each line compares that commit to its Gerrit change: patchset alignment, CI, code review votes, and unresolved comments.

At the bottom, a **summary** line counts what a push would upload and what needs you, then `next:` lines name the command for each state the stack is in.

When the **ready boundary** falls inside the stack, a plain line marks it, readable without
colour (piped output, `NO_COLOR`):

```text
---- ready boundary: `ger push` sends the commits above ----
```

The commit right below it is the one `ger push` stops at.

`ger log` exits **0** whether or not a commit needs your attention: the attention is in the output (`--json` for scripts), not the exit code. A non-zero exit means `ger log` could not do what was asked ([exit codes](spec/exit-codes.md)).

---

## Line layout

```text
<id> <ps> <ver> <cr> <com> # <subject>                    # <attention hint>
```

`<id>` is the start of the commit's Change-Id (`I3f9a1c`). Every command takes it as the commit:
`ger show I3f9a1c`, `ger edit I3f9a1c`. It is the SHA instead for a commit without a Change-Id (or
sharing one), with a `REV_RANGE`, and during a rebase. Both kinds have the same length.

Example (columns spaced for readability; actual output aligns columns across rows):

```text
I3f9a1c  p v+1 cr+2     # Add widget API            # submittable
I8b0e4d  n v?  cr?      # Fix edge case in parser   # ahead of gerrit
I51c7f0  p v-1 cr+1 com # Handle timeout            # build failed
9c2d4e1  -              # No footer here            # missing Change-Id
```

When the terminal supports OSC 8 hyperlinks (`--hyperlinks auto`, or `--hyperlinks always`), a clickable `Open in gerrit` appears at the end of the primary line. The label is short enough to keep on by default. Without hyperlinks, the raw address appears only with `--url` or `ger.logShowUrl`. JSON still includes the full `gerrit_url`. Use `--hyperlinks never` to keep a copyable URL (with `--url`) or to omit the link.

On a terminal, each row fits its width: a subject too long for it is cut with `…` so the row, its `# …` hints included, stays on one line; the `next:` lines below the summary wrap between words, never inside a `` `command` ``. Piped output (`ger log | grep …`) is never cut.

With `--show-change-id` (or `-vv`), the full Change-Id appears on an indented continuation line below the commit — never truncated, and never on the primary line.

---

## Status columns

### Patchset (`p`, `n`, `o`, `-`, …)

Single letter: is this local commit aligned with Gerrit? `ger log --help` lists every token in short.

| Token | Meaning | Typical action |
|-------|---------|----------------|
| `p` | **Active** — local SHA is Gerrit's current patch set | Review feedback applies to this commit |
| `n` | **Newer** — change exists but local commit is ahead of server | `ger push` to upload |
| `o` | **Outdated** — this SHA was uploaded but is no longer current | Rebase/amend and push again |
| `-` | **Absent** — no Gerrit change for this Change-Id | Push to create the change |
| `a` | **Abandoned** on Gerrit | Close or restore the change in Gerrit |
| `m` | **Merged** (same content as merged change) | Often safe to drop or rebase away |
| `!` | **Merged drift** — merged on server but local content diverged | Investigate; may need manual fix |
| `?` | **Merged (equivalence unknown)** | Check Gerrit; rebase if unsure |
| `~` | **Gerrit state unknown** — Gerrit could not be asked (unreachable, credentials rejected); the last stderr line says why | Fix the connection or credentials (`ger setup`), then rerun |

When a commit is **not pushed** (`-`), Verified / Code-Review / comment columns are blank — there is nothing on Gerrit to show. A commit marked `n` shows `v?` and `cr?` when its code changed: the votes on Gerrit belong to the previous patch set, so they say nothing about this commit yet. A commit that is only rebased (the same `git patch-id`) keeps them, because Gerrit usually carries them over.

Definitions: [CONTEXT.md § The Gerrit side](CONTEXT.md#the-gerrit-side).

### Verified (`v+1`, `v-1`, `v0`, `v?`)

Aggregated **Verified** label vote on the current patch set.

| Token | Meaning |
|-------|---------|
| `v+1` | Verified +1 (CI/build passed) |
| `v-1` | Verified −1 (CI/build failed) |
| `v0` | A Verified 0 that Gerrit reports while some vote is not 0 (rare) |
| `v?` | No Verified vote yet on this patch set; on an `n` commit whose code changed, the votes are on the previous patch set |

With `-v` / `--verbose`, failed CI pipelines (and those of the last pushed patch set, dimmed, on a commit whose code changed since) appear on indented `CI:` lines below the commit; `-vv` lists every pipeline, failed ones red, unstable ones yellow, successful ones green. When the repo provides a **CI strategy** under `.ger/ci/` (see [Configuration.md](Configuration.md#domains)), pipeline names become clickable links on one line when hyperlinks are on; otherwise each pipeline is shown as `label url` on its own line.

### Code-Review (`cr+2`, `cr+1`, `cr0`, `cr-1`, `cr-2`, `cr?`)

Aggregated **Code-Review** label vote.

| Token | Meaning |
|-------|---------|
| `cr+2` | Approved (+2) |
| `cr+1` | Looks good (+1) |
| `cr0` | A Code-Review 0 that Gerrit reports while some vote is not 0 (rare) |
| `cr-1` / `cr-2` | Negative review |
| `cr?` | No Code-Review vote yet on this patch set; on an `n` commit whose code changed, the votes are on the previous patch set |

### Comments (`com` or blank)

| Token | Meaning |
|-------|---------|
| `com` | At least one **unresolved** review comment thread |
| (blank) | No unresolved comments |

`com` is yellow while a comment chain waits on you, and dim when every one waits on the other side: your published comment is its last word.

Use `ger show <ref>` for the full comment threads.

---

## Attention hints (trailing `# …`)

Right-aligned annotations summarize what needs action. Omitted when nothing stands out. Only the most
important one is shown: the most severe (`error`, then `warning`, then `pending`), the first of equals as
`ger log` orders them. `-v` shows every one, comma-separated.

| Hint | Meaning |
|------|---------|
| `missing Change-Id` | Commit message has no Change-Id footer; JSON reason `missing-change-id` |
| `invalid Change-Id` | Commit message has a Change-Id footer whose value is not a valid Change-Id (`I` + 40 hex digits); JSON reason `invalid-change-id` |
| `unsquashed fixup commit` | A `fixup!`/`squash!` commit with no Change-Id, the commit `ger push` stops at; squash it with `ger rebase --autosquash`. JSON reason `unsquashed-fixup` |
| `not pushed` | Commit not on Gerrit yet |
| `Gerrit state unknown` | Gerrit could not be asked; JSON reason `gerrit-unknown`. `ger log` exits non-zero |
| `build failed` | Verified −1 or named CI failure |
| `N unresolved comments` | Open review threads where somebody else spoke last: your turn (`1 unresolved comment`). Threads whose last published comment is yours are counted apart: `1 of 2 comments to answer`, the other waits on the reviewer |
| `N drafts to publish` | Open threads where somebody else spoke last and a draft of yours answers them (a reply, or Done): they wait on your push, which publishes the drafts (`ger push`, or `ger reply --publish`). Shown dim beside what is left to answer (`1 of 3 comments to answer, 2 drafts to publish`). JSON reason `drafts-to-publish`, severity `pending`; `ger edit` does not stop here. A commit held back only by them closes the log with `chain waits on your push: 1a2b3c4 has 2 drafts to publish` instead of `chain blocked by …` |
| `N comments wait on the reviewer` | Every open thread ends with your published comment: the reviewer's turn (`on the author` on somebody's change you review). JSON reason `awaiting-reply`, severity `pending`; `ger edit` does not stop here, and the inbox does not count it as needing you |
| `no reviewers` | Change has no reviewers assigned |
| `ahead of gerrit` | Local commit is newer than Gerrit's current patch set |
| `diverged from Gerrit` | Ahead of Gerrit, but Gerrit's current patch set was uploaded from elsewhere (a web edit, another checkout) and is not in your history; JSON reason `diverged`. `ger push` refuses to replace it; `ger checkout <change> --update` merges it into your commit |
| `outdated patchset` | Gerrit has a newer patch set than this commit |
| `review issues` | A negative Code-Review vote |
| `awaiting review` | Only on the commit that blocks the chain: it waits for votes, and the changes above it wait for it. The last line names it: `chain blocked by 1a2b3c4 (awaiting review)`; the rows above do not repeat it. When another reason is why (`build failed`, `review issues`, …), that hint is the one, and `not submittable` when none says |
| `merged` | The change is merged on Gerrit, or the upstream already contains the commit |
| `WIP` | Change is work-in-progress on Gerrit; JSON reason `wip`. Replaces `no-reviewers` and `awaiting-review`. `ger push --ready` marks the changes ready again; the summary line counts them and says so |
| `private` | Change is private on Gerrit. Information only, not an attention reason |
| `submittable` | Gerrit reports submittable and no blocking issues above |
| `abandoned` | Change abandoned on Gerrit |
| `merged drift` / `merged (equiv. unknown)` | Merged-state mismatch (see patchset tokens) |

These correspond to `attention_reasons` in `--json` output (e.g. `missing-change-id`, `ci-failed`, `awaiting-review`, `unresolved-comments`). The JSON field is authoritative for automation; the text hints are a human-readable subset.

---

## Subject highlighting

When color is enabled, commit subjects may be highlighted:

- **Red**: the whole subject of each commit `ger push` holds back (the ready boundary and every commit after it), by the same rules as `ger push` (`ger.stopPattern`, or a ready-boundary registry)
- **Yellow**: the parts of a subject that match `ger.warningPattern` (by default WIP-like words or a single-word subject)

Abandoned changes show a struck-through subject when colour is on; without colour (piped, `NO_COLOR`) the subject is plain, so `grep` still finds it, and the `# abandoned` hint says it.

Configure patterns in [Configuration.md](Configuration.md).

---

## Summary line

```text
summary: 4 on Gerrit · 1 to upload · 2 held back · 1 failed CI · 1 commit with comments
next: 1 commit to upload with `ger push`
chain blocked by 1a2b3c4 (build failed)
```

| Part | Meaning |
|------|---------|
| `on Gerrit` | Open changes on Gerrit (merged and abandoned ones are counted apart) |
| `to upload` | Commits `ger push` would upload: below the ready boundary, and new to Gerrit or ahead of it |
| `held back` | Commits at or above the ready boundary, which `ger push` leaves out |
| `merged` / `abandoned` | Changes Gerrit merged or abandoned |
| `failed CI` | Commits with failed Verified / CI |
| `commits with comments` (`1 commit with comments`) | Commits with unresolved comments waiting on you (the row's hint counts the threads) |
| `with drafts to publish` (`1 commit with drafts to publish`) | Commits with unresolved comments your drafts answer: your push publishes them |
| `awaiting reply` (`1 awaiting reply`) | Commits whose unresolved comments all wait on the other side |
| `WIP` | Work-in-progress changes; a `next:` line says ``ready them with `ger push --ready` `` (`--all --ready` when one sits above the ready boundary) |

Only counts above zero are shown. The `next:` lines below it name the command for each state the stack is in (an abandoned change, commits to upload, the upstream moved on, …), and the last line names the commit that blocks the chain, if one does.

---

## Verbose mode (`-v` / `-vv`)

The primary line is default `ger log`'s with **every** attention hint instead of the most important one. Verbosity also adds indented continuation lines:

- `-v`: a `CI:` row listing the failed CI pipelines (and the last pushed patch set's, dimmed), and a `Reviewers:` row naming who is on the change (`alice, bob (cc: carol)`)
- `-vv`: the `CI:` row lists every pipeline (failed in red, successful in green), plus the full `Change-Id:` line

Use verbose mode when the compact line is not enough context.

---

## JSON output

For scripts and tooling:

```bash
ger log --json
```

Each commit is one JSON object with fields such as `sha`, `patchset_status`, `verified`, `code_review`, `comments_unresolved`, `attention_reasons`, and `gerrit_url`. See [spec/commands/log.md](spec/commands/log.md#json-fields).

For an agent, `ger log --ai` prints the same stack in words, one line per commit and none of the columns above: see [spec/commands/log.md](spec/commands/log.md#output---ai).

---

## See also

- [Getting-Started.md](Getting-Started.md) — first-run setup
- [spec/commands/show.md](spec/commands/show.md) — deep dive on one change
- [spec/commands/push.md](spec/commands/push.md) — pushing the commits below the ready boundary
- [spec/commands/edit.md](spec/commands/edit.md) — jump to first commit needing attention (`--first-attention-commit`)
