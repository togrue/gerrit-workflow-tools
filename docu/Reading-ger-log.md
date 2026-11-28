# Reading `ger log` output

User guide for the default text output of `ger log`. For flags, JSON schema, and exit codes, see the command spec: [spec/commands/log.md](spec/commands/log.md).

---

## What `ger log` shows

One line per **local commit** in your stack (default range: `branch@{upstream}..branch`). Each line compares that commit to its Gerrit change: patchset alignment, CI, code review votes, and unresolved comments.

At the bottom, a **summary** line counts ready commits and outstanding issues.

When the **ready boundary** falls inside the stack, a plain line marks it, readable without
colour (piped output, `NO_COLOR`):

```text
---- ready boundary: `ger push` sends the commits above ----
```

The commit right below it is the one `ger push` stops at.

Exit code **1** means at least one commit still needs your attention; **0** means the stack looks clean from `ger`'s perspective.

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
I3f9a1c  p v+1 cr+2 com # Add widget API            # submittable
I8b0e4d  n v+1 cr0      # Fix edge case in parser   # ahead of gerrit
I51c7f0  p v-1 cr+1 com # Handle timeout            # build failed
9c2d4e1  -              # No footer here            # missing Change-Id
```

When the terminal supports OSC 8 hyperlinks (`--hyperlinks auto`, or `--hyperlinks always`), a clickable `Open in gerrit` appears at the end of the primary line. The label is short enough to keep on by default. Without hyperlinks, the raw address appears only with `--url` or `ger.logShowUrl`. JSON still includes the full `gerrit_url`. Use `--hyperlinks never` to keep a copyable URL (with `--url`) or to omit the link.

With `--show-change-id` (or `-vv`), the full Change-Id appears on an indented continuation line below the commit — never truncated, and never on the primary line.

---

## Status columns

### Patchset (`p`, `n`, `o`, `-`, …)

Single letter: is this local commit aligned with Gerrit?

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
| `~` | **Unknown** — Gerrit could not be asked (unreachable, credentials rejected); the last stderr line says why | Fix the connection or credentials (`ger setup`), then rerun |

When a commit is **not pushed** (`-`), Verified / Code-Review / comment columns are blank — there is nothing on Gerrit to show. A commit marked `n` shows `v?` and `cr?`: the votes on Gerrit belong to the previous patch set, so they say nothing about this commit yet.

Definitions: [CONTEXT.md § The Gerrit side](../CONTEXT.md#the-gerrit-side).

### Verified (`v+1`, `v-1`, `v0`, `v?`)

Aggregated **Verified** label vote on the current patch set.

| Token | Meaning |
|-------|---------|
| `v+1` | Verified +1 (CI/build passed) |
| `v-1` | Verified −1 (CI/build failed) |
| `v0` | Verified 0 (neutral / no +1 yet) |
| `v?` | Unknown or not applicable |

With `-v` / `--verbose`, CI pipeline names appear on indented `CI:` lines below the commit. Failed pipelines are red, successful ones green. When the repo provides a **CI strategy** under `.ger/ci/` (see [Configuration.md](Configuration.md#domains)), pipeline names become clickable links on one line when hyperlinks are on; otherwise each pipeline is shown as `label url` on its own line.

### Code-Review (`cr+2`, `cr+1`, `cr0`, `cr-1`, `cr-2`, `cr?`)

Aggregated **Code-Review** label vote.

| Token | Meaning |
|-------|---------|
| `cr+2` | Approved (+2) |
| `cr+1` | Looks good (+1) |
| `cr0` | No score / 0 |
| `cr-1` / `cr-2` | Negative review |
| `cr?` | Unknown |

### Comments (`com` or blank)

| Token | Meaning |
|-------|---------|
| `com` | At least one **unresolved** review comment thread |
| (blank) | No unresolved comments |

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
| `not-pushed` | Commit not on Gerrit yet |
| `Gerrit state unknown` | Gerrit could not be asked; JSON reason `gerrit-unknown`. `ger log` exits `5` |
| `build failed` | Verified −1 or named CI failure |
| `N unresolved comment(s)` | Open review threads |
| `no reviewers` | Change has no reviewers assigned |
| `ahead of gerrit` | Local commit is newer than Gerrit's current patch set |
| `diverged: Gerrit has a patchset you never had` | Ahead of Gerrit, but Gerrit's current patch set was uploaded from elsewhere (a web edit, another checkout) and is not in your history; JSON reason `diverged`. `ger push` refuses to replace it; `ger checkout <change> --update` merges it into your commit |
| `outdated patchset` | Gerrit has a newer patch set than this commit |
| `review issues` | A negative Code-Review vote |
| `chain blocked` | An earlier commit in the stack keeps this one from being submitted |
| `WIP` | Change is work-in-progress on Gerrit; JSON reason `wip`. Replaces `no-reviewers` and `awaiting-review`. `ger push --ready` marks the changes ready again; the summary line counts them and says so |
| `private` | Change is private on Gerrit. Information only, not an attention reason |
| `submittable` | Gerrit reports submittable and no blocking issues above |
| `abandoned` | Change abandoned on Gerrit |
| `merged drift` / `merged (equiv. unknown)` | Merged-state mismatch (see patchset tokens) |

These correspond to `attention_reasons` in `--json` output (e.g. `missing-change-id`, `ci-failed`, `awaiting-review`, `unresolved-comments`). The JSON field is authoritative for automation; the text hints are a human-readable subset.

---

## Subject highlighting

When color is enabled, commit subjects may be highlighted:

- **Stop pattern** (`ger.stopPattern`) — marks the ready-boundary tail (commits excluded from default push)
- **Warning pattern** (`ger.warningPattern`) — flags WIP-like or single-word subjects

Abandoned changes show a struck-through subject.

Configure patterns in [Configuration.md](Configuration.md).

---

## Summary line

```text
summary: ready 2/6 · CI 1 · comments 1 · on-gerrit 4
```

| Part | Meaning |
|------|---------|
| `ready N/M` | **N** commits sit below the ready boundary, the ones `ger push` would send; **M** is total commits in range |
| `CI` | Count of commits with failed Verified / CI |
| `comments` | Count of commits with unresolved comments |
| `on-gerrit` | Count of commits that exist on Gerrit |
| `WIP` | Count of work-in-progress changes; a `next:` line below says ``ready them with `ger push --ready` `` |

Only non-zero categories after `ready` are shown.

---

## Verbose mode (`-v` / `-vv`)

The primary line is default `ger log`'s with **every** attention hint instead of the most important one. Verbosity also adds indented continuation lines:

- `-v`: `CI:` row listing all CI pipelines (failed in red, successful in green), and a `Reviewers:` row naming who is on the change (`alice, bob (cc: carol)`)
- `-vv`: the `-v` rows plus full `Change-Id:` line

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
- [spec/commands/push.md](spec/commands/push.md) — pushing the ready prefix
- [spec/commands/edit.md](spec/commands/edit.md) — jump to first commit needing attention (`--first-attention-commit`)
