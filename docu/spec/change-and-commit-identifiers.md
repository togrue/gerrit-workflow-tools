# Expected behavior: identifying changes & commits

|  |  |
|--|--|
| **Status** | **Implemented** |
| **Audience** | Users, contributors, and AI agents driving `ger` |

This document describes how `ger` **should** behave when the user (or an agent)
points a command at "a change" or "a commit". It is written from the user's
point of view first; implementation notes are secondary. Remaining gaps (e.g.
[`ger assign`](commands/assign.md)) are called out explicitly.

The guiding goals:

1. **One input model.** Anywhere a command takes a target, the user can supply
   *anything that unambiguously identifies a change or a commit* — a git ref, a
   SHA, a Change-Id, a Gerrit change number, a triplet, or a Gerrit URL.
2. **Robust against duplicate Change-Ids.** The same `Change-Id` can legitimately
   exist on multiple branches. This must never break a command or cause it to act
   on the wrong change silently.
3. **Smart, but transparent.** When a bare Change-Id is ambiguous, `ger` guesses
   the change on your configured target branch — and *says so*, with the escape
   hatch to override.
4. **Automatable.** Every resolution is deterministic, inspectable, and available
   as machine-readable JSON, so an AI agent can safely automate stack reworks.

---

## 1. The core concept: a *changeish*

Borrowing git's "commit-ish" idea, `ger` accepts a **changeish**: a single string
that identifies either a local commit, a Gerrit change, or both. Every command
that today says "`REV`", "`REF_OR_CHANGE`", or "Change-Id" accepts the same
grammar.

A changeish resolves to some or all of:

- a **local commit** (SHA in the current repository), and/or
- a **Gerrit change** (a specific `project~branch~Change-Id`, i.e. a concrete
  `ChangeInfo` row on the server).

Not every input yields both. `HEAD~2` is a local commit that may or may not be on
Gerrit; `change:120045` is a Gerrit change that may or may not be checked out
locally. Commands use whichever side they need and report clearly when the other
side is missing (e.g. `ger show change:120045` prints the server view even with
no local commit, exactly as it does today for a Change-Id-only argument).

### 1.1 Identifier kinds

| Kind | Example | Prefix needed? | Identifies |
|------|---------|----------------|------------|
| **Git revision** | `HEAD`, `HEAD~2`, `a1b2c3d`, `feature/x`, `origin/main` | no (default) | local commit |
| **Change-Id** | `I8f3c…` (`I` + 40 hex) | no (self-identifying) | Gerrit change(s) by footer id |
| **Change-Id prefix** | `I8f3c2a1` (`I` + 4 to 39 hex), what `ger log`'s first column shows | no | the local stack commit whose Change-Id starts with it |
| **Triplet** | `myproject~main~I8f3c…` | no (contains `~`) | exactly one Gerrit change |
| **Change number** | `change:120045`, `#120045`; `c120045`, `120045` when no commit has that name | `change:` or `#`; none for `c120045` / `120045` | exactly one Gerrit change |
| **Change ref** | `refs/changes/45/120045/3` | no (namespaced) | one Gerrit patch set |
| **Gerrit URL** | `https://gerrit.example.com/c/myproject/+/120045` | no (has scheme) | one Gerrit change |
| **Raw query** | `q:topic:my-feature status:open` | **yes** — `q:` | Gerrit change(s) via search |

