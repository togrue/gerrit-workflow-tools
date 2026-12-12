# `ger reply`

| | |
|--|--|
| **Status** | **Implemented**: `ger reply CHAIN` (write, update, discard), `ger reply --publish`, and publishing with `ger push` |
| **Module** | `cli/commands/reply.py`; draft round trips on `CommentApi` in `core/gerrit/comments.py`; chain merging in `core/comments/chains.py` |
| **Requires** | `ger.webUrl`, credentials |

Answer an inline comment chain as a **draft**, and later publish your drafts. This closes the author's review loop from the terminal: `ger show` reads the chains, you (or an agent) fix the code, `ger reply` answers each chain, and the answers reach reviewers when you push.

The main point of the design: **writing and publishing are separate steps.** Gerrit keeps a draft private to its author until it is published. An agent can write every reply, a human reads them in `ger show` or the web UI, and only an explicit publish sends anything to reviewers.

---

## The loop it enables

Three commands, the same for a human and an agent:

```text
ger edit     go to the next commit that needs work, and see its comments
ger reply    answer the comments on the commit you're on
ger push     publish the fixes and the answers together
```

For a human or an agent (an agent runs with `GER_NO_PUBLISH=1` in its environment):

```text
ger edit --first-attention-commit  -> rebase stops at the oldest commit that needs work
ger show --json                    -> its open chains, with their root ids (--ai for Markdown)
  ...fix the code, run the tests, git commit --amend...
ger reply <id> --done              -> draft "Done", resolving the chain
ger reply <id> -F -                -> draft a longer answer from stdin; the chain stays open
ger edit -n                        -> continue the rebase, stop at the next commit;
                                      exits non-zero when none is left
ger push                           -> push options line "publish-drafts": Enter pushes and publishes
```

An agent stops before the push and reports. The human reads the drafts in `ger show --stack` and runs `ger push`.

Publishing with the push matters. A "Done" that arrives before the patchset that does it sends the reviewer to old code. Gerrit's `publish-comments` push option publishes the drafts in the same update, so there is one notification and the fix is already there when the reviewer looks.

---

## Usage

```
ger reply [--change CHANGEISH] [--branch NAME] CHAIN (-m MSG ... | -F FILE | --done) [--resolve | --unresolve] [--json | --ai]
ger reply [--change CHANGEISH] [--branch NAME] CHAIN --discard [--json | --ai]
ger reply --publish [REV ...] [--branch NAME] [--only ID ... | --keep-drafts] [--vote LABEL=N ...] [-m MSG] [--dry-run] [-y] [--json | --ai]
```

A `ger reply` without a `CHAIN` (and without `--publish`) exits non-zero.

### Naming a chain

`CHAIN` is one of:

| Form | Example | Change comes from |
|------|---------|-------------------|
| Place | `calc/trig.py:7` | `--change`, else a lookup across the local stack |
| Comment id | `9f8e7d6c` | `--change`, else a lookup across the local stack |
| Comment id prefix | `a1b2` (four characters at least) | `--change`, else a lookup across the local stack |
| Comment URL | `https://host/c/proj/+/123/comment/a1b2c3d4_5e6f7a8b/` | The URL. Giving `--change` as well exits non-zero |

Any comment in the chain names the whole chain, whether it is the root or a reply. That way an id copied from any line of `ger show --json` works. A full id is matched first. `PATH:LINE` is the place `ger show` prints a chain at: it names the unresolved chain there (a range chain covers its lines), or, with none unresolved, the chains there; `PATH` may be the tail of the chain's path. Last, a unique prefix of any comment id. The matching is `find_chains` in `core/comments/chains.py`, shared with `ger serve`.

When nothing matches, the error lists the open chains it searched, one per line (`  <root id>  <path:line>  <first words>`), so the next attempt can name one. When a place or prefix names several chains, it exits non-zero and lists them the same way.

