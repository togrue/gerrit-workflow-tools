# `ger review`

| | |
|--|--|
| **Status** | **Implemented** |
| **Module** | `cli/commands/review.py`; the files seen in `core/review/reviewed_files.py`; the vote in `cli/review_vote.py`, planned and sent by `core/review/target.py` (`plan_vote`, `send_vote`: `ger serve` sends through the same); checkout and review state in `core/review/checkout.py`; votes on `CommentApi` in `core/gerrit/comments.py`; the chain from `GerritRest.get_related` |
| **Requires** | A git repository, `ger.webUrl`, credentials |

Review someone else's change in your editor. `ger review` checks the change out, shows *what this commit changed* to every git tool you already use, walks up and down its review chain, and publishes your comments with your vote.

`ger inbox` finds what to review. `ger review` opens it. `ger comment` and `ger reply` write the comments, and `ger review --vote` sends them.

---

## The loop it enables

```text
ger inbox                   -> chains waiting on you, each named by its top change
ger review 1235 --bottom    -> the chain's lowest open change (1234) checked out in the review worktree, its diff staged
  ...read it in the IDE; ger comment src/app.py:42 -m "..."...
ger review --next           -> the next change up the chain
ger review --vote +1        -> "Publish 3 drafts and Code-Review+1 on 1235? [y/N]"
ger review --vote +1 --chain  -> the same for every change of the chain, in one go
ger review --done           -> back to how things were
```

---

## Usage

```
ger review CHANGEISH [--patchset N | --bottom] [--stage | --no-stage] [--in-worktree | --in-place] [--force] [--json | --ai]
ger review (--next | --prev) [--stage | --no-stage] [--force] [--json | --ai]
ger review (--stage | --unstage | --no-stage) [--json | --ai]
ger review --status [--json | --ai]
ger review (--seen PATH ... | --seen --all | --unseen PATH ...) [--json | --ai]
ger review --vote [LABEL]+N ... [--chain | --change CHANGEISH ...] [-m MSG | -F FILE] [--dry-run] [-y] [--json | --ai]
ger review --done [--json | --ai]
```

`CHANGEISH` takes the full changeish grammar ([change-and-commit-identifiers.md](../change-and-commit-identifiers.md)): a Gerrit URL, a triplet, `change:N`, `cN`, `#N`. A bare number is a change number here, not a git revision. A URL that names a patchset picks that patchset; so does `--patchset`. Otherwise the current patchset.

---

## Where the change is checked out

Two **review checkout** modes, set by `ger.reviewCheckout`:

| Mode | Value | What happens |
|------|-------|--------------|
| **Review worktree** (default) | `worktree` | One reusable worktree, at `ger.reviewWorktree` (default: `<repository>-review` beside the main worktree). Created on first use with `git worktree add`, reused after. Your own branch, stack and working tree are never touched |
| **In place** | `branch` | The change is checked out in the current worktree, like a manual `git fetch` + `git switch` |

**First use asks.** When `ger.reviewCheckout` is unset and stdin is a terminal, `ger review` asks once: `Check out reviews in a separate worktree (w, default) or in this checkout (b)?` and writes the answer to the repository's local git config. Without a terminal, or with `--json` or `--ai`, it uses the review worktree and writes nothing. `--in-worktree` and `--in-place` override the setting for one run.

**When the folder is already taken.** The review worktree's folder can outlive its entry in the repository: the repository was cloned again at the same place, or `git worktree prune` ran while the folder was out of reach. `ger review` moves such a left-over aside (`<folder>.left-over`, then `.left-over-2`, …), makes the worktree anew and says where the old folder is; it deletes nothing, since the folder may hold edits. Anything else there (another repository, another repository's worktree, plain files) is not ger's to move: the review is refused with nothing changed, and the message names the two ways on, `ger review --in-place` and another `ger.reviewWorktree`. A folder that is a worktree of another repository is never used as the review worktree.

`ger review` acts on the review worktree whichever worktree you run it from. Its output names the worktree's path, so you can open it in your editor.

