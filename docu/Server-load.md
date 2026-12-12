# What ger costs the Gerrit server

`ger` is meant to be cheap for the server it talks to: many people run it, and `ger serve`
polls for an editor all day. This page says what each command asks, and how to check that on
a server you run.

## The rules

- A cached change is served without asking Gerrit for as long as the **trust window** lasts (10 seconds).
- Past it, Gerrit is asked **lightly** (one query with `SKIP_DIFFSTAT`, naming the changes),
  and details are fetched only for changes whose freshness token moved.
- With nothing cached to hold a light answer against (a change first seen, a Change-Id or
  commit no cached change carries), the details are asked for in that first request.
- Listings (`ger inbox`, the editor's *Review chains*) are asked on every call, lightly.
- No request asks for the diffstat (`SKIP_DIFFSTAT` everywhere): the line counts `ger` shows
  come from git, and counting them makes Gerrit open the commits of every row.
- What cannot change, or hardly ever does, is kept for long (see the table below): your account
  id, whether the host has the Checks plugin, commits that are merged history.

## How old can what you see be

Less asking must not mean older answers. What bounds each thing:

| What you see | At most this old |
|--------------|------------------|
| A change of your stack: votes, patchsets, status, comment counts | the trust window (10 s); past it Gerrit confirms or replaces it |
| "Not on Gerrit" for a commit | the trust window, also when the change was pushed from elsewhere |
| Which changes carry a Change-Id (what `ger show`, `ger ci`, `ger resolve` name) | the trust window |
| A change you name to act on (`ger review`, `ger checkout`, a vote, a diff in the editor) | asked every time |
| The same Change-Id on another branch (a **sibling**) | as the stack: checked with the same request |
| What a listing contains (`ger inbox`, *Review chains*) | asked every time |
| Details of a listed change | exact: taken from the cache only when Gerrit's freshness token is unchanged |
| Comments | exact, by the same token |
| Your drafts | asked every time |
| Anything you changed through `ger` (push, vote, reply, reviewers, topic) | dropped from the cache by the write, under every key |
| The editor's views | the last poll (`ger.pollSeconds`), a Gerrit event, or a local git change, whichever came last |
| The commit below a review chain | a merged change: a week (it stays merged); no change Gerrit shows: 15 minutes |
| Your account id, whether the host has the Checks plugin | a week |

`ger --refresh <command>` (the editor's *Refresh*) skips all of it and asks for everything.

Known limits, where the freshness token (ADR-0007) cannot see a change:

- A project that changes its submit rules: `submittable` of an untouched change stays as it
  was until the change moves.
- A Gerrit that sends no `meta_rev_id`: the token is `updated` plus the comment counts, so a
  vote within the same second as the last fetch can be missed until the next update.
- Checks-plugin rows are cached by the same token; a check that finishes without voting or
  commenting does not move it.
- A clock set back does not stretch any of the above: a time in the future is not trusted.

Why: [ADR-0001](adr/0001-offline-is-a-trust-window-not-a-gerritrest.md),
[ADR-0007](adr/0007-follow-up-cache-key-is-note-db-meta.md),
[ADR-0013](adr/0013-gerrit-is-asked-lightly-and-only-for-what-moved.md).

## What a command asks

For a stack of eight changes, nothing changed on Gerrit, as a Gerrit 3.10 logged it:

| Command | Requests |
|---------|----------|
| `ger log`, first ever | 1, with full details |
| `ger log` again within 10 s | 0 |
| `ger log` later | 1 light |
| `ger edit -n`, `ger push --dry-run` after a `ger log` | 0 to 2 (drafts are always asked) |
| `ger show REV` | 2: which changes carry the Change-Id, and your drafts; comments the first time and when the change moved. Again within 10 s: 1 (drafts) |
| `ger review N`, `ger checkout N` | 1 for the change, read once and always asked |
| `ger inbox` | 3 light: *to review*, the same query without its readiness terms, and *outgoing* |
| Editor poll (`ger serve`: overview and stack) | 3 to 4 light (the inbox's 3, and past the trust window one for the stack's changes), every `ger.pollSeconds` while the window has focus; with Gerrit's event stream live, every 15 minutes |

A change that moved adds one request for its details, and its comments when you look at it.
Unresolved comments add one light `has:draft` query (which of the commented changes hold
drafts of yours: whose turn a thread is counts them answered), and a drafts request for each
change it names; both are asked every time, as drafts are.

## Looking at the requests

What `ger` sent, from the client:

```bash
ger log --debug-log
```

For the editor, turn on `ger.debugLog`: `ger serve` then logs each request of the views with
its git and Gerrit calls to **ger: Show Log**, and about once a minute a line with how many
requests, git calls and Gerrit calls that minute had, and how many since `ger serve` started.

What the server received. Gerrit writes every request to `logs/httpd_log` in its site
directory: client, time, request line, status, bytes, milliseconds. To see the lines one
command caused on a Gerrit in a container you can reach over ssh:

```bash
scripts/gerrit-requests.sh --ssh myhost --container gerrit -- ger log
```

It prints the status, the time Gerrit took, the size and the request, for the lines that
were added to the log while the command ran, so use a server (or a moment) where nobody else
is active. Without `--ssh` it runs `docker` locally. The integration tests' throwaway
Gerrit works the same way ([tests/integration/README.md](../tests/integration/README.md)).

Things worth looking for in a log:

- the same request twice in one command;
- `o=SUBMITTABLE`, `o=DETAILED_LABELS` or `o=ALL_REVISIONS` on a request that repeats;
- a query without `change:` or `commit:` terms and without `owner:`/`reviewer:` (it scans a project);
- requests that return the same bytes on every poll.

The budgets are tests: `tests/test_call_budgets.py` (the commands and the editor's poll, git and Gerrit) and the listing tests in
`tests/test_inbox.py` fail when a command starts asking more.