**Without `--change`**, the id is looked up in the comment chains of every change in the local stack (`upstream_tip..HEAD`) of the working branch, or of `--branch NAME`. When that branch has no upstream, ger asks to set one on a terminal, as `ger show --stack` does. These are the same comment fetches `ger show --stack` makes, served from the follow-up cache. Writes go to the stack's triplet, never to a bare Change-Id that could name several branches. On a detached HEAD with no branch to take a stack from, only HEAD's change is searched. One match is used. No match exits non-zero, and the message names where it searched and lists the open chains there. More than one match exits non-zero and lists the candidates.

**With `--change`**, the full changeish grammar applies ([change-and-commit-identifiers.md](../change-and-commit-identifiers.md)), and only that change is searched. This is how you reply on a change that is not in your local stack, for example one you are reviewing.

### Writing a reply

| Option | Effect |
|--------|--------|
| `-m MSG` | Message text. Repeat it for more paragraphs, as with `git commit -m` |
| `-F FILE` | Read the message from a file. `-F -` reads stdin, which is what agents should use for multi-line text |
| `--done` | Shorthand for `-m Done --resolve`, the web UI's quick reply |
| `--resolve` / `--unresolve` | Set the chain's state once the draft is published. Without either, a new draft inherits the state of the comment it answers (Gerrit's default), so an open chain stays open, and an updated draft keeps its own state |

An empty message exits non-zero. Combining `--done` with `-m`, `-F` or `--unresolve` also exits non-zero.

**Where the draft goes:**

- in reply to the chain's newest comment (`in_reply_to`), so the draft decides the chain's state. Gerrit stores a chain's resolved state on its chronologically last comment.
- on the patchset of that newest comment, with the chain's path, side and line. This is what the web UI does, and it keeps the reply next to the code that was discussed. An updated draft stays on its own patchset.

**At most one draft per chain.** If you already have a draft anywhere in the chain, `ger reply` updates that draft instead of adding a second one. That covers drafts you started in the web UI too. The output shows the text it replaced, so nothing is lost silently, and re-running the same command is harmless. That matters for agents, which retry.

**`--discard`** deletes your draft in the chain and prints its text. A chain with no draft exits non-zero.

### Publishing

`ger reply --publish` sends your review: by default **all your drafts on each target change**, on every patchset. This matches the web UI's *Send*: it includes drafts you wrote in the browser, not only those `ger reply` made. The targets are the `REV` changeishes, or the whole local stack with no `REV`. Changes without drafts are skipped and listed as such.