### The branch

The change is fetched from `ger.remote` by its `refs/changes/…` ref and checked out on a branch named **`change-<number>`**. The branch's upstream is set to the change's target branch on `ger.remote` when that remote-tracking ref exists. That makes the review chain below the change the **local stack** there: `ger log` and `ger show --stack` work as they do on your own branches.

They do while the change is staged too. HEAD is then detached at the change's parent, and the review's `change-<number>` branch is the **working branch** (`Worktree.working_branch`, from the review state): `ger log`, `ger show`, `ger show --stack`, `ger ci` and `ger reply` see the chain up to and including the change under review, and `ger show` with no REV shows the change itself (`Repository.head`: what HEAD stands for). Once HEAD is moved off the parent, a detached HEAD is again just that (`HEAD is detached and no local branch points at it …`). What would rewrite or push that branch refuses instead, with a non-zero exit and one message: `ger fix`, `ger edit`, `ger reword`, `ger rebase` and `ger push` (without `--branch`) say `a staged review of c102 is underway here: `ger review --unstage` to work on it, or `ger review --done`` (`core/review/checkout.staged_review_refusal`). Unstaged, the change is checked out on its branch, and working on it is what you asked for.

A `change-<number>` branch that already exists is moved to the fetched patchset, unless it has commits the patchset does not have (you started reworking it). Then `ger review` exits non-zero and names them; `--force` moves the branch anyway, and the old tip is printed.

### Leaving the checkout clean

Before switching to another change, `ger review` checks that the worktree holds nothing of yours: no unstaged edits, and an index that is either clean or exactly the staged review. Otherwise it exits non-zero (as `ger checkout` and `ger edit` do for the same reason), lists the files, and says to commit or stash them. Untracked files are left alone and do not count, and so does a submodule's own state (edits inside it, another commit checked out); a submodule staged at another commit, or a file put where a submodule is recorded, refuses with its own message, naming it, in the wording `ger checkout` and `ger edit` use. While the review is staged, `git stash` would take the staged change under review along with your edits, and a commit would commit it: the advice is then to keep the edits as a patch and put the change back, `git diff <change> -- PATH… > review-edits.patch && git restore --source=<change> --staged --worktree -- PATH…`, which leaves the review staged as `ger review` left it (`git apply review-edits.patch` brings the edits back; the untracked patch file does not count). A submodule refusal while staged gives only the step that unstages it (`git restore --staged --source=<change> PATH`). `--force` does not override this check; ger never throws your edits away.

In place, the branch you were on before the first `ger review` is remembered, so `--done` can go back to it.

---

## Staging the change

With **`--stage`** (the default; `ger.reviewStage=false` turns it off), the change's diff is put in the index:

```
git switch --detach <patchset>      HEAD and working tree at the change
git reset --soft <patchset>^        HEAD at its parent; the index still holds the change
```

The working tree is exactly the change, and every git tool shows the commit's diff as **staged changes**: the IDE's gutter markers, its "changes" view, `git diff --cached`. HEAD is detached at the parent, and the `change-<number>` branch stays on the change itself.

`--unstage` (also spelled `--no-stage`) moves HEAD back to the change (`git reset --soft <patchset>`) and switches to the `change-<number>` branch. Staging a root commit (no parent) exits non-zero. A merge commit stages against its first parent.

Edits you make while staged show as **unstaged** changes, on top of the staged review. That is the rework view: staged is what the author wrote, unstaged is what you changed.

---

## Walking the review chain

`ger review CHANGEISH --bottom` starts at the **bottom** of CHANGEISH's review chain, its lowest open change, instead of CHANGEISH itself: `ger inbox` names a chain by its top, and review begins at the bottom (one more REST call, the related changes; not with `--patchset`). From there `--next` walks up.

`--next` and `--prev` move to the change above or below in the change's **review chain**, using Gerrit's related changes for the reviewed patchset (one REST call). Merged and abandoned members are skipped, except the change under review: abandoned or merged since it was checked out, it keeps its place, so `--next` goes on from it. Each step fetches the new change and stages it like the first one.

