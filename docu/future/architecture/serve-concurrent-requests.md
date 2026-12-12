# `ger serve`: requests side by side

| | |
|--|--|
| **Status** | Partial: steps 0 (the net) and 1 (request context) shipped in [#161](https://github.com/togrue/gerrit-workflow-tools/pull/161); steps 2-6 not started |
| **Today** | [spec/commands/serve.md](../../spec/commands/serve.md) |

How `ger serve` moves from one request at a time to requests that run side by side, in steps
that each ship on their own. Written 2026-11-29.

## Where we are

`GerHttpServer` is a `ThreadingHTTPServer`, but one `api_lock` lets a single request run at a
time; only `GET /activity` and `GET /file` (one object by its id) pass it by. The lock does
three jobs at once:

1. **The working tree.** A rewrite, reword, undo or review checkout moves `HEAD` and the files
   while another request would read them.
2. **Events against stores** ([ADR-0012](../../adr/0012-events-invalidate-never-populate.md)). An
   event is applied under the same lock, so a request that read Gerrit before the event cannot
   store its answer after the event dropped it.
3. **Attribution.** The `--debug-log` trace and the `--profile` lines give each request the
   calls made while it held the lock, wherever they came from.

## Where we are going

- **Writes go through one queue.** An action names the repository state it expects and is
  refused, changing nothing, when the state has moved.
- **Reads work on a snapshot.** A read fixes the commit ids it reads at its start and reads
  through them, not through the live working tree; the working tree itself (uncommitted
  changes, a rebase under way) is one snapshot, taken once per fingerprint.
- **The Gerrit cache keeps events and stores apart itself**, with a generation per change: an
  event raises it, and a store whose fetch began before is not kept.
- **Slow work becomes a job** with progress on one push channel, so no request waits long.
- **The request context is explicit**: what a request traces and how it is attributed travels
  with the request, into the threads it starts.

## Steps

Each step leaves every answer as it was until step 5 changes how requests are scheduled.

| Step | What | Risk |
|------|------|------|
| 0 | **Net.** Golden answers of every endpoint (`tests/test_serve_golden.py`, `tests/golden/serve/`), which pin what each says; reads beside rewrites and an event in the middle of a request (`tests/test_serve_concurrency.py`), which fail when the lock is taken away. | none |
| 1 | **Request context.** The call trace and the profile's attribution follow the request, into the jobs it starts (`call_trace.submit_in_context`), instead of "whoever holds the lock". | very low |
| 2 | **Deeper Gerrit cache.** Generations per change and one fetch for identical fetches in flight; events stop needing `api_lock`. | low |
| 3 | **Deeper git access.** a) a reader and a writer over today's `git_run` calls, b) every module moved over, behind a ratchet in `tests/test_architecture.py`, c) reads through a snapshot of commit ids, d) optionally a library backend ([#106](https://github.com/togrue/gerrit-workflow-tools/issues/106)). | spread thin |
| 4 | **Write queue and expected version.** `409` when the stack moved; a minor API version. | medium |
| 5 | **Reads without the lock**, behind a setting until the net and the extension's end-to-end run are green with it on. A test that every endpoint answers the same alone and beside other requests then replaces the golden files of step 0. | what 0-4 leave |
| 6 | **Jobs and a push channel** for CI logs, rebases and agent reviews; its own track. | medium |

What is left after step 4 is the working-tree snapshot (uncommitted files, rebase state,
submodules) and git on Windows; most of the test effort belongs there.

## What step 5 can save

Indicative, from a throwaway benchmark (in the first version of
[#161](https://github.com/togrue/gerrit-workflow-tools/pull/161), commit 1f456dce), measured
2026-12-08 on Linux. It served the e2e world in process, over a fake Gerrit taking 100 ms per
call and CI 300 ms, once with today's lock and once with GETs simply let past it: not safe,
but it bounds the gain. Medians of 9 rounds in ms; "cold" is the first round after start, a
single sample. Runs differed by up to 100 ms.

| What the user waits for | lock | reads past | cold, lock | cold, reads past |
|---|---|---|---|---|
| click on an own commit (one request) | 216 | 216 | 325 | 338 |
| click on change 900 (`/show` and the delta together) | 424 | 218 | 528 | 423 |
| the shown change in a refresh (overview, review, moves, show) | 447 | 120 | 961 | 429 |
| a click while a refresh runs | 459 | 118 | 963 | 324 |
| a click while CI findings load | 229 | 120 | 1051 | 323 |

A request alone gets no faster; one that waits behind another answers about 2–4 times
faster warm. The extension's end-to-end run overlaps little, since the suite waits after each
press: with the same latency its wall time went from 227 s to 221 s (2026-12-01).

With reads let past the lock, one run answered `/show?…&ci=1` with a 500: a race to find
before step 5. Step 5 brings the benchmark back on a real setting of which requests take
the lock, not on patched internals.