- `--only ID` (repeatable) publishes just those drafts: the draft's own id, or any comment id of its chain (the `CHAIN` that `ger reply` answered); your other drafts stay drafts. An id that is none of your drafts on the targets exits non-zero before anything is sent. This is how an agent sends its own answers without publishing a draft the human keeps for later.
- `--keep-drafts` publishes no draft at all: only the `-m` message and `--vote` votes go out, with every draft kept. What an agent uses for a change-level note on a change where the human has drafts pending.
- `--vote LABEL=N` (repeatable, the grammar of `ger review --vote`: a bare `+1` is `Code-Review+1`) votes with the review.
- `-m MSG` is the change message. On a change you **named** as `REV`, `-m` or `--vote` alone posts even with no draft to publish: a change-level note or a vote, with every draft kept (Gerrit's `drafts: KEEP`). With no `REV` it never goes to every change of the stack: only changes that have drafts to publish get it.

`ger review --vote` is the reviewer-flow spelling of the same review POST (`GerritComments.publish_drafts`): it publishes every draft on the change under review.

| Option | Effect |
|--------|--------|
| `-m MSG` | Top-level change message posted with the drafts: on changes that have drafts to publish, and on every change named as `REV` |
| `--dry-run` | List what would be published and exit `0`. Allowed under the publish guard |
| `-y`, `--yes` | Skip confirmation (`GER_ASSUME_YES=1` too). Required when stdin is not a TTY, the same rule as `ger push`, and with `--json` or `--ai`, which never prompt |

`--only`, `--keep-drafts`, `--vote`, `--dry-run` and `-y` without `--publish` exit non-zero, as do `-F`, `--done`, `--discard`, `--resolve`, `--unresolve` or `--change` with it. `--keep-drafts` with `--only` exits non-zero.

With no `REV` and no draft on the local stack, it says where your drafts are instead, from one `has:draft` query over your changes (at most 25): `no drafts to publish on the local stack`, then `  unpublished drafts on c2142: ger reply --publish c2142` (`drafts_elsewhere` in `--json`). A review left with `ger review --done` warns the same way.

Publishing first prints every draft that is about to go out, grouped by change, with a `+ <votes>, a message` line below a change that gets them. Then it asks `Publish N drafts[ and <votes>, a message] on M changes? [y/N]` (`1 draft`, `1 change` for one) (default **no**: this one sends mail). Declining publishes nothing, says `cancelled` and exits `0`: your choice. A run without `-y` that cannot prompt (no terminal, `--json` or `--ai`) publishes nothing and exits non-zero, like every command that needs an answer it cannot ask for. Each published change prints `published N drafts[ and <votes>, a message] on <subject>`. With nothing to post it prints `no drafts to publish on <where>` and exits `0`.

Each change is one REST call. A failure on one change is reported, the others are still tried, and it exits non-zero if any failed. A partial publish is listed per change, never summarised away. A publish drops the change's cached rows, so the next `ger show` sees the published chains at once.

```text
ger reply --publish --dry-run
Add retry helper  https://host/c/proj/+/123
  src/retry.py:42 -> resolves: "Done"
  src/retry.py:80: "The table is 8 entries..."
```

With `--json`: `{"changes": [{"change": <triplet>, "url": ..., "drafts": N, "labels": {...}, "status": ...}]}`, where `status` is `published`, `dry-run`, `no-drafts` (without `labels`) or `failed` (then with `error`).

### Publishing with `ger push`

`ger push` looks for your drafts on the changes it is about to push: one `has:draft` query for those change numbers. When there are any:

- **On a TTY**, the push options line is the usual one with `publish-drafts` at its end, and the status line shows `Drafts publish N`. Enter adds Gerrit's `publish-comments` push option ([Gerrit: publish-comments](https://gerrit-review.googlesource.com/Documentation/user-upload.html#publish-comments)), which publishes your drafts on every change the push updates. Without `publish-drafts` on the line, the push keeps them. `ger.pushPublishDrafts = false` starts the line without it ([Configuration](../../Configuration.md)). Without a terminal on stdout the prompt is `Push and publish N drafts? [Y/n/p/r]`, and `p` pushes without publishing.
- **With `-y`**, drafts are published only when `--publish-comments` is also given. Scripts and agents never publish by accident.
- Drafts on a change the push pushes but gives no new patchset (Gerrit already has that commit) are published over REST (`POST …/review`) with the same decision, since `publish-comments` cannot reach them. This works when the push has nothing else to send. Drafts on an outdated change, or behind the ready boundary, stay drafts; the preview lists the outdated ones by change.

**Account preference.** Gerrit has an account preference that publishes drafts on every push (publish_comments_on_push in the account preferences). With it on, every push would publish. `ger push` therefore passes `no-publish-comments` whenever there are drafts and it is not publishing, so the answer above is the only thing that decides. Without drafts it sends neither option.

### The publish guard

With `GER_NO_PUBLISH=1` in the environment, `ger reply --publish` and `ger push --publish-comments` exit non-zero without contacting Gerrit, and `ger push` passes `no-publish-comments` without asking. Agent settings set it so that "the human publishes" holds even when an agent is told otherwise. It guards against mistakes; it is not a security boundary, since a process can change its own environment.

---

## Drafts in `ger show`

Drafts are shown inside their chain, so the human review step reads them where they belong.

- **Human:** the draft is the last entry in the chain's box, headed `draft (you)` and coloured **bright blue**, the draft colour. If the draft changes the state, the header also says `-> resolves` or `-> reopens`.
- **Markdown / `--ai`:** the same entry, headed `**Draft reply (unpublished)**`.
- **JSON:** each chain gains its `root_id`. Each comment gains its patchset and a draft flag. Each chain says what its state becomes once the drafts are published:

```json
{
  "root_id": "a1b2c3d4_5e6f7a8b",
  "path": "src/app.py",
  "line": 42,
  "resolved": false,
  "resolved_after_publish": true,
  "comments": [
    {"comment_id": "a1b2c3d4_5e6f7a8b", "patch_set": 3, "draft": false, "author": "Rita Reviewer", "message": "..."},
    {"comment_id": "f0e1d2c3_b4a59687", "patch_set": 3, "draft": true, "message": "Done"}
  ]
}
```

`resolved` stays Gerrit's published truth. `--comments unresolved` keeps filtering on it, so an answered but unpublished chain is still listed. Its draft is what shows that it was answered.

---

## Drafts in attention (`ger log`, the attention walk)

A comment chain somebody else spoke last on, which a draft of yours answers, waits on your push, not on your code. `ger log`, `ger show` and the inbox count it apart (`comments_drafted` in JSON), and the commit's reason for it is `drafts-to-publish` (hint `2 drafts to publish`, dim) in place of `unresolved-comments` (`core/attention/reasons.py:comment_reasons`):

- `ger log` still flags the commit. Something still waits on you: publishing.
- **Edit attention** does not count `drafts-to-publish`. Nothing is left to edit, so `ger edit --first-attention-commit` and `ger show --first-attention` move past the commit. When the walk ends, its message names the commits it passed over for drafts to publish (`ger push`).
- A chain with no draft of yours keeps `unresolved-comments`, so a commit with both reasons stays in the walk.
- Any draft of yours in the chain counts, whether or not it resolves the chain. A chain whose last published comment is yours waits on the other side (`awaiting-reply`), draft or not.

ger lets your local, unpublished state shape *your* attention, and never what it reports as Gerrit's state: `resolved` and the unresolved count stay Gerrit's.

---

## Cost and the trust window

Drafts live in Gerrit's All-Users repository, not in the change's NoteDb meta ref. So `meta_rev_id` does not move when a draft changes, and the follow-up cache key ([ADR-0007](../../adr/0007-follow-up-cache-key-is-note-db-meta.md)) cannot vouch for a cached draft. **Drafts are therefore never cached.** They are fetched live, as cheaply as possible:

- **`ger show`:** one drafts GET per shown change.
- **`ger push`:** one `has:draft` query restricted to the pushed changes' numbers. Then a drafts GET only for the changes it returns. A stack with no drafts costs one query.
- **`ger log`** (and the inbox): one `has:draft` query among the changes that have unresolved comments, then a drafts GET only for those it returns. Nothing when no change has unresolved comments.

Writing or discarding a draft needs no invalidation: drafts are never cached, and the published comments did not change. A publish does change them, so it invalidates the change's cached entries with `invalidate_changes`, as `set_reviewers` does today. The meta ref moves anyway, but invalidating makes the next `ger show` refetch straight away, inside the 10-second trust window too.

---

## REST round trips

`GerritRest` has one method per call below (`list_drafts`, `put_draft`, `delete_draft`, `publish_drafts`). Batching, retries and invalidation stay on `GerritService` (`CommentApi`), as for every other call.

```text
GET    /changes/{id}/drafts                                    list my drafts, all patchsets
PUT    /changes/{id}/revisions/{ps}/drafts                     create (CommentInput, in_reply_to set)
PUT    /changes/{id}/revisions/{ps}/drafts/{draft-id}          update
DELETE /changes/{id}/revisions/{ps}/drafts/{draft-id}          discard
POST   /changes/{id}/revisions/current/review                  publish:
         {"drafts": "PUBLISH_ALL_REVISIONS" | "KEEP",
          "draft_ids_to_publish": [...] (--only), "message", "labels": optional}
GET    /changes/?q=has:draft+(change:N+OR+...)                 which pushed changes have drafts
GET    /changes/?q=has:draft                                   which of your changes have drafts (nothing on the stack)
```

The comment GET returns the published `patch_set`. The model keeps it: `InlineComment` carries its patchset and a draft flag, and `build_comment_chains` takes the drafts file map next to the published one. That keeps chain assembly in its one owner, `core/comments/chains.py`, so there is no second threading pass for drafts.

---

## Output

**Human**, one line per action, then the comment URL:

```text
draft reply on src/app.py:42 (patchset 3) -> resolves
  https://host/c/proj/+/123/comment/a1b2c3d4_5e6f7a8b/
updated draft on src/app.py:42 (replaced: "Will do, after the refactor")
discarded draft on src/app.py:42: "Will do, after the refactor"
```

**`--ai`** (or `--format ai`): the human output with colour and hyperlinks off ([Output formats](../../SPEC.md#output-formats)).

**JSON** (`--json`): one object per action.

```json
{
  "action": "created",
  "change": "proj~main~I1a2b...",
  "root_id": "a1b2c3d4_5e6f7a8b",
  "draft_id": "f0e1d2c3_b4a59687",
  "patch_set": 3,
  "unresolved": false,
  "replaced_message": null,
  "url": "https://host/c/proj/+/123/comment/a1b2c3d4_5e6f7a8b/"
}
```

`action` is `created`, `updated` or `discarded`. A discard carries the removed draft's `message` in place of `unresolved` and `replaced_message`. Publish prints one `{"changes": [...]}` object (see [Publishing](#publishing)).

---

## Exit codes

Declining the publish prompt says `cancelled` and exits `0`. Otherwise `0` when the command completed, non-zero when something went wrong ([exit-codes.md](../exit-codes.md)); the non-zero value is not part of the contract.

---

## Out of scope

- **Comments on commits that are not on Gerrit**, and **starting a new chain**. Both are [`ger comment`](comment.md): local drafts and notes, and new chains on a line or range.
- **Votes on a reply.** Writing a draft takes no vote: a vote is not a draft, it publishes at once. `--publish --vote` votes with the review.
- **Batch input** (many replies from one JSON document). One call per chain is fine for agents: each is one PUT, and the chain lookup is served from the cache.
- **Fix suggestions** (Gerrit's suggested-edit payload on a comment).
- **Bot tags.** No `autogenerated:` tag. These replies are the author's own words, written with help, and they should not be hidden behind the web UI's bot filter.

## Considered options

| Rejected | Chosen instead |
|----------|----------------|
| Post comments directly with a review call (no drafts) | Drafts first. Writing is safe to hand to an agent, and publishing stays a human step |
| Publish with an explicit list of draft ids, so only ger-made drafts go out | All of your drafts on the change, like the web UI's *Send*. A list would leave browser drafts behind with nothing pointing at them |
| A separate `ger publish` command | `ger reply --publish` and `ger push --publish-comments`. Publishing belongs to the push in the normal loop, and a standalone verb would mostly be used by mistake before pushing |
| Use Gerrit's official MCP server for writes | It does not know the local stack, so it cannot find a chain by comment id across the stack or adjust edit attention. The draft calls are small, and keeping them in `GerritService` keeps the trust window in one place |
| A new exit code for "already has a draft" | Update the draft and show what it replaced. The rerun case is the common one, and failing it would make agents wrap every call in error handling |

## See also

- [future/review/](../../future/review/README.md): guided reply, drafts-to-publish refinements