At either end of the chain, `ger review` exits non-zero, as the attention walk does when nothing is left: a script loops until it does.

---

## Voting and publishing

`--vote +1` votes Code-Review (a bare `+N` or `-N` is always `Code-Review`); `--vote LABEL=N` (also `LABEL+N`, `LABEL-N`) votes another label. `CR` is short for `Code-Review` and `V` for `Verified`. Several `--vote`s may be given. The grammar is `core/review/votes.py`'s, shared with `ger reply --publish --vote`.

What it votes on:

| | |
|--|--|
| (default) | The change being reviewed |
| `--chain` | Every open change of the chain under review (Gerrit's related changes of the reviewed patchset), base first: a reviewed chain is finished in one command. With one `--change`, every open change of that change's chain (its current patchset's related changes), with no review checkout. A change that carries your vote on a label (on its current patchset: a new patchset that reset it does not count) **keeps it**: the vote goes to the others, your drafts and the message still go there. To replace a vote of yours, name the change: `--change 2156` (a chain of one change is that change, named) |
| `--change CHANGEISH` | That change; repeat it to vote on several (`--change 2078 --change 2079`). With `--chain`, only one |

Before anything is sent, the changes are read from Gerrit in one light query (one read per `--change`), and your drafts with one `has:draft` query over them; a change's chains are fetched only when it holds drafts. A vote Gerrit does not let you give on a change (outside its `permitted_labels`, when the change data has them) is named with what you may give: `change 2142 does not take Code-Review+3 (you may give -2, -1, 0, +1, +2)`. With `--chain`, such a change is skipped and listed as `skipped change N "subject": …`; when no change takes the vote, the command exits non-zero, also under `--dry-run`.

One REST call per change publishes **all your drafts on it** (every patchset, as the web UI's *Send* does), the votes, and the message (`-m`, repeatable, or `-F FILE`, the shared message group). Before it, ger lists each change with its drafts and the votes, then the message (`  message: …`), and asks `Publish 2 drafts and Code-Review+1 on 2141, 2142? [y/N]`. A change of a chain vote that keeps your vote says so: `change 2156 "…": 1 draft, keeps your Code-Review-1`, and the question ends `(2156 keeps your vote)`; `published 1 draft on 2156 (keeps your Code-Review-1)`. Nothing goes to such a change without a draft or a message; when that leaves nothing at all, it exits non-zero (`nothing to publish: every change keeps your vote; …`). Each change sent prints `published 1 draft and Code-Review+1 on <number>`, and a vote on the change under review ends with what is left: `next: ger review --next · ger review --done` (after `--chain`: `next: ger review --done`). With several changes the message line says it goes to each: `  message (on each of 5 changes): …`. `-y` skips the question and is required without a terminal: without one (or with `--json` / `--ai`) it exits non-zero with the message `ger reply --publish` gives, `no prompt to answer (non-interactive, --json or --ai): pass -y to publish` (`cli.common.confirm_publish`). `--dry-run` only lists.

You vote on the patchset you reviewed. When Gerrit's current patchset of the change under review is newer, `ger review --vote` exits non-zero and says so, and you run `ger review` again to see the new patchset first.

With **GER_NO_PUBLISH=1** set, `--vote` exits non-zero without contacting Gerrit, the same guard as `ger reply --publish`.

Local drafts and notes ([`ger comment`](comment.md)) are not sent by `--vote`: ger does not upload local drafts.

---

## Files seen

`--seen PATH…` marks files of the patchset under review as read, `--unseen PATH…` takes the mark
off, and `--seen --all` marks every file of it. The mark is **Gerrit's per-file reviewed flag**:
yours, per patchset, the same ticks Gerrit's web UI shows beside each file and the VS Code
extension's Change view draws (`N of M files seen`). PATH is a path in the repository, as the
change lists it (calc/ops.py); a path the patchset does not change is refused with its files
named, before anything is marked (non-zero exit). A deleted file is one of them, as in Gerrit's list.

Gerrit sets the flag one file per request, so N files cost N requests, then one more to read the
marks back. It prints what it marked and what is left, with a `next:` line:

```text
seen on 2156 patchset 2: calc/ops.py, calc/percent.py
  2 of 3 files seen; not yet: tests/test_percent.py
next: ger review --seen tests/test_percent.py
```

**JSON**: `{change, patch_set, reviewed, marked, seen, files}`: `reviewed` false for `--unseen`,
`marked` the paths set (each once), `seen` the files marked now, `files` the patchset's files.
Without a review going on it exits non-zero. `ger serve`'s `POST /reviewed` sets the same flag through
the same function (`core/review/reviewed_files.py`; [serve](serve.md#get-reviewedchangenumberpatchsetn)).

---

## Review state

What is being reviewed is recorded per worktree in `<git dir>/ger/review.json`: the change number, triplet, patchset, commit, whether it is staged, the mode, the branches ger created, and the branch to go back to. `ger comment` reads it to know which change a comment is for, even while HEAD is detached at the parent.

`--status` prints it. With no review going on, `--status` exits `0` and says so.

`--done` unstages, deletes the `change-<number>` branches the review created (keeping any with commits of yours, which it names), and forgets the review state. In place, it switches back to the remembered branch. The review worktree itself is kept for the next review. Drafts of yours still unpublished on the changes the review visited are not lost, but nobody sees them: `--done` warns on stderr, `warning: 1 unpublished draft on c2076: ger reply --publish c2076`, and finishes anyway (one `has:draft` query over those changes, then a drafts GET only where it found some; nothing is said when Gerrit cannot be asked). `--json` lists them as `drafts` (`{number: count}`).

---

## Output

**Human:**

```
reviewing 1234 patchset 4 "Extract command routing" (staged)
  worktree: /home/me/src/proj-review
  chain: 1233 <- [1234] <- 1235
  https://host/c/proj/+/1234
  since your review of patchset 2: src/router.py (+12 -3), tests/test_router.py (+20 -0)
    git diff 1a2b3c4d5e6f 9f8e7d6c5b4a
next: cd ../proj-review · ger comment PATH:LINE -m … · ger review --next
```

The last line names the two or three steps of the loop that fit where you are: below the top of a chain, `ger comment PATH:LINE -m … · ger review --next`; at its top, `ger review --vote +1 --chain · ger review --done` (just `--vote +1` for a single change). The chain vote it suggests never touches a change that carries your vote, a negative one included: those keep it. The `cd` (to the review worktree, relative when shorter) comes first only when you are not in it. `--status` ends with the same line. On a terminal it wraps between steps ([SPEC.md](../../SPEC.md#output-formats)).

When you have reviewed an older patchset of the change (posted a vote, comment or reply on it), the two lines before it say what changed since: the **review delta** (`core/review/delta.py`, the one the VS Code extension shows), narrowed to the files either patchset touched when it was rebased, and the `git diff` that shows it. Nothing is said for patchset 1 or a patchset you already reviewed, and a failure to compute it never fails the review.

**`--ai`** (or `--format ai`): the human output with colour and hyperlinks off ([Output formats](../../SPEC.md#output-formats)).

**JSON** (`--json`): the review state, plus `chain` (change numbers, base first), `url`, and `since_reviewed` (`{patch_set, base, rebased, files}`) when there is a delta. `--vote --json`: for one change `{change, number, drafts, labels, keeps, message, status}` (`labels`: the votes that went there; `keeps`: your votes a chain vote kept there) (`status` is `published` or `dry-run`); with `--chain` or several `--change`, `{changes: [those], skipped: [{change, number, ruled_out}]}`, which is also what `ger serve`'s `POST /vote` answers ([serve](serve.md)).

---

## Exit codes

Declining the vote prompt says `cancelled` and exits `0`. Otherwise `0` when the command completed, non-zero when something went wrong ([exit-codes.md](../exit-codes.md)); the non-zero value is not part of the contract.
