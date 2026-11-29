# `ger inbox`

| | |
|--|--|
| **Status** | **Partial** — *to review* and *outgoing* are implemented; watermark and `--watch` are still planned |
| **Module** | `src/gerrit_workflow_tools/cli_inbox.py` |
| **Requires** | `ger.webUrl`, credentials. **No git repository required.** |

What is waiting on you, and where your own chains stand. Groups open Gerrit changes into **review chains** and reports one entry per chain, in two **inbox sections**: *to review* (incoming — others' chains you review) and *outgoing* (your own open chains). There is no separate `ger outbox`: `--to-review` / `--outgoing` pick one section.

Answers: *how long has this chain gone without my review, and when was it last touched?* and *which of my chains needs me now?*

`ger log` looks outward from the **local stack**. `ger inbox` looks the other way — it starts from a Gerrit query and never needs local commits. That inversion is the reason this command exists as its own thing rather than a `ger log` flag.

---

## Usage

```
ger inbox [options]
```

Takes no positional arguments. Runs from **any directory**, including outside a clone: identity and credentials come from `ger.*` git config (normally global, written by `ger setup`).

### Project scope

| Where / how | Projects shown |
|-------------|----------------|
| `--project P` (repeatable) | Exactly those |
| `--all` | Every project on the host |
| Inside a clone | The clone's Gerrit project (`ger.project`, else the remote URL) |
| Outside a clone | `ger.inboxProjects`, else every project on the host |

Both sections use the same scope, and the text output names it on its first line (`project: myproject`, or `project: all projects`). `--all` and `--project` cannot be combined.

---

## Concepts

### Review chain

A maximal set of open Gerrit changes linked by parent/child revision relationships — Gerrit's relation chain, seen from the server. One chain is **one review unit**: the thing you decide to start or not start.

Distinct from the **local stack**, which is defined purely locally (`upstream_tip..HEAD`) and is always yours. A review chain is usually someone else's and may have no local commits at all.

**Chain top** — the member whose current revision is not the parent of any other member. **Chain base** — the member whose current-revision parent is not a member (it sits on the target branch). Depth is the member count.

### Chain assembly

Derived from the query result, not from per-change relation calls:

1. Ask Gerrit what matches, lightly (`o=SKIP_DIFFSTAT`); the details of each change (current revision SHA, parent SHAs, labels, accounts) come from the cache when its freshness token did not move, and are fetched for the others ([ADR-0013](../../adr/0013-gerrit-is-asked-lightly-and-only-for-what-moved.md)).
2. Link child → parent by matching a parent SHA to another change's current revision.
3. Parent SHAs not present in the result set are collected and resolved with **one batched follow-up query** (`commit:<sha> OR commit:<sha> …`) through `GerritService.fetch_review_chains`.

This keeps assembly at a few round trips regardless of chain count: one light request while nothing changes. A parent found to be merged, or no change at all, is remembered for a day and not asked about again. A follow-up that finds the parent commit on a *non-current* patch set (a hole in the current-revision chain) flags `partial-chain` in JSON. A parent that does not exist as any open change is the ground the chain sits on, not a gap.

### Ready

A change is **ready to review** when it is open, not WIP, not private, and passes the CI gate (`ger.inboxRequireVerified`, default on). Everything else is filtered out unless `--all` is given.

### Unreviewed age

Time since the chain last started waiting for **your** review. Prefer Gerrit's attention-set `last_update` for self (how long it has been your turn). If you are not in the attention set: the current patch set uploaded after your last Code-Review vote, or change creation if you have never voted.

Rendered as `3d`, `4h`. It is the sort key — longest without your review first — so the list is a priority queue.

### Wait age / last activity

Time since the last activity on the chain: `now − max(updated)` over members. Rendered as `act 4h`. JSON also carries `last_activity` as an ISO-8601 UTC timestamp.

### Inbox watermark

Planned. Per `(host, section, query fingerprint)`: the last run time plus the chain keys reported then. Drives `--since-last`.

**Not cache.** The Gerrit cache is discardable by contract (`ger cache --clear`); losing a watermark instead causes a burst of false "new" notifications. It therefore lives in **state**, not cache:

```
$XDG_STATE_HOME/ger/<host>/inbox-state.json      (fallback ~/.local/state)
```

`ger cache --clear` must not touch it. `ger inbox --forget` resets it.

---

## Sections

| Section | Meaning | Query (default) | Status |
|---------|---------|-----------------|--------|
| **to review** | Open chains where you are a reviewer | `is:open -is:wip -is:private -owner:self reviewer:self` | Implemented |
| **outgoing** | Your own open chains | `is:open owner:self` | Implemented |

The *to review* section has `label:Verified+1` appended when `ger.inboxRequireVerified` is on. The [project scope](#project-scope) is folded into both queries as `project:A`, or `(project:A OR project:B)`.

A chain appears in **to review** if any member matches; the chain is then fetched whole (via assembly), so members you are not a reviewer on still appear as context.

Within *to review*, chains sort by **unreviewed age**, oldest first (longest waiting for you). Ties break on wait age, then change number. Within *outgoing*, what you must act on comes first — failed CI, then unresolved comments, then a negative vote — then the latest activity.

---

## Options

| Option | Description |
|--------|-------------|
| `--to-review` | Only the *to review* section |
| `--outgoing` | Only the *outgoing* section (your own chains) |
| `--project P` | Restrict to a Gerrit project; repeatable. Default: see [project scope](#project-scope) |
| `--all` | Every project on the host, not only the current clone's |
| `--unready` | Include *to review* chains filtered out as not ready (WIP, private, CI red) |
| `--limit N` | At most N chains per section. N must be positive |
| `--json` | Machine-readable output (see [JSON](#json)) |
| `--ai`, `--format {human,ai}` | `ai`: one plain line per chain for a model to read (see [Output (`--ai`)](#output---ai)) |
| `--url`, `--show-url` | Chain-top URL below its row (default: **on**); left out when terminal hyperlinks are on, where `c<n>` is the link |
| `--no-url` | Omit URLs from text output |
| `--color WHEN` | `always` \| `auto` \| `never` |
| `--hyperlinks WHEN` | `always` \| `auto` \| `never`. When on, the chain-top URL becomes a clickable `Open in gerrit` (OSC 8), same as `ger log`. JSON always includes the raw URL. |
| `--debug-log`, `-v` | Standard helpers (see `cli_common`) |

Planned, not in this slice: `--since-last`, `--watch`, `--forget`, `--sort`, `--query`.

---

## Output (text)

The inbox is an overview to start from, not a to-do list: each chain shows how far it has come, and the order says what is next. A chain's row is its **entry point** and its **progress**, never a subject; the changes are named in a tree below it, base first. Rendered by `cli_inbox.py`.

```text
project: myproject

━━ To review  2 chains
  c4321  [====+++...] 1/3  alice  waiting 3d
    ├ = c4319  feat: config plumbing
    ├ + c4320  feat: token bucket
    └ . c4321  feat: rate limiter

  c4380  [~~~~~!!!!!] 0/2  carol  waiting 6d
    ├ ! c4376  refactor: extract the clock  build failed
    └ ~ c4380  refactor: split scheduler    2 unresolved comments

━━ Outgoing  1 chain · 1 needs you
  c4410  [!!!!!.....] 0/2  idle 2h
    ├ ! c4409  feat: quota headers  build failed
    └ . c4410  feat: quota docs
```

Shown without colour. In a colour terminal the bar is solid cells (`█`) in the progress colours and each member's mark is a `●` in its colour.

| Part | Meaning |
|------|---------|
| `━━ To review  2 chains` | The section and how many chains it holds; *outgoing* adds how many need you (failed CI, unresolved comments or a negative vote: `core.inbox.author_action`) |
| `c<n>` | The chain top's change number: the entry point. With terminal hyperlinks on it opens the change in Gerrit, and so does every member's `c<n>` |
| bar | The chain's **chain progress** (`core/chain_progress.py`): ten cells shared out over its changes by where each stands, best first. Every state a member is in keeps at least one cell |
| `1/3` | How many of the chain's changes Gerrit would submit now, of all |
| owner | Chain-top owner, cut at 18 characters (*to review* only) |
| `waiting 3d` | Unreviewed age: how long the chain has waited for your review (*to review*). A chain whose every change you reviewed has none: `idle …` instead |
| `idle 2h` | Wait age: time since the last activity on any member |
| tree | Every member, base (`├`) to top (`└`): its mark, number, subject (highlighted per `ger.warningPattern`), and what holds it up (`build failed`, `2 unresolved comments`, `negative vote`) in its colour |
| URL | Gerrit page for the chain top, below its row (default on); left out when hyperlinks are on, since `c<n>` is the link |

Where each change stands (`member_progress`), first match wins:

| Mark | Colour | Change |
|------|--------|--------|
| `=` | green | Submittable (Gerrit's `submittable`) |
| `+` | light green | Code-Review +1 and nothing in the way |
| `~` | yellow | Unresolved comments |
| `!` | red | Failed CI or a negative vote |
| `.` | grey | No review yet |

**Order** is priority. *To review*: longest without your review first. *Outgoing*: failed CI, then unresolved comments, then a negative vote, then the latest activity.

**Empty sections** print a dim `(nothing to review)` / `(no open chains of yours)` rather than vanishing, so the output shape is stable.

`-v` also prints each member's URL below it when there are no hyperlinks.

### Colors

| Group | Tokens | Color |
|-------|--------|-------|
| Identity | `c<n>`, heading | cyan (SHA color) |
| Progress | bar cells, member marks and their notes | as in the table above |
| Waiting on you | unreviewed age | yellow |
| Context | `1/3`, owner, `waiting` / `idle`, URL, empty-section hint | dim |

---

## Output (`--ai`)

[Output formats](../../SPEC.md#output-formats): the text view's chains and words, one line each, without URLs, colour or padding.

```text
project: myproject
to review: 2 chains, 3 changes
change 4321 feat: rate limiter — by alice, waiting on you 3d, last activity 4h, V+1, CR+1
change 4380 refactor: split scheduler — 2 changes, by carol, waiting on you 6d, last activity 6d, V-1, 4376: build failed, 4380: 2 unresolved comments
outgoing: none
```

A section line counts its chains and changes (`none` when empty). A chain line is the chain top's number and subject, then only facts with a value: its size when more than one change, the owner and unreviewed age (*to review* only), the wait age, the worst votes cast, and each member that needs something with the indented lines' hint words.

---

## JSON

`--json` is the contract for automation. It is the API; the text output is a rendering of it.

```jsonc
{
  "host": "gerrit.example.com",
  "generated": "2026-08-18T09:14:22Z",
  "projects": ["myproject"],  // the project scope; [] = every project
  "sections": [               // to-review, then outgoing (one with --to-review / --outgoing)
    {
      "name": "to-review",
      "query": "is:open -is:wip -is:private -owner:self reviewer:self label:Verified+1 project:myproject",
      "summary": { "chains": 3, "changes": 15, "oldest_unreviewed_seconds": 518400,
                   "oldest_wait_seconds": 518400, "ci_failures": 1, "comments": 1,
                   "needs_author": 0 },
      "chains": [
        {
          "key": "gerrit.example.com~myproject~4321",
          "top": { "number": 4321, "change_id": "I…", "subject": "feat: rate limiter",
                   "url": "https://gerrit.example.com/c/myproject/+/4321" },
          "project": "myproject",
          "branch": "main",
          "owner": { "name": "alice", "email": "alice@example.com" },
          "depth": 5,
          "wait_age_seconds": 14400,
          "unreviewed_age_seconds": 259200,
          "last_activity": "2026-08-18T08:00:00Z",
          "verified": -1, "code_review": 0,
          "comments_unresolved": 2,
          "attention_reasons": ["ci-failed", "unresolved-comments"],
          "severity": "error",
          "partial_chain": false,
          "progress": { "submittable": 1, "approved": 0, "comments": 1,
                        "blocked": 1, "unreviewed": 2 },
          "members": [
            { "number": 4317, "subject": "feat: config plumbing", "sha": "3f2a…", "verified": 1,
              "code_review": 2, "comments_unresolved": 0, "attention_reasons": [], "severity": "ok",
              "submittable": true, "progress": "submittable" }
          ]
        }
      ]
    },
    { "name": "outgoing", "query": "is:open owner:self project:myproject", "summary": { … }, "chains": [ … ] }
  ]
}
```

A member's `sha` is the commit of its current patch set (`null` when Gerrit did not send it). `submittable` is Gerrit's: its submit requirements are met. `progress` is where the member stands (`submittable`, `approved`, `comments`, `blocked`, `unreviewed`: the marks of the text view), and a chain's `progress` counts its members by it, best first: the bar's cells. `needs_author` in `summary` counts the chains that wait on their author (failed CI, unresolved comments or a negative vote).

`attention_reasons` reuses the vocabulary from `ger log` ([Reading-ger-log.md](../../Reading-ger-log.md#attention-hints-trailing--)) so one consumer handles both. Inbox members only emit `ci-failed`, `unresolved-comments`, and `review-issues` — there is no local patchset to align. `severity` is the most urgent of them, as `ger log --json` says it ([log](log.md#json-fields)).

---

## Exit codes

Shared table ([exit-codes.md](../exit-codes.md)) — no new codes.

| Code | Meaning |
|------|---------|
| `0` | Ran fine, whether or not something wants you (a **headline** exists) |
| `2` | `USAGE` — bad arguments |
| `5` | `GERRIT` — query failed, auth, unreachable |
| `6` | `CONFIG` — `ger.webUrl` or credentials missing |

Consistent with `ger log` / `ger show`: a reported *state* is not a failure, so it exits `0`.

---

## Configuration

| Key | Effect | Default |
|-----|--------|---------|
| `ger.inboxRequireVerified` | Require `label:Verified+1` for a chain to count as ready | `true` |
| `ger.inboxVerifiedLabel` | Label name for the CI gate (sites rename it) | `Verified` |
| `ger.inboxProjects` | Default `--project` list outside a clone, comma-separated | *(all)* |
| `ger.inboxToReviewQuery` | Override the *to review* query entirely | *(see table)* |
| `ger.inboxLimit` | Default `--limit` | *(none)* |
| `ger.warningPattern` | Reused from `ger log` | |

Site variation in label names and workflow is real, which is why the query is overridable wholesale as well as tunable in parts.

---

## Architecture notes

Settled in [adr/0004-inbox-is-host-scoped.md](../../adr/0004-inbox-is-host-scoped.md): **the inbox is scoped to a Gerrit host, not a working directory.** Nothing in `ger inbox` may build a **stack context**. Narrowing to the clone's project reads only `ger.project` / the remote URL (`core/inbox.py:project_scope`).

Query-driven fetch is a sibling of `GerritService.fetch_gerrit_data`: `GerritService.fetch_review_chains(query)`. Chain assembly is a pure function over ChangeInfo payloads (`core/review_chain.py`), testable against `ChangeStore`.

New binding vocabulary lives in [CONTEXT.md](../../../CONTEXT.md): **review chain**, **chain top**, **unreviewed age**, **wait age**, **inbox section**.

---

## Open questions

- **`-q` / quiet.** A cron notifier would want a quiet flag. Either add `-q` here or promote it to `cli_common` for all commands. Deferred with `--since-last`.
- **Chain key stability.** Keying on the chain top's change number is readable, but the top changes when someone adds a commit on top. Keying on the chain *base* is more stable; decide before the watermark format is written.
- **Relation to `ger review checkout`.** The intended follow-up is materializing a chain into a dedicated review clone. `ger inbox --json` already carries project, branch, top change number. Confirm no extra field is required before freezing the schema.

---

## See also

- [`ger log`](log.md) — the same status vocabulary, applied to your local stack
- [`ger show`](show.md) — one change or chain in full, with comments
- [Reading-ger-log.md](../../Reading-ger-log.md) — status tokens and attention hints
- [exit-codes.md](../exit-codes.md) — shared exit-code contract
- [architecture.md](../../architecture.md) — layer model and module map
