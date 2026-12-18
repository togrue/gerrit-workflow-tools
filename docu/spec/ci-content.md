# CI content

| | |
|--|--|
| **Status** | Implemented: [`ger ci`](commands/ci.md) and opt-in [`ger show --ci`](commands/show.md#ci-content). **Introduced findings** are computed only by `ger serve` (`GET /show` with `ci=1` and `stack=1` or `chain=1`: `ci_introduced` per commit) and the agent runbook (`GET /agent/runbook`), not by `ger ci` or `ger show`. |
| **Vocabulary** | [CONTEXT.md](../CONTEXT.md): **CI content provider**, **CI content**, **CI finding**, **introduced findings** |
| **Depends on** | Existing **CI links** / **CI strategy** ([gerrit-ci-strategies.md](../gerrit-ci-strategies.md)) |
| **Modules** | `core/ci/content.py` (shapes, provider seam) · `core/ci/service.py` (fetch, credentials, policy) · `core/ci/store.py` · `core/ci/findings.py` and its finder modules · `core/ci/_log.py` · `core/ci/_paths.py` · `core/ci/_jenkins.py` · `core/ci/http.py` · `render/ci_content.py` |

Purpose: a view of local + Gerrit state that includes *why* CI failed, so a human or agent can fix without hunting consoles. Expensive fetches stay off the default **Gerrit overlay** / `ger log` path.

---

## Layering

```
Checks / change messages
        │
        ▼
  CI strategy  ──►  CI links          (cheap; already in the overlay)
        │
        ▼
  CI content provider  ──►  CI content   (opt-in; host-keyed fetch + parse)
        │
        ├── provenance
        ├── CI findings
        └── optional body
```

| Layer | Keyed by | Owns |
|-------|----------|------|
| **CI strategy** | `ger.project` | Discover / rewrite URLs → **CI links** |
| **CI content provider** | URL host / pattern | Fetch + parse → **CI content** |

Do not merge the layers: auth and console URL shape are host properties; link discovery stays project-scoped.

**Not in the overlay.** Annotated stack / `ger log` keep names and links only. Content is a deliberate second hop.

**Built-in Jenkins.** A built-in provider implements the seam for Jenkins consoles. It is a replaceable adapter (fetch + ordered finders), not a concept in the domain model and not entangled with core types beyond **CI content** / **CI finding**. Custom providers live in the same `.ger/ci/registry.py` as custom link extraction.

**Provider contract** (`CiContentProvider`): an object with `id`, `matches(url) -> bool`, `cache_key(url) -> str` and `fetch(link, ctx) -> CiFetched`. Only `matches` and `fetch` are required: an entry without them is skipped with a warning; without `id` the class name is used, without `cache_key` the URL. `ctx` carries the HTTP seam (`ctx.http.get_text(url, headers=…)`) and the host's credential. Export them as `CONTENT_PROVIDERS = [...]` from `.ger/ci/registry.py` (local tier, then global); they are tried in order before the built-in Jenkins provider. Every tier's list is used, since providers match by URL, not by `ger.project`. A provider that raises becomes an error on that link's provenance. Template: [gerrit-ci-strategies.md § CI content providers](../gerrit-ci-strategies.md#ci-content-providers). Copyable example: [`example/hooks/ci/`](../../example/hooks/ci/).

The built-in Jenkins provider claims any `…/job/<name>[/job/<name>…]/<build>/…` URL, reads `api/json` (running? display name) and `consoleText`, both at once.

**Transfer.** Every link of every listed commit is fetched at once (a stack's builds do not queue behind each other), and a log is asked for gzip-compressed (`Accept-Encoding: gzip`), which a console log shrinks to a fraction of. The 32 MiB cap applies to the text, after inflating. While logs arrive, `ger ci` and `ger show --ci` show the bytes received so far on one stderr line (`Fetching CI logs: 12.3 MB from 2 logs`), only on a terminal, only once a fetch has taken over half a second, and erase it before printing. `ger serve` shows none: its stderr is the extension's log.

---

## CI content shape

One result per fetched **CI link**:

| Part | Role |
|------|------|
| **Provenance** | Final URL, build identity when known, provider id, fetched-at, truncated?, cache verdict, error if fetch/parse failed |
| **CI findings** | Normalized items: tool/kind, severity (`error` / `warning`), path, line (and column when known), message, fingerprint |
| **Body** | Raw log text, omitted or capped unless the caller asks for full |

Views are projections of this result, not separate provider APIs.

### Finding extractors (built-in Jenkins)

One provider; several content-driven finders, in order (pipeline output varies within a single log). Finders are grouped by the **shape** of what they read, not by tool, so a new tool is usually one more pattern in an existing shape:

| # | Shape | What the finder reads | Module |
|---|-------|-----------------------|--------|
| 1 | Test runner | The failed test, located by its own failure section | `core/ci/_findings_tests.py`, `core/ci/_findings_tests_jvm.py` |
| 2 | Block | A header line, and its place on a line nearby | `core/ci/_findings_blocks.py` |
| 3 | Located line | `path:line[:col]: severity: msg`, all on one line | `core/ci/_findings_located.py` |
| 4 | Build verdict | A build driver saying *that* a step failed; the generic fallback | `core/ci/findings.py` |

Each **CI finding** carries a tool/kind tag. Precise finders run before generic so lines are not double-counted: a line one finder claims is skipped by the later ones.

| Ecosystem | Tool | Kinds | Recognised |
|-----------|------|-------|------------|
| Python | `pytest` | `failed`, `error` | `FAILED` / `ERROR` summary lines, located by the raising frame of the `FAILURES` section; `detail` holds the `E` lines |
| | `ruff` | `lint`, `syntax`, `format` | the default block (`CODE msg`, then `--> path:line:col`), the concise `path:line:col: CODE msg`, `Would reformat: path` |
| | `pylint` | `convention`, `refactor`, `warning`, `error`, `fatal` | `path:line:col: C0116: msg (symbol)` and the parseable `path:line: [C0103, object] msg`; only `error` / `fatal` are errors |
| | `flake8` | `lint` | `path:line: [F401] msg` (its pylint-style format; the default `path:line:col: F401 msg` reads as `ruff`) |
| | `mypy` | `error`, `warning` | `path.py:line[:col]: error: msg`, with end positions and `--pretty` wrapping |
| | `python` | `error` | an uncaught `Traceback`: its last line, at the deepest frame outside installed packages |
| C / C++ | `cc` | `error`, `warning` | `file.c:line[:col]: error: msg` (C/C++/ObjC/CUDA extensions); `gcc:` / `clang: error:` driver lines |
| | `clang-format` | `format` | the same shape tagged `-Wclang-format-violations` |
| | `ld` | `error` | `undefined reference to …`, `multiple definition of …`, `ld:` / `collect2:` / `lld:` errors |
| | `cmake` | `error`, `warning` | `CMake Error at CMakeLists.txt:3 (command):` and the indented message; `Configuring incomplete` |
| | `gtest`, `ctest` | `failed` | `[  FAILED  ] Suite.Test`, located by `file:line: Failure`; the rows under `The following tests FAILED:` |
| | `ninja` | `error` | `FAILED: <target>` |
| Rust | `rustc`, `clippy` | `error`, `warning` | `error[E0308]: msg`, then `--> path:line:col`; clippy by its `clippy::` lint name |
| | `cargo-test` | `failed` | `test name ... FAILED`, located by the panic in its `---- name stdout ----` section; the first line of the panic is the message, the rest is `detail` |
| | `rustfmt` | `format` | `Diff in path:line:`, one finding per file |
| | `cargo` | `error` | ``could not compile `crate` `` |
| JavaScript | `tsc` | `error`, `warning` | `a.ts(12,5): error TS2322: msg` and the pretty `a.ts:12:5 - error TS2322: msg` |
| | `eslint` | `lint` | the default report: a file path, then `line:col  severity  msg  rule` rows |
| | `jest`, `node-test` | `failed` | `●` headings under `FAIL file`; the entries under `✖ failing tests:` |
| | `npm` | `error` | one finding per `npm error` / `npm ERR!` report: its code and first telling line |
| Java | `javac` | `error`, `warning` | `Foo.java:12: error: msg`, also behind a wrapper's tag (`[javac]`, `[WARNING]`); through Maven `[ERROR] /path/Foo.java:[12,5] msg`, where the path may hold spaces; the rows javac adds under it (source line and caret, `symbol:`, `location:`, `required:`, `found:`, `reason:`) are the finding's `detail` |
| | `junit` | `failed`, `error` | Surefire's `… <<< FAILURE!` test line, located by the stack frame in the test's class (else its `Failures:` / `Errors:` summary row); a message of several lines (a multi-line `assertEquals`) is read up to the first frame: its first line, joined to `Exception:` when that ends the line, is the message and the lines after it are `detail`; Gradle's `Class > test FAILED` |
| | `maven`, `gradle` | `error` | `Failed to execute goal …`, `Task :x FAILED` |
| Scala | `scalac` | `error`, `warning` | sbt's `[error] /path/Foo.scala:12[:5]: msg`, Scala 3's `-- [E007] … Error: path:line:col`, and through Maven `Foo.scala:12: warning: msg` |
| | `scalatest` | `failed` | `- name *** FAILED ***` and the `(File.scala:12)` line under it |
| | `sbt` | `error` | `[error] (Compile / compileIncremental) Compilation failed` |
| any | `generic` | `error`, `verdict` | `Error:` lines, make's own errors (`make: *** No rule to make target …`), non-zero exit statuses; what only restates that the build failed is kind `verdict`: the job's own verdict (`Build step '…' marked build as failure`, `Finished: FAILURE`) and make's echo of a failed recipe (`make[2]: *** [target] Error 1`). A `verdict` is a finding only where nothing else is found: then one finding, the first of them (of make's echoes, the innermost failed target). `make: *** Waiting for unfinished jobs` is never one |

npm, Maven, Gradle, sbt, Ninja and Make mostly *wrap* another tool: the finding worth reading comes from what they ran, and their own line only says which step failed.

**Line prefixes.** What a CI system puts in front of a tool's output is removed once, before any finder runs: ANSI escapes, Jenkins timestamper prefixes, the `[branch]` tag of a parallel pipeline stage, Docker BuildKit's `#12 3.4` step prefix. Maven and sbt lines are also found behind any text a wrapper put before their level tag. A build tool's own level tag (Maven's `[ERROR]`, sbt's `[error]`) stays, because it is the only severity those lines carry.

`find_ci_findings(text)` is public so custom providers can reuse the finders. `fingerprint` hashes tool, kind, path and message (no line numbers, no severity): the key **introduced findings** compare on (`introduced_fingerprints` in `core/ci/content.py`).

### Severity

Every finding is an `error` or a `warning`, by the tool's own ranking. A warning is rarely why the build failed, so it is listed below the errors and **collapsed**: one count line in human and Markdown output (`ger ci --warnings` lists them), a closed group in the *Change* view. JSON always carries every finding with its `severity`, and `collapse_warnings` per link.

Warnings are collapsed only when some error explains the failure. When the only errors are build verdicts (`generic`, `ninja`, `cmake`, `cargo`, `maven`, `gradle`, `sbt`), the warnings are the best lead there is and stay in view (`CiContent.collapse_warnings`). The agent runbook hands over what is in view, not the collapsed warnings.

### Finding paths

A log names files as the build agent saw them. Two steps make the same file read the same from any agent, so fingerprints compare and a finding can be opened:

1. **In the log.** A path under a workspace directory the log itself names (Jenkins' `Building in workspace …`, `Running on … in …`) is made relative to it. Pure text, part of `find_ci_findings`, and what the store keeps.
2. **Against the commit.** `CiContentService.fetch_each` with the commit each group of links belongs to resolves each path to a file of that commit (`git ls-tree`, once per commit): the longest tail of the logged path that is a tracked file. This covers `job@2`, container mounts, a checkout in a subdirectory, and paths logged relative to a subdirectory or by bare file name (when exactly one tracked file ends with it).

A file outside the repository is left as logged. So that a system header or an installed package is not taken for a file of ours, the directory a path is stripped of must be one several findings agree on, or the match must be more than a bare file name. When the commit is not in the local repository, only step 1 applies.

### While you fix it

A commit whose code moved on from the patchset Gerrit has (amended, or rebased with a change, so its votes are no longer about it: `last_pushed_votes`) keeps that patchset's **CI links** (`LogCommit.ci_patchset`): the findings are what the fix starts from. They raise no `ci-failed` attention, because nothing is known about the new code yet, and every view says whose they are. `CiContentService.fetch_for_commits` resolves their paths against the patchset's commit and maps each finding's line onto the local commit, by the same line mapping that re-anchors local comments (`map_commit_lines`, one blob diff per file):

- `ci_content[].patch_set`: the patchset CI built; `null` when the findings are about the commit shown.
- `findings[].line` is where the logged line sits now; `patchset_line` is the line CI logged when that differs; `line_changed` is true when the line itself was edited since (perhaps the fix), and `line` is then next to where it was.
- `lines_on_patchset` is true when the patchset's commit is not in this repository: the lines are the patchset's, unmapped, and paths are resolved against the local commit.

Human output adds `from patchset 2 (the last pushed), before your local changes` under the link and `README.md:13 (line 11 on patchset 2)` at a moved finding; `ger log -v` dims the build and adds `(patchset 2, before your local changes)`.

---

## Caching

Fetched logs can be megabytes; the Gerrit ChangeInfo cache is the wrong store.

1. The provider returns a **cache verdict** on the result: `none` | `findings` | `body`, plus a stable cache key (usually the final URL).
2. **Core** enforces policy: separate CI-content store, size budget / LRU, max body size to retain.
3. Typical finished Jenkins `…/job/…/<n>/console`: immutable → cache **findings**; cache **body** only when the verdict allows it *and* the body is under the size cap.
4. In-progress or floating "latest build" URLs, a build whose state could not be read, or a truncated log → `none` (built-in Jenkins: `body` only for a numbered build that has finished, with the whole log).

Provider decides *whether the response is safe to reuse*; core decides *whether we can afford to keep it*.

As built: one JSON file per entry under `~/.cache/ger/<host>/ci_content/`, keyed by provider id + parser fingerprint + `cache_key` (Jenkins: the build's base URL, so `console`, `consoleText` and `testReport` links share an entry). The parser fingerprint (`parser_fingerprint`) digests ger's own `core/ci/` modules and, for a provider from `.ger/ci/`, every `*.py` of its registry directory, each as the process loaded it: after an upgrade or an edit to a provider, findings parsed by the old code are a miss and the log is parsed again. Commits of one request that name the same link share one download. Budget 64 MiB, least recently used evicted first; bodies over 2 MiB are dropped and findings kept, so `--full` refetches them. Entries exist only for immutable content, so a hit is valid without a staleness check. `ger --refresh` skips reads; `ger cache clear` empties it.

---

## Credentials

Host-map style, not a single global Jenkins token key:

- `ger.ciCredential.<host>` = secret used by providers that match that host

The host is the link URL's hostname, lowercase and without port: `git config ger.ciCredential.ci.example.org bot:apitoken`. `user:token` is sent as HTTP Basic (Jenkins API tokens), anything else as a Bearer token. The secret goes to that server only: a redirect to another scheme, host or port is followed without it.

---

## Command: `ger ci`

Explicit expensive entry point. Default: **CI findings**, grouped by **CI link** label. Body on `-v` / `--full`.

```
ger ci [options] [CHANGEISH…]
```

| Behaviour | Choice |
|-----------|--------|
| Default output | Findings, grouped by link label; errors first, warnings as a count (`--warnings` lists them) |
| Full log | `--full` (or `-v` for a capped tail + findings; `--full` streams the entire body for agent search) |
| Machine / AI | `--json` is the contract; human and `--ai` markdown are projections |
| Multiple links | Fetch all; group by label |
| Fetch failure | **Hard** — non-zero if any link cannot be fetched or parsed, after printing every result |
| Targets | Changeish list or ranges, `--stack`; default `HEAD` (same resolution as `ger show`) |

`--full` and `-v` refetch a log whose body the store did not keep. `ger show` never carries a body.

---

## Command: `ger show` enrichment

| Behaviour | Choice |
|-----------|--------|
| Default | Off — comments and Gerrit status only |
| Opt-in | Settings default **and** flag override: `ger.showCiContent` + `--ci` / `--no-ci` |
| What is attached | **Findings only** (no body); warnings collapsed to a count as in `ger ci` |
| Fetch failure | **Soft** — keep Gerrit/comment output; report link + error in the CI section |
| JSON / `--ai` | Same findings embedded in the existing payload / markdown projection |

`ger log` stays unchanged (links/names only).

---

## AI-oriented output

- **JSON findings** are the stable contract for agents (`ger ci --json`; `ger show --json` when CI content is on).
- Markdown / human text: change identity → findings grouped by label → optional short excerpt only where a command already includes body.
- Agents that need to grep the raw log use `ger ci --full` (stdout), not `ger show`.

---

## Not covered

| Item | Notes |
|------|-------|
| Default overlay / `ger log` fetching | Too expensive |
| Attention / `ger edit` stops | Verified / Checks-based; CI content and introduced findings do not change them |
| Project-keyed provider matching | Providers match by URL host/pattern only (parse diversity is handled by finders, not by project keys) |

---

## Locked decisions (reference)

1. Name: **CI content provider**
2. `ger show` opt-in: Settings + flag
3. `ger show` attaches findings only
4. `ger ci`: findings by default; body on `-v` / `--full`
5. One result: provenance + findings + optional body
6. Match providers by URL host/pattern
7. Extend `.ger/ci/`; built-in Jenkins behind the seam
8. Multiple links: fetch all, group by label
9. Findings uncapped in practice; body capped; `--full` escape hatch
10. Host-map credentials (`ger.ciCredential.<host>`)
11. Soft fail in `show`, hard in `ci`
12. Provider cache verdict; core size budget / separate store
13. Ordered finders inside the built-in provider
14. JSON findings as the AI contract
15. CLI entry points are `ger ci` and `ger show`

---

## See also

- [gerrit-ci-strategies.md](../gerrit-ci-strategies.md) — **CI links** today
- [`example/hooks/ci/`](../../example/hooks/ci/) — copyable custom strategy + content provider
- [spec/commands/show.md](commands/show.md) — current `ger show`
- [SPEC.md](../SPEC.md) — command registry
- [commands/ci.md](commands/ci.md) — `ger ci` options, output, exit codes
- [tests/ci-bench/README.md](../../tests/ci-bench/README.md) — Jenkins bench for the built-in provider
- [future/ci/](../future/ci/README.md): introduced findings in the CLI and in attention