The prefixes exist for exactly one reason: **to stop a Gerrit change number from
being confused with an abbreviated git SHA.** `120045` is a perfectly valid short
SHA *and* a plausible change number. Rather than guess, `ger` treats a bare token
as a **git revision first**, and the change number only when no commit has that name;
an explicit prefix means "this is a Gerrit change number / query" whatever git has.
See [§2.2](#22-disambiguation-rules).

### 1.1.1 How ger prints a change: `c120045`

Every human output `ger` prints names a change as `c120045`: the inbox rows, the resolution
and sibling notes, `ger resolve`, the candidates of an ambiguity error. It is short enough for a
dense row and is accepted back by every command that takes a changeish (`change_label` in
`core/changeish.py` writes it). `--json` keeps the plain number.

### 1.2 Prefix scheme (recommended)

| Prefix | Meaning | Notes |
|--------|---------|-------|
| `change:<n>` | Gerrit change number | Canonical. Mirrors Gerrit's own query language, so it reads naturally and is familiar to AI models trained on Gerrit docs. |
| `cl:<n>` | alias for `change:<n>` | Short form for interactive use ("changelist"). Optional. |
| `#<n>` | alias for `change:<n>` | How Gerrit's UI and many tools print a change. Quote it in a shell: an unquoted `#` starts a comment. |
| `c<n>` (no colon) | `change:<n>` unless a commit has that name | How `ger` prints a change ([§1.1.1](#111-how-ger-prints-a-change-c120045)). |
| `q:<query>` | Raw Gerrit search | Power/agent use. Must resolve to a single change unless the command is inherently multi-result: several matches exit `4` and list each as `cN (triplet, status)`, none exits `3` (`resolution.single_query_match`). |
| `rev:<gitrev>` / `git:<gitrev>` | Force git interpretation | Escape hatch for the rare case where a ref name collides with a prefix or looks like a Change-Id. |

Triplets, Change-Ids, `refs/changes/…`, and URLs are **self-identifying** and need
no prefix — their shape is unambiguous.

> **Design note — the one open decision.** The `:` sigil (`change:`, `q:`) is
> chosen because it is shell-safe (no quoting needed in bash/zsh/PowerShell),
> matches Gerrit's query grammar, and is unambiguous against git revs (git refs
> can't contain `:` in a bare token here). Alternatives considered: `#120045`
> (needs shell quoting), `!120045` (bash history expansion), `@120045` (reads as
> a git reflog-ish token). If a different sigil is preferred, only this table and
> the parser change; the rest of the behavior is unaffected.

---

## 2. Resolution algorithm

Given a changeish string `S` and the current repo/branch context, `ger` resolves
it as follows.

### 2.1 Classify

1. Has an explicit prefix (`change:`, `cl:`, `q:`, `rev:`, `git:`) → that kind, no
   guessing.
2. Starts with a URL scheme (`http://`, `https://`) or is a `refs/changes/…` ref →
   parse out the change number / patch set.
3. Contains `~` → **triplet**.
4. Matches `^[iI][0-9a-fA-F]{40}$` → **Change-Id**.
5. Matches `^[iI][0-9a-fA-F]{4,39}$` → **Change-Id prefix**: the one **local stack** commit whose
   Change-Id starts with it (either case), which then resolves as that commit's git rev would. Two
   such commits are an `ambiguous Change-Id prefix` error; none, and it is a git revision (a ref may
   be called that). Nothing is sent to Gerrit to expand it.
6. Otherwise → **git revision** (default). Resolved with `git rev-parse` semantics.

### 2.2 Disambiguation rules

- A **bare integer** (`120045`) and `c120045` are a **git revision first** wherever the
  argument names a commit first: `ger show`, `ger edit`, `ger reword`, `ger fix`, `ger rebase`,
  `ger push`, `ger resolve`, `ger ci`. When no commit has that name, they name change 120045
  (`Changeish.as_change`, applied once by `change_resolution.commit_or_change`). When a commit
  has that name, the commit wins and a note says how to name the change instead: `note:
  'c120045' is commit 1a2b3c4 here; for the Gerrit change write change:120045`. When neither
  exists, every command says so the same way: `cannot resolve '120045': no commit by that name,
  and Gerrit has no such change` (exit `3`). A revision range (`ger log A..B`) is git's alone
  and keeps the hint `…; did you mean change:120045?`. An `I…` token
  that is not a valid Change-Id gets `…, and no Change-Id either (I plus 40 hex digits)`.
- Where the argument can only ever be a Gerrit change — `ger checkout CHANGEISH`,
  `ger review CHANGEISH` and every `--change` option (`ger comment`, `ger reply`,
  `ger review --vote`) — a bare integer **is** the change number: nobody checks out or
  reviews a commit by an all-digit SHA, and neither is `c<n>`: git is not asked. One
  rule decides it, `changeish.as_change_only`: `gerrit_patchset.resolve_change` applies it to
  the positionals, `cli_args.add_change_option` to every `--change`.
  Every command's help says which of the two its argument is, from one shared wording
  (`cli_args.changeish_help`).
- **Not found reads the same everywhere**: `cannot resolve '<input>': <what is missing>`, with
  exactly these endings, all from `core/changeish.py` (exit `3`):

  | Ending | When |
  |--------|------|
  | `no commit by that name` (+ the `change:` hint for digits) | a git revision names no commit |
  | `Gerrit has no such change` | a change number, triplet, URL or `refs/changes/…` ref: Gerrit answered 404 |
  | `no Gerrit change has that Change-Id` | a Change-Id Gerrit has no change for |
  | `commit <sha> is not in the local stack` | `ger edit` / `reword` / `fix` / `push REV`: the commit exists, outside the stack |
  | `no commit in the local stack has that Change-Id` | the same commands, for a Change-Id or change; also a `ger show A..B` range endpoint that neither the stack nor a local current patchset provides |
  | `no commit has that Change-Id` | `ger sha`, which searches commits rather than the stack |
- A **triplet**, **change number**, **change ref**, and **URL** each identify
  **exactly one** Gerrit change. No ambiguity is possible; if the change does not
  exist, that is a not-found error, not an ambiguity error.
- A **bare Change-Id** may match **zero, one, or many** Gerrit changes. This is the
  hard case, handled in [§3](#3-duplicate-change-ids-the-important-case).

### 2.3 The stack context

Several rules below need to know *which Gerrit change you most likely mean*. That
comes from the **stack context** of the current (or `--branch`) branch:

| Field | Source (in precedence order) |
|-------|------------------------------|
| `project` | `ger.project` → parsed from the `ger.remote` URL |
| `target branch` | `branch.<name>.gerTarget` → upstream ref when its remote is `ger.remote` |
| `push branch` | the branch Gerrit would receive `refs/for/<target>` |

Resolved by `resolve_stack_context()` in `core/gerrit/stack_context.py`
(including `branch.<name>.gerTarget` when set). See
[Configuration.md](../Configuration.md#change-identity-triplet-resolution).

When the stack context cannot be resolved (no project, or no target branch), a
command that *needs* it fails with the same actionable error as `ger push`
("set upstream …" / "configure `ger.project`") — never a silent wrong pick.

---

## 3. Duplicate Change-Ids: the important case

**Problem:** the same `Change-Id: I…` footer can appear on changes targeting
different branches (e.g. a change cherry-picked from `main` to a release branch).
A bare `Change-Id` therefore is **not** a unique Gerrit key. The shared resolver
in `core/gerrit/stack_context.py` selects among matches using stack context.
Stack overlay **batch-fetches** by Change-Id (optionally project-scoped) and keys
the disk cache by triplet / `ChangeInfo.id`, never collapsing multiple matches
silently.

### 3.1 Expected behavior

When a bare Change-Id (typed directly, or read from a local commit's footer)
matches **more than one** open Gerrit change:

1. **Prefer the target branch.** Filter matches to the stack context's target
   branch ([§2.3](#23-the-stack-context)). If **exactly one** remains, select it.
2. **Announce the guess.** Print a one-line, dimmed transparency note to stderr
   (and include it structured in `--json`), e.g.:

   > `note: Change-Id I8f3c… matches 2 changes (branches: main c120045, release-2.1 c119870); using c120045 on 'main' (your push target). Name another by its number (c119870) or triplet.`

   That is the note for a Change-Id the user typed. A Change-Id read from a commit's own
   footer (`ger log`, `ger show HEAD`, `ger resolve HEAD`) goes to the push target as
   anyone expects, so its note only says where else it is:

   > `note: also on release-2.1 as c119870 (same Change-Id)`

   and, when the push target has none yet, `note: not on your push target yet; same
   Change-Id on release-2.1 as c119870` (`resolution.format_resolution_note`, keyed on the
   resolution's kind: `git-rev` for a footer, `change-id` for a typed one).

3. **Still ambiguous?** If more than one match remains *on the target branch*
   (rare — e.g. an abandoned change plus a new one), prefer **open/active** over
   `ABANDONED`/`MERGED`. If that still leaves more than one, **stop and list the
   candidates** (each with its number and triplet) so the next invocation can be
   exact. This is a resolution error (a non-zero exit), not a silent pick:

   > `error: ambiguous Change-Id: matches changes on other branches (not 'main'): c120045 (proj~release-2.1~I8f3c…, NEW), c119870 (proj~release-2.0~I8f3c…, NEW). Name one by its number or triplet`
4. **None on the target branch?** If the Change-Id matches only changes on *other*
   branches:
   - **Read-only overlay** commands (`ger log`, `ger show HEAD`) treat the local
     commit as **`absent`** on the target branch (Gerrit-correct: it hasn't been
     pushed to `refs/for/<target>` yet) and note that the Change-Id exists
     elsewhere.
   - **Explicitly targeted** commands (`ger show I…`) report the change(s) found on
     other branches transparently, and if there is exactly one, use it while noting
     the branch mismatch. If several, list them.

### 3.2 Principles

- **Never overwrite silently.** Two changes with the same Change-Id are two rows,
  cached and displayed independently. The disk cache keys on the **triplet /
  `ChangeInfo.id`**, never on the bare Change-Id.
- **Resolved once, addressed uniquely after.** Once a change is resolved (by a query scoped
  to project and branch), every later request for it (detail, comments, drafts, reviewers,
  checks, messages, review) names it by a unique id, the triplet, Gerrit's `ChangeInfo.id`
  or its number, never by the bare Change-Id: Gerrit answers `/changes/<Change-Id>/…` with
  404 ("Multiple changes found") as soon as the Change-Id is on a second branch. This is
  enforced at the URL seam: `change_path_id` refuses any `{id}` of a `/changes/{id}`
  request that has no `~` and is not all digits, with an internal error and before Gerrit
  is asked (a bug in `ger`, not a Gerrit failure). `ChangeApi` and `CommentApi` accept a bare
  Change-Id from their callers and narrow it once, on entry, to the push branch's triplet
  (`GerritService.cache_key`, spelling a leading `i` as Gerrit's `I`); without a stack
  context that narrowing fails with a resolution error. Reviewer completion on the
  `ger push` options line asks about the push branch's triplet of the pushed tip.
- **The guess is always visible.** Any time `ger` narrows an ambiguous input, it
  tells you what it picked and why, and how to override. Silence is only allowed
  when the input was already unique.
- **The override is always available.** A triplet or `change:` number bypasses all
  heuristics.

---

## 4. Per-command expectations

All commands share the changeish grammar. Command-specific notes:

| Command | Target arg today | Expected changeish behavior |
|---------|------------------|-----------------------------|
| [`ger log`](commands/log.md) | `REV_RANGE` | Enrich each local commit against the change **on the target branch** (triplet-resolved). A duplicate Change-Id on another branch is ignored for status; may surface as a note. |
| [`ger show`](commands/show.md) | `REV` | Full changeish. Resolves local commit + one Gerrit change; applies §3 when the arg is a bare Change-Id. `--json` includes the `resolution` block ([§5](#5-machine-readable-resolution-for-automation)). |
| [`ger push`](commands/push.md) | `REV` (until-boundary) | Pushes to `refs/for/<target>`; the target branch is authoritative, so pushed changes are inherently target-scoped. Local Change-Id validation from `ger change-id --check` remains a **local-git** check. |
| [`ger fix`](commands/fix.md) | `REF_OR_CHANGE` | Full changeish → the stack commit carrying that change's Change-Id, never fetched ([ADR-0003](../adr/0003-ger-fix-targets-the-local-stack.md)); as `ger edit` for a **sibling** on another branch. |
| [`ger edit`](commands/edit.md) / `reword` | `REV` in stack | Changeish restricted to the local stack; resolves to one stack commit. Change numbers/triplets map to the stack commit sharing that Change-Id, else error — also for a **sibling** on another branch, with a note that the commit targets the push branch. |
| [`ger rebase`](commands/rebase.md) | `REV` base | Changeish for the base commit; enrichment uses target-branch resolution. |
| [`ger assign`](commands/assign.md) *(planned)* | `<targets>` | Accepts one or many changeishes (or the implicit stack). Mutations act on **resolved triplets**, so each target is unambiguous before any REST write. |
| [`ger sha`](commands/sha-change-id.md) | `<change-id>` | Stays **local-git only**: Change-Id → local SHA. A duplicate **in local history** now exits `8` (`DUPLICATE_CHANGE_ID`), distinct from Gerrit-side ambiguity (`4`). |

### 4.1 Helper: `ger resolve`

A small, **side-effect-free** command that reports what a changeish resolves to.
Implemented as [`ger resolve`](commands/resolve.md) — same core as every other
resolving command.

```
ger resolve <changeish> [--json]
```

Text output: the resolved local SHA (if any), the selected Gerrit change
(number + triplet + branch + status), and any ambiguity note. Exit codes:
[§6](#6-exit-codes-resolution-related). With `--json`, prints the `resolution` block below and
nothing else.

---

## 5. Machine-readable resolution (for automation)

Every command that resolves a changeish exposes, under `--json`, a `resolution`
object so an agent never has to scrape human text:

```json
{
  "resolution": {
    "input": "I8f3c…",
    "kind": "change-id",
    "selected": {
      "number": 120045,
      "triplet": "myproject~main~I8f3c…",
      "branch": "main",
      "change_id": "I8f3c…",
      "status": "NEW"
    },
    "selected_reason": "target-branch",
    "ambiguous": true,
    "alternatives": [
      { "number": 119870, "triplet": "myproject~release-2.1~I8f3c…", "branch": "release-2.1", "status": "NEW" }
    ],
    "local_sha": "a1b2c3d4…"
  }
}
```

- `kind` — one of `git-rev`, `change-id`, `change-id-prefix`, `triplet`, `change-number`,
  `change-ref`, `url`, `query`.
- `selected_reason` — `unique`, `target-branch`, `prefer-open`, or `explicit`.
- `ambiguous` — `true` whenever more than one Gerrit change matched the input,
  even if one was ultimately selected. Agents can gate on this.
- `alternatives` — every other match, fully qualified, so the agent can re-issue
  an exact request.
- `local_sha` — present when the changeish maps to a commit in the working repo: the commit a
  git rev names, else the **local stack** commit carrying the selected change's Change-Id,
  however the change was addressed (Change-Id, triplet, `change:` number, URL, …) — provided
  that commit pushes to the selected change (same project and push branch). It is worked out
  once, in `resolve_changeish`, so every command reports the same one.
- `local_sibling` — present instead of `local_sha` when the selected change is a **sibling**
  on another branch than the one the local stack commit with its Change-Id pushes to:
  `{"sha", "branch", "number"}`, that commit, its push branch, and the change it pushes to
  when the resolution already saw it (else `null`). Commands that read (`ger show`,
  `ger resolve`, `ger serve`) then report the selected change as one with no local commit,
  and every command that resolved it prints a one-line note naming the commit and its branch.

### 5.1 Automation contract

- **Deterministic:** identical repo state + config + server state ⇒ identical
  resolution. No time-based or ordering-dependent picks.
- **Never prompts under automation:** with `--json`, on a non-TTY, or with
  `--yes`, `ger` never blocks on interactive input; ambiguity becomes a non-zero
  exit plus structured `alternatives`.
- **Exact round-trips:** any `triplet` or `number` printed in `alternatives` is a
  valid changeish that resolves back to exactly that change.
- **Failures say what failed:** *not found*, *ambiguous* (with `alternatives`) and an API error
  each have their own message; the exit code only says that it failed
  ([§6](#6-exit-codes-resolution-related)).

This is what lets an agent automate a rework loop safely: `ger log --json` to see
the stack → for each commit needing work, `ger resolve --json` (or read the
`resolution` block) → act on the exact triplet → if `ambiguous` and no confident
pick, escalate instead of guessing.

---

## 6. Exit codes (resolution-related)

`0` when the changeish resolved to exactly one target, whatever attention it reports; non-zero
when it did not: not found, ambiguous, malformed, or Gerrit or git failing
([exit-codes.md](exit-codes.md)). The message says which, and an ambiguity lists the candidates
(`alternatives` in `--json`). Scripts tell the cases apart by that, not by the exit value.

------|---------|
| `0` | Resolved to exactly one target, whatever attention it reports |
| `1` | Did not go ahead: you declined a prompt |
| `2` | Usage error — malformed changeish, unknown prefix |
| `3` | Not found — the changeish resolved to nothing |
| `4` | **Ambiguous** — multiple matches survived narrowing; `alternatives` lists them |
| `5` | Gerrit API error (unreachable, auth, bad response) |
| `6` | Required git configuration missing (`ger.webUrl`, credentials) |
| `7` | A git command failed |

`3` no longer covers Gerrit and git failures; those are `5` and `7`.

`ger show`, `ger fix`, and `ger resolve` use exit code `4` for ambiguity.
`ger sha` uses `3` for duplicate Change-Ids in **local** history (unrelated to
Gerrit branch ambiguity).

---

## 7. Rejected alternatives

Read before "simplifying" the resolution rules.

| Rejected | Chosen instead |
|----------|----------------|
| Ambiguity is always an error. | **Prefer the target-branch change, transparently**, and error only when still ambiguous after narrowing. Nothing is ever collapsed *silently*. |
| No disambiguation beyond exact input. | Still no *SHA* heuristics, but **branch-aware** narrowing (target branch, prefer-open) is in scope — it is the main usability win. |
| Resolve a bare Change-Id globally. | A bare Change-Id is a search term scoped by the **stack context**; the result is reported, never hidden. |

---

## 8. Remaining gaps

| Area | Status |
|------|--------|
| [`ger assign`](commands/assign.md) | Planned — not in `cli_ger.py` yet |
| [`ger reply`](commands/reply.md) | Partial — `--change` takes a full changeish; a bare comment id is looked up across the local stack |
| Full `resolution` JSON block on every resolving command | Implemented on `ger show`, `ger fix`, and `ger resolve`; `ger log` emits `stack` + per-commit `resolution_note`; `ger push` / `ger edit` do not emit the §5 block |

---

## See also

- [CONTEXT.md](../../CONTEXT.md) — definitions: changeish, triplet, stack context, resolution note
- [architecture.md](../architecture.md#5-changeish-resolution) — where resolution lives in the code
- [spec/commands/](commands/) — per-command detail
- [Configuration.md](../Configuration.md) — `ger.project`, `branch.*.gerTarget`, `ger.remote`
