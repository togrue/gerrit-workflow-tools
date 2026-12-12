# Architecture overview

How **`ger`** is structured, which module owns each concept, and how data flows between layers. Command behavior: [spec/commands/](spec/commands/). Vocabulary: [CONTEXT.md](CONTEXT.md).

---

## Repository layout

| Path | Role |
|------|------|
| `src/gerrit_workflow_tools/` | All application code (Python package) |
| `src/gerrit_workflow_tools/cli/` | The command line: dispatcher (`main.py`), shared runtime and flags, and what commands ask at the terminal |
| `src/gerrit_workflow_tools/cli/commands/` | One module per shipped command |
| `src/gerrit_workflow_tools/core/` | Domain logic, one package per concept (stack, rewrite, push, review, comments, attention, CI, reviewers, checkout, git, config, extensions); the run context at its root |
| `src/gerrit_workflow_tools/core/gerrit/` | Gerrit REST client, the SQLite cache (`cache/`), service orchestration, change resolution |
| `src/gerrit_workflow_tools/render/` | Terminal formatting for commit rows, status tokens and comments |
| `src/gerrit_workflow_tools/server/` | `ger serve`: the local HTTP service over core |
| `contrib/completion/ger.bash` | Shipped bash completion script |
| `docu/` | User guides, specs, this document |
| `tests/` | Unit tests (default `pytest` run) |
| `tests/integration/` | Docker + real Gerrit tests (opt-in) |
| `scripts/` | Dev helpers (e.g. remote test sync) |
| `vscode/` | The VS Code extension: a client of `ger serve` (TypeScript, its own build) |

Entry point: `pyproject.toml` registers `ger = gerrit_workflow_tools.cli.main:main`.

---

## Layer model

```mermaid
flowchart TB
  subgraph entry [Entry]
    ger[cli/main.py]
  end

  subgraph cli [CLI layer — cli/]
    common[cli/common.py · cli/args.py]
    commands[cli/commands/: log · show · push · edit · …]
    serve_cmd[cli/commands/serve.py]
    prompts[cli/push/ · cli/rebase/ · what commands ask]
  end

  subgraph clients [Clients of the service]
    vscode[VS Code extension · vscode/]
  end

  subgraph local_service [Local service, the daemon — server/]
    httpd[httpd.py · token, loopback, request lock]
    api[api.py · routes, one run context per request]
    endpoints[views.py · _actions.py · _diff_views.py]
    activity[activity.py · activity sequence]
  end

  subgraph presentation [Presentation — render/]
    render[render/commit_row.py · render/status_fmt.py · render/comments.py]
    highlight[render/summary_highlight.py]
  end

  subgraph core [Core domain — core/, one package per concept]
    stack[stack/ · local stack, ready boundary, annotated stack]
    status[attention/ · review/ · comments/]
    rewrite[rewrite/ · checkout/ · rebase, reorder, reword]
    config[config/]
    git[git/ · git/run.py runs every git]
    reviewers[reviewers/]
    push_core[push/ · show.py]
    ci[ci/]
  end

  subgraph gerrit [Gerrit integration — core/gerrit/]
    resolution[change_resolution.py · stack_resolution.py · stack_context.py]
    service[service.py]
    rest[rest.py]
    cache[cache/store.py · paths.py]
    view[change_view.py]
    events[event_stream.py · event_source.py]
  end

  subgraph external [External systems]
    git_repo[(Local git repo)]
    gerrit_api[(Gerrit REST API)]
    gerrit_ssh[(Gerrit event stream · ssh)]
    sqlite[(SQLite cache)]
    ci_server[(CI server · Jenkins API and logs)]
  end

  ger --> commands
  ger --> serve_cmd
  serve_cmd -- starts --> httpd
  vscode -- starts ger serve --> serve_cmd
  vscode -- HTTP + token --> httpd
  httpd --> api --> endpoints
  endpoints --> core
  endpoints --> render
  events --> gerrit_ssh
  events -- invalidates --> cache
  events -- raises --> activity
  commands --> common
  commands --> core
  commands --> presentation
  commands --> prompts
  core --> gerrit
  service --> rest
  service --> cache
  rest --> gerrit_api
  cache --> sqlite
  ci --> ci_server
  stack --> git
  config --> git
  git --> git_repo
```

| Layer | Location | Responsibility |
|-------|----------|----------------|
| **Entry** | `cli/main.py` | Lazy command dispatch, global `--refresh` → `GER_CACHE_REFRESH`, `GER_TRACE` (`call_trace.run_traced`) |
| **CLI** | `cli/`: `cli/commands/`, `cli/common.py`, `cli/args.py`, `cli/push/`, `cli/rebase/` | Argparse, exit codes, stderr/stdout UX, logging/color init, interactive push prompt, `GIT_SEQUENCE_EDITOR` wrappers |
| **Presentation** | `render/` | Column layout, ANSI color and hyperlinks (`render/style.py`), subject highlighting |
| **Service** | `server/` | A peer of the CLI layer: HTTP in, core call, JSON out. Imports core, `render/` JSON builders and `cli.common.failure_exit`; nothing imports it but `cli/commands/serve.py` |
| **Core** | `core/` (except `core/gerrit/`) | Stack math, config, Change-Id rules, status model, git subprocess wrapper |
| **Gerrit integration** | `core/gerrit/` | REST HTTP, caching, batch fetch, changeish resolution, `GerritService` |
| **External** | git, Gerrit server, CI server (Jenkins), `~/.cache/ger/` SQLite | Persistent state and I/O |

**Two ways into core, one model.** A command is a process that lives for one run and calls core
directly. The **local service** (`ger serve`, the daemon) is a long-running process, one per
checkout, started by its client; it calls the same core functions, once per request. Neither
goes through the other: a command never needs a running service, and both read the same
per-host Gerrit cache, so they give the same answers. Details:
[the local service](#11-the-local-service-ger-serve); where this is going:
[target architecture](#target-architecture).

### Rules

Enforced by [`tests/test_architecture.py`](../tests/test_architecture.py), which runs in the pre-commit hook:

- `core/` imports only `core/`, and never prints or prompts.
- The substrate (`core/git/run.py`, `core/config/settings.py`, `core/config/_listing.py`, `core/config/keys.py`, `core/config/write.py`, `core/call_trace.py`, `core/stack/changeish.py`, `core/stack/change_id.py`) imports nothing above itself.
- `render/` does not import `cli/`.
- A command module is imported only by `cli/main.py` and `cli/bash_completion_generator.py`.
- No module imports another module's `_private` name.
- One owner per concept: git runs through `core/git/run.py` (ssh, for the event stream, only in `core/gerrit/event_source.py`), commit rows are read by `core/stack/local_stack.py`, `HttpGerritRest` is built by `GerritService` (on first use) plus the few owners the test names, and a `GerritService` only by `RunContext.open`.
- Every command builds its runtime with `init_cli_runtime` and wraps its body in `run_cli_command`. `cli/commands/bash_completion.py` is exempt: it runs from shell startup and must not load `core/`.
- A package's **interface**, the names modules outside it import from it, is pinned per package and only shrinks: a deep package does much behind few names. A module only its own package uses is private (its file name starts with an underscore), and no other package imports it. A package's `__init__.py` re-exports nothing, so a command loads only the modules it uses.
- Modules stay at or under 800 lines, loose on purpose: a tight cap only splits one concept over several files. Larger ones are pinned at their size and only shrink; so do counts of `# noqa` for Ruff's function-size rules (C901, PLR0912, PLR0913, PLR0915). The totals of other `# noqa` codes and of `# type: ignore` per tree may only go down as well. What the tests cannot see, a periodic [rules review](rules-review.md) looks for.

Each rule's known exceptions are listed in the test and tied to an item in the [consolidation backlog](#consolidation-backlog).

---

## Information flows

### 1. Command dispatch

```mermaid
sequenceDiagram
  participant User
  participant ger as cli/main
  participant cmd as cli_&lt;command&gt;
  participant common as cli/common

  User->>ger: ger [--refresh] &lt;command&gt; [args]
  opt --refresh
    ger->>ger: GER_CACHE_REFRESH=1
  end
  ger->>cmd: lazy import + main(args)
  cmd->>common: init_cli_runtime (logging, color, run context)
  cmd->>common: run_cli_command (errors → exit codes)
```

Every command module owns its argparse schema, builds its runtime with `init_cli_runtime` — which returns the **run context** (`core/run_context.py`: its repository — cwd, `Settings`, worktree, **working branch** — and the Gerrit service) and is the one place `ger --refresh` is read — and wraps its body in `run_cli_command` — the only place errors map to exit codes ([spec/exit-codes.md](spec/exit-codes.md)).

---

### 2. Configuration and git substrate

Most commands eventually read git config or invoke git:

```mermaid
flowchart LR
  cmd[CLI command]
  config[core/config/settings.py · Settings]
  state[core/git/state.py]
  git[core/git/run.py]
  repo[(git repo)]

  cmd --> config
  cmd --> state
  cmd --> git
  state --> config
  config --> git
  state --> git
  git --> repo
```

`config/settings.py` holds **settings only**. A command builds one immutable `Settings` at its entry point (`init_cli_runtime`, or `Settings.from_cwd(cwd)`) from a single `git config --list --show-scope`, then passes it down; there is no process-wide cache and nothing to invalidate (`ger serve` keeps its snapshot across requests only while a stat shows its files unchanged: `SettingsReuse`). Values answer with `get`; the winning file scope answers with `scope` (`local` / `global` / …). A key that moved to `ger.*` falls back to its old name (`config_keys.LEGACY_KEYS`) and logs one deprecation warning per key. Keys like `ger.webUrl`, `ger.remote`, `branch.*.gerTarget`, and `ger.stopPattern` drive downstream behavior. See [Configuration.md](Configuration.md).

`git/state.py` answers what the repository currently looks like — branch, HEAD, upstream, and the Gerrit push destination; `rewrite/rebase_state.py`, one step above it, answers whether a rebase is underway and what that means for the next command. It may read settings; `config/settings.py` never queries repository state, so the dependency runs one way.

`git/upstream.py` knows which upstream a branch should have: what its reflog says it was created from, else the nearest branch of the Gerrit remote (one `for-each-ref` measures them all), plus the upstreams picked before; and it sets one. `cli/upstream_interactive.py` prompts with that suggestion when a branch lacks `@{upstream}`: up front in log, push, edit, rebase, change-id, sha and `show --stack`, and for every command through `run_cli_command`, which asks when a `NeedsUpstreamError` (raised by `missing_upstream_error`, and by `resolve_stack_context` as `NoDestinationBranchError`) reaches it and runs the command again. `ger serve` offers the same suggestion through `GET /stack/upstream`.

---

### 3. Local stack inspection

The **local stack** is commits in `upstream_tip..HEAD` (or an explicit `REV_RANGE`).

```mermaid
flowchart LR
  cmd[commands/log · commands/push · commands/edit · …]
  stack[core/stack/local_stack.py]
  ready[core/stack/ready.py]
  cid[core/stack/change_id.py]
  git[core/git/run.py]

  cmd --> stack
  cmd --> ready
  stack --> git
  ready --> stack
  push[commands/push] --> cid
  cid --> git
```

| Step | Module | Output |
|------|--------|--------|
| Resolve upstream tip | `stack.upstream_tracking_tip_and_display` | `(sha, display_name)` |
| List commits | `stack.commits_in_range` | `list[Commit]` (sha, subject, body, footer value) |
| Ready boundary | `ready_calc.compute_ready` | push range before stop pattern / first Change-Id error |

---

### 4. Gerrit overlay (log, show, rebase enrichment)

Read-only commands overlay Gerrit state on local commits:

```mermaid
sequenceDiagram
  participant CLI as commands/log / commands/show / rebase/enricher
  participant Stack as stack/local_stack.py
  participant Svc as GerritService
  participant Res as stack_context
  participant REST as rest.py
  participant Cache as cache/store.py
  participant Status as gerrit_change_status
  participant Attn as attention
  participant Render as render/

  CLI->>Stack: get_stack_snapshot / commits_in_range → Commit rows
  CLI->>Svc: from_cwd() / fetch_gerrit_data(commits)
  Svc->>Res: resolve_stack_context, build_triplet
  Svc->>Cache: get/put change payloads
  Cache-->>Svc: cache hit/miss
  Svc->>REST: batch project:P (change:I OR …) on miss
  REST-->>Svc: ChangeInfo JSON (all branches)
  Note over Svc: alias to target-branch triplets
  Svc->>Status: overlay_code_facts (one git batch), then build_log_commit per row
  Svc->>Status: parallel follow-ups (comments, checks, reviewers)
  Svc-->>CLI: list[LogCommit]
  CLI->>Attn: annotate_attention
  CLI->>Render: oneline_body, status tokens (map attention_reasons to text)
```

**Shared pipeline:** `GerritService.fetch_gerrit_data` is the local-stack enrichment entry point used by `ger log`, `ger show`, and the rebase enricher. `GerritService.fetch_review_chains` is the query-driven sibling used by `ger inbox` — it must not resolve stack context.

**Annotated stack:** `core/stack/annotated.py` composes the local stack, the overlay and attention. `annotate(rows, service=…, cwd=…)` serves callers that already have rows (`ger log`, `ger show`, the rebase enricher); `load_annotated_stack(run, rev_range, …)` serves callers that start from a revision range (`ger log`, `ger edit --first-attention-commit`); with none it loads the run's local stack, the **rebasing stack** while a rebase is underway (`AnnotatedStack.rebase`), which `ger log` and `GET /stack` both show. `load_stack_overview` is that answer whole (`StackOverview`): the annotated stack with the ready boundary's verdict (`blocked`, `ready`), the rebase underway and how far the upstream moved, each computed once; `ger log` and `GET /stack` both take it. It neither prints nor prompts.

**Fetch ≠ identity:** the overlay batch-loads with compact `project:P (change:I1 OR …)` queries (no `branch:` in the query). Client-side aliasing binds each requested target-branch triplet to the matching `ChangeInfo` row; other-branch duplicates stay cached under their own ids and are ignored for overlay status. Multi-branch **resolution notes** for `ger log` are derived from the local cache, with no per-Change-Id re-query.

**Status model:** `stack/change_status.py` defines `LogCommit` and the patchset states. `attention/reasons.py` owns the **attention** verdict (`determine_attention()`, `ci_failed()`, chain-blocking) and how urgent each reason is (`REASON_SEVERITY`, `attention_severity()`, served as `severity` beside every `attention_reasons`); somebody's change that waits on your review is seen as yours to review (`as_your_review()`), not as its author's; the exit code, edit-attention walks, the trailing hints and the inbox all read `attention_reasons`, and render (and the VS Code extension) only maps reasons to text. `attention/cursor.py` / `attention/edit_walk.py` own the **attention cursor** and resume/next/first selection for `ger edit` / `show` / `sha`.

**Rendering:** `render/commit_row.py` (full rows for log/show) and `render/status_fmt.py` (compact tokens for rebase todo lines) both consume `LogCommit`.

---

### 5. Changeish resolution

Any input that might mean “a commit or Gerrit change” flows through one grammar and one resolver:

```mermaid
flowchart TB
  input[changeish: git ref · Change-Id · triplet · change:N · URL · q:query]
  classify[core/stack/changeish.py · parse]
  stack_ctx[stack_context.resolve_stack_context]
  resolve[change_resolution.resolve_changeish]
  stack_resolve[stack_resolution.resolve_stack_changeish]
  rest[GerritRest queries]
  output[Resolution: local_sha + SelectedChange + note]

  input --> classify
  classify --> resolve
  classify --> stack_resolve
  stack_ctx --> resolve
  stack_resolve --> resolve
  resolve --> rest
  resolve --> output
```

| Consumer | Module | Use |
|----------|--------|-----|
| `ger resolve` | `cli/commands/resolve.py` | Inspect resolution only (no side effects) |
| `ger show` | `core/show.py` → `resolve_show_commit_row` | Pick one commit row, then enrich |
| `ger fix`, `ger edit`, `ger reword`, `ger rebase` | `resolve_stack_changeish` | Map a changeish to a commit in the local stack. `require_in_stack` is the one axis on which they differ ([ADR-0003](adr/0003-ger-fix-targets-the-local-stack.md)) |
| `ger log` | `core/stack/annotated.py` | Resolution notes per Change-Id |
| `ger push` | `cli/commands/push.py`, `core/push/plan.py` | Push plan, then triplets for REST via `core/reviewers/after_push.py` |

Stack context (`project`, `target_branch`, `push_branch`) comes from `git/state.py` + `gerrit/project_id.py`, over a `Settings`. Contract: [spec/change-and-commit-identifiers.md](spec/change-and-commit-identifiers.md).

---

### 6. Push pipeline

```mermaid
sequenceDiagram
  participant User
  participant Cmd as commands/push
  participant Push as core/push
  participant Ready as ready_calc
  participant Git as git push
  participant Rev as push_reviewers

  User->>Cmd: ger push
  Cmd->>Push: prepare
  Push->>Ready: compute_ready
  alt push refusal
    Push-->>Cmd: refusal
    Cmd->>User: print refusal
  else push plan
    Push-->>Cmd: plan
    opt reviewers edited
      Cmd->>User: prompt
      Cmd->>Push: revise
    end
    Cmd->>User: preview once, then status line
    Cmd->>Push: execute
    Push->>Git: git push
    opt lazy or overwrite
      Push->>Rev: apply reviewers
    end
  end
```

`core/push/plan.py` returns a push plan or a push refusal and accepts a revised plan when reviewer options change. `execute` is the only call that runs `git push`. The confirm loop stays in the command ([ADR-0008](adr/0008-push-confirm-loop-stays-in-the-command.md)): it and the prompts it calls (`-i`, the options line, the Y/n/r question, the save-reviewers question) live in `cli/push/confirm.py`, and what they show (commit list, boundary notice, status line) in `cli/push/preview.py`. Push-specific UI lives in `cli/push/_input_line.py` (line editor state) and `cli/push/_input_prompt.py` (prompt-toolkit). Reviewer catalog/completion: `cli/push/_reviewer_catalog.py` (its caches in `cli/push/_reviewer_job_caches.py`), `core/reviewers/completion.py`, `core/reviewers/validation.py`. The refspec segments those lines edit are `refspec_option_segments` in `core/push/options.py`.

---

### 7. Git mutation commands

| Command | Flow |
|---------|------|
| **`ger edit` / `ger reword`** | Resolve REV via `resolve_stack_changeish` → set `GIT_SEQUENCE_EDITOR=rebase_sequence_editor` → `git rebase -i` |
| **`ger rebase`** | Compute onto ref: `REV`, `--onto-remote`, else where the stack sits (`stack.rewrite_base`) → set `GIT_SEQUENCE_EDITOR=rebase/enricher` → `git rebase -i` (enricher fetches Gerrit data, then opens real editor) |
| **`ger fix`** | `resolve_stack_changeish` → `git commit --fixup` |
| **`ger change-id --fix`** | `commit-tree` message rewrite using `change_id` helpers |
| **`ger push`** | See push pipeline above |

`ger edit --first-attention-commit` uses `load_annotated_stack`, so it applies the same attention rules as `ger log`.

---

### 8. Cache and refresh

```mermaid
flowchart LR
  refresh[ger --refresh / GER_CACHE_REFRESH]
  svc[GerritService.refresh]
  cache[GerritCache SQLite]
  rest[rest.py HTTP]

  refresh --> svc
  svc --> cache
  svc --> rest
  cache --> rest
```

`ger cache` (`cli/commands/cache.py`) inspects or clears the SQLite DB. Paths: `core/gerrit/paths.py`. Cache-only / offline operation is a **trust window** policy on `GerritService`, not another `GerritRest` ([ADR-0001](adr/0001-offline-is-a-trust-window-not-a-gerritrest.md)).

---

### 9. The Gerrit seam

**`GerritRest`** (`core/gerrit/rest.py`) is the seam: single-round-trip Gerrit operations. Chunking, `OR` batching, triplet aliasing, the SQLite cache and parallelism all sit *above* it; the batched queries live in `core/gerrit/change_queries.py`. It carries no `cwd`, and it has no raw-path escape hatch ([ADR-0002](adr/0002-no-raw-path-escape-hatch-on-gerritrest.md)).

| Implementation | Use |
|----------------|-----|
| `HttpGerritRest` | Talks to a real Gerrit over HTTP; credentials resolved at construction |
| `ChangeStore` (`tests/change_store.py`) | Answers from ChangeInfo payloads, with stateful writes. Test-only — nothing in `src/` constructs one |

Commands take a `gerrit` keyword argument and pass it to `init_cli_runtime`; the run context's `gerrit` is the command's one service, and core functions that ask Gerrit take the run. `RunContext.open` is the single construction path: the rebase enricher, a process of its own, opens its run the same way. The service builds its `HttpGerritRest` and opens its cache on first use, so work that never asks Gerrit (a purely local `resolve_stack_changeish`) never needs `ger.webUrl`. Deliberate exceptions: `cli/commands/fetch_api.py` (GETs a raw path from the real server by purpose) and `cli/push/_reviewer_catalog.py` (background worker in the push prompt, [ADR-0006](adr/0006-push-prompt-gerrit-io-is-background.md)).

---

### 10. CI content (`ger ci`, `ger show --ci`)

```mermaid
flowchart LR
  links[CiLink rows · overlay]
  svc[core/ci/service.py]
  prov[CI content providers · .ger/ci CONTENT_PROVIDERS · ci_jenkins]
  find[core/ci/findings.py · finders by shape]
  paths[core/ci/_paths.py]
  http[core/ci/http.py]
  store[(ci_content store)]
  render[render/ci_content.py]

  links --> svc
  svc --> store
  svc --> prov
  prov --> http
  prov --> find
  svc --> paths
  svc --> render
```

A second, opt-in hop after the overlay: the overlay stops at **CI links**; `CiContentService` matches each link to a provider by URL, passes it `ger.ciCredential.<host>`, and turns what comes back into one `CiContent` (provenance, findings, optional body). The provider's cache verdict says what is safe to reuse; `CiContentStore` decides what it can afford to keep. Failures are recorded per link, never raised: `ger ci` turns them into a non-zero exit, `ger show` reports them inline. The store keeps findings as the log named them; `CiContentService` resolves their paths to the files of the commit that asks (`core/ci/_paths.py`), so one build reads the same from any build agent. Design: [spec/ci-content.md](spec/ci-content.md).

### 11. The local service (`ger serve`)

```mermaid
flowchart LR
  client[VS Code extension · vscode/]
  httpd[server/httpd.py · token, loopback, errors]
  api[server/api.py · routes, per-request context]
  ends[server/views.py · server/_actions.py · server/_vote.py]
  core[core/ · inbox, annotated stack, show, review checkout, reorder]
  json[render/ JSON builders]

  client --> httpd --> api --> ends
  ends --> core
  ends --> json
```

The long-running caller core was kept terminal-free for. An endpoint is a command without a terminal: it parses a request, calls the core function the matching command calls, and returns the JSON that command prints with `--json` (`render/show_json.py`, `render/review_json.py`). `GerApi.handle` is transport-free, so tests drive endpoints without a socket.

Each request gets a fresh `Context` over its own **run context**: a new read of the repository, because it changes between requests; nothing process-wide needs clearing ([ADR-0014](adr/0014-memos-live-on-the-run.md)). Its `Settings` snapshot is the previous one while a stat shows every configuration file unchanged (`SettingsReuse`, [ADR-0015](adr/0015-serve-keeps-settings-while-their-files-are-unchanged.md)). `refresh=1` is the run's refresh flag. Requests are serialised because a request may move the working tree under another. Failures map to HTTP statuses through `cli.common.failure_exit`, so the error code a client sees is the exit code's name. Contract: [spec/commands/serve.md](spec/commands/serve.md).

When it can, the service also follows Gerrit's **event stream** (`core/gerrit/event_stream.py`, over `core/gerrit/event_source.py`): one background reader applies each event to the Gerrit cache under the request lock (dropping that change's rows, ADR-0012) and raises the **activity sequence** (`server/activity.py`) that clients long-poll. Without it nothing changes but the sequence, which then never moves.

---

## Module catalog

One row per module, by package-relative path. **Owns** is the concept the module is the single home for: extend it rather than writing a second copy. [`tests/test_docs.py`](../tests/test_docs.py) fails when a module is missing here or a listed one no longer exists.

### Command line (`cli/`)

The command line: the dispatcher, the shared runtime and flags, one module per command, and the questions commands ask at the terminal.

| Module | Owns |
|--------|------|
| `cli/args.py` | The argparse groups several commands share, one definition per flag, and the help-text style: `add_output_format_args` (`--json` / `--format` / `--ai`, read back by `output_format`), `add_message_args` (`-m` / `-F`, read back by `read_message`), `add_change_option`, `changeish_help`, `add_color_args`, `add_verbose_and_debug_log_args`, `add_follow_merges_args` |
| `cli/attention.py` | Shared CLI helpers for `--first-attention` / `--next-attention` queries and the attention cursor (`--cursor`, `--cursor-history`, `--set-cursor`) |
| `cli/bash_completion_generator.py` | Bash completion generated from live argparse definitions |
| `cli/common.py` | Shared runtime: `ExitCode`, `init_cli_runtime` (the run context; `refresh_requested`), `run_cli_command`, `failure_exit` (which failure is worth which code), `may_prompt` (whether a command may ask), `require_prompt` (the one answer, exiting non-zero, when a required prompt has nobody to ask), `say_cancelled` (the one word for a declined prompt), `confirm_publish` (the one publish confirmation: `-y`, a prompt, or exit non-zero without one) |
| `cli/debug_log.py` | Diagnostic logging for `--debug-log`: `configure_logging` (package log level, the call trace) |
| `cli/main.py` | Dispatcher: the command registry `_COMMANDS`, aliases, global `--refresh` |
| `cli/notes.py` | Transparency notes on stderr, dimmed: `print_note`, `print_resolution_note` (how a changeish resolved) |
| `cli/_registry_trust_prompt.py` | `settle_registry_trust`: before a command runs, asks whether untrusted project registries may run, or warns that they will not |
| `cli/review_vote.py` | What `ger review --vote` lists and asks (`vote`): your drafts and the votes, per change; core plans and sends |
| `cli/terminal.py` | Asking at the terminal: whether the CLI can ask (`stdin_is_terminal`, `prompt_toolkit_can_run`: Windows `NUL` is no console; `assume_yes`: `GER_ASSUME_YES`) and the plain questions every prompt's reply is parsed by (`ask_choice`, `confirm`) |
| `cli/upstream_interactive.py` | Prompting for a missing upstream with `core/git/upstream.py`'s suggestion: `require_branch_upstream` up front, `ask_for_needed_upstream` from `run_cli_command` |

### Commands (`cli/commands/`)

One module per ger command: parse its arguments, call core, render the answer. cli/main.py dispatches to them by name.

| Module | Owns |
|--------|------|
| `cli/commands/bash_completion.py` | `ger bash-completion` |
| `cli/commands/cache.py` | `ger cache` |
| `cli/commands/change_id.py` | `ger change-id` |
| `cli/commands/checkout.py` | `ger checkout`: the update question |
| `cli/commands/ci.py` | `ger ci` |
| `cli/commands/comment.py` | `ger comment` |
| `cli/commands/config.py` | `ger config`: temp-file key=value editor for ger settings |
| `cli/commands/edit.py` | `ger edit`, `ger reword` |
| `cli/commands/fetch_api.py` | `ger fetch-api` (debug) |
| `cli/commands/fix.py` | `ger fix` |
| `cli/commands/inbox.py` | `ger inbox` |
| `cli/commands/log.py` | `ger log` |
| `cli/commands/push.py` | `ger push` |
| `cli/commands/rebase.py` | `ger rebase` |
| `cli/commands/reply.py` | `ger reply` |
| `cli/commands/resolve.py` | `ger resolve` |
| `cli/commands/review.py` | `ger review` |
| `cli/commands/serve.py` | `ger serve`: start the local service, print where it listens |
| `cli/commands/setup.py` | `ger setup` |
| `cli/commands/sha.py` | `ger sha` |
| `cli/commands/show.py` | `ger show` |
| `cli/commands/vscode.py` | `ger vscode install`: put the bundled VS Code extension (or one built from the checkout) into the editor |

### What ger push shows and asks (`cli/push/`)

What ger push shows, asks and reports: the preview, the confirm loop with its push-options line and prompt, the reviewer catalog behind it, and the outcome.

| Module | Owns |
|--------|------|
| `cli/push/confirm.py` | What `ger push` asks: the confirm loop (ADR-0008), the push-options line, the Y/n/r question, `-i`, saving reviewers |
| `cli/push/_input_line.py` | Push options line: parsing and formatting |
| `cli/push/_input_prompt.py` | Interactive push UI (prompt-toolkit) |
| `cli/push/options_history.py` | Push-options history per Gerrit host and project, and Up/Down recall |
| `cli/push/outcome.py` | What `ger push` reports once `git push` ran (git's own output, errors, what it assigned, what it set over REST), or why it refused |
| `cli/push/preview.py` | What `ger push` shows before it pushes: commit list, boundary notice, status line, the dry run |
| `cli/push/_reviewer_catalog.py` | The push prompt's background worker for reviewer discovery and soft validation: queue, rate limit, warmup ([ADR-0006](adr/0006-push-prompt-gerrit-io-is-background.md)); what a validation answer means is `core/reviewers/validation.py`, its per-key caches are `cli/push/_reviewer_job_caches.py` |
| `cli/push/_reviewer_job_caches.py` | The reviewer catalog's per-key caches of Gerrit answers (`PrefixCompletionCache`, `ReviewerStatusCache`): results plus the generation and queued/in-flight bookkeeping that keeps stale answers out; no locking, no I/O |

### Running git rebase from a command (`cli/rebase/`)

Running git rebase and reword from a command: the history-rewrite checks, the sequence editors git runs, and what a command says at a stop.

| Module | Owns |
|--------|------|
| `cli/rebase/enricher.py` | `GIT_SEQUENCE_EDITOR`: annotate the rebase todo with Gerrit status |
| `cli/rebase/reword_run.py` | Rewording a commit from a command (`ger reword`, `ger edit --reword`), with no rebase: the message from the user's editor (`message_from_editor`), the reword itself through `core/rewrite/reword.py`, and what it says once done (`reword`) |
| `cli/rebase/run.py` | Running `git rebase` from a command: `require_history_rewrite` before, `run_interactive_rebase` / `go_on_with_rebase` (refused first by `rebase_next_step.go_on_refusal`, of the stop `rebasing_stack.stopped_rebase` reads) and the conflict next step after; git's own advice kept off its stderr (`_git_rebase`, the one way a command runs a rebase the user sees) |
| `cli/rebase/sequence_editor.py` | `GIT_SEQUENCE_EDITOR`: patch one `pick` line for `ger edit` |

### Core root (`core/`)

The domain: one package per concept, and at its root what every package uses (the run context, the repository, usage errors, words, the call trace).

| Module | Owns |
|--------|------|
| `core/call_trace.py` | git/Gerrit/CI call timing and response sizes (`record_call`): for `--debug-log`, as text (`format_call_trace_summary`; `cli.common.print_call_trace_summary` prints it), and per piece of work (`collect_calls`: a `ger serve` request, a command under `GER_TRACE`, `run_traced`), as JSON (`call_trace_json`), a job started with `submit_in_context` counting to its caller; `set_call_observer`, the hook `ger serve --profile` listens on |
| `core/editor_extension.py` | The VS Code extension that goes with ger: the one a release bundles (`bundled_extension`), a checkout's sources (`source_extension`) and packaging them (`build_extension`), the editor's CLI (`find_editor_cli`), and installing it |
| `core/http_connect.py` | Opening connections to a host with several addresses: `connect` races them and remembers the one that answered, `urlopen` uses it and follows a redirect to another origin without the credentials, and why a connection failed, in a few words (`why_unreachable`) |
| `core/repository.py` | The repository a run works in, each answer read once for the run: `Repository` (its `worktree`, `working_branch`, `stack_branch`, `root` and **stack context**, `stack`) |
| `core/run_context.py` | The **run context**: `RunContext` (the repository and the Gerrit service of one command run or one request; `run.cwd`, `run.settings`, `run.worktree` and `run.stack` read through them) |
| `core/show.py` | `ger show` row resolution, including remote-only changes; `load_shown_commits` (overlay, comment chains and CI content per target; a change that waits on your review leads with that) |
| `core/usage.py` | `UsageError`: the command cannot run as asked (bad input, or a state it refuses to start from), exit `USAGE`; `Refusal`: ger will not go on without the user's decision (`ReviewRefusal`, `CheckoutRefusal`, `ReorderRefusal`), exit `REFUSED`, HTTP 409 |
| `core/words.py` | How a count is said, for core's messages and render's lines alike: `counted` (`1 draft`, `2 drafts`; never `draft(s)`) and `plural` (the noun alone) |

### Local stack (`core/stack/`)

The local stack and how it stands on Gerrit: its commits, Change-Ids and changeishes, the ready boundary, and the annotated stack.

| Module | Owns |
|--------|------|
| `core/stack/annotated.py` | Annotated stack: local stack + Gerrit overlay + attention; the stack overview `ger log` and `GET /stack` answer from (`load_stack_overview`), with what `ger push` would upload (`StackOverview.to_upload`) and the stack's next steps (`StackOverview.next_steps`: `NextStep`, `NextStepKind`) |
| `core/stack/annotated_targets.py` | Commits named on the command line (`ger show`, `ger ci`) judged as the local stack sees them: within the whole stack, and merged when the upstream contains them (`annotate_targets`, `local_stack_or_none`) |
| `core/stack/change_id.py` | Change-Id footer: `parse_change_id_footer` (raw footer value), `validate_change_id_value`, `extract_valid_change_id`, `change_id_of_rev`, `classify_issues` and the errors its issues are worth (`change_id_issues_error`: `ChangeIdIssuesError`, `DuplicateChangeIdError`), generate and fix |
| `core/stack/change_status.py` | `LogCommit`, patchset status, whether a `newer` commit has **diverged** (`is_diverged`) |
| `core/stack/changeish.py` | The changeish grammar: what an input naming a commit or change looks like |
| `core/stack/code_facts.py` | What the repository knows about the code an overlay compares (`CodeFacts`, `read_code_facts`: one git batch) merged equivalence (`merged_equivalent`), and the files a commit ahead of Gerrit no longer changes (`files_dropped`) |
| `core/stack/fixups.py` | `fixup!`/`squash!` commits of a stack: the one test for them (`is_unsquashed_fixup`), what each folds into (`fixup_targets`, `fixup_target_sha`) and their autosquash order (`autosquash_order`) |
| `core/stack/local_stack.py` | Local stack: `Commit` (the one commit-row type), `get_stack_snapshot` (the one stack loader), `read_commit_rows` (a fold's squash template read as the message will be: `squash_cleaned`), `read_commit_meta`, `read_rewrite_rows`, ranges, merge-base |
| `core/stack/patchset_history.py` | Whether Gerrit's patchset is in a local commit's history (`built_on`: branch, reflog, `lastPush/<branch>`), and ger's record of a patchset it took over (`refs/ger/taken/`, `record_taken`); ADR-0015 |
| `core/stack/ready.py` | Ready boundary and push range |
| `core/stack/ready_strategy.py` | Loading ready-boundary strategies from `.ger/ready/` |

### Rewriting the local stack (`core/rewrite/`)

Rewriting the local stack: a rebase underway and its next step, reorder, fold and drop with their conflict preview, rewording, and what a rewrite did.

| Module | Owns |
|--------|------|
| `core/rewrite/outcome.py` | What a finished rewrite of the local stack did, as data (`rewrite_outcome`, `RewriteOutcome`): commits rewritten, how many of them now ahead of Gerrit (from the cache, no request), fixups squashed, commits already upstream, and the commits it dropped (`DroppedCommit`, `dropped_commit`), against the stack before it (`stack_before`) |
| `core/rewrite/preview.py` | Whether a rewrite would conflict (or a pick become empty), simulated with `git merge-tree`, worktree untouched: `first_conflict`, `swap_conflicts`, `replay_conflict`, whether a fixup `ger fix` is about to make folds cleanly (`fixup_fold_conflict`, `FoldConflict`), `PickConflict`, `PickStop`, `PreviewUnavailable` |
| `core/rewrite/rebase_abort.py` | What `git rebase --abort` would throw away at the stop a rebase is at (`abort_loss`, `AbortLoss`: files not committed, commits made in the rebase the branch before it lacks, a resolved conflict) and keeping the first in a stash before it runs (`keep_uncommitted`) |
| `core/rewrite/rebase_next_step.py` | What to do at a rebase underway, in one set of words (`CONTINUE`, `SKIP`, `ABORT`, `FINISH`): the refusal a rebase underway causes (`rebase_refusal`), the one next step after a conflict (`conflict_next_step`) or at an edit stop (`edit_stop_next_step`), and why a way on is refused (`stop_refusal` from the stop alone, `go_on_refusal` before every ger "go on") |
| `core/rewrite/rebase_state.py` | A rebase underway: whether one is, how far it got, why it stopped and, on a fixup, what it folds into (`rebase_progress`, `RebaseProgress`, `RebaseStop`) |
| `core/rewrite/rebasing_stack.py` | The **rebasing stack**: the local stack while a rebase is underway, each commit with its **rebase step** (`load_rebasing_stack`, `RebasingStack`, `RebaseStep`), and where the rebase stopped as `GET /stack` serves it, the stop `ger rebase --continue|--skip` refuses by (`stopped_rebase`) |
| `core/rewrite/refusal.py` | Why rewriting the local stack, or a switch, cannot start: the one wording each rewrite shares (`history_rewrite_refusal`), its parts over what the index and work tree hold (`uncommitted_changes_refusal`, `submodule_refusal`, `CheckoutOverEdits`), what `ger review` would refuse here, said beforehand (`review_here_refusal`), a target whose change Gerrit already closed (`closed_change_refusal`, for `ger edit` / `reword` / `fix`), a target a merge pins (`pinned_target_refusal`, same three), and a merge a rebase would leave out (`merge_replay_refusal`, every ger-started rebase) |
| `core/rewrite/remote_tip.py` | The fetched remote-tracking tip of the Gerrit target: what `ger rebase --onto-remote` rebases onto, and whether the stack is linear on it |
| `core/rewrite/reorder.py` | Rewriting the local stack, all or nothing: `rewrite_stack` (reorder, fold, drop; `autostash`), `fold_fixup` (`ger fix --autosquash`), `undo_rewrite`, `ReorderRefusal`; also the sequence editor that run uses |
| `core/rewrite/_replay_session.py` | A replay of picks in one `git merge-tree --stdin` (git 2.49+), each pick written once the one before answered: `replay_in_one`, `answers_line_by_line`, `ReplayStop` |
| `core/rewrite/reword.py` | Message-only rewrites, every tree kept: `rewrite_messages` (recreate commits with new messages), `move_head`, `reword_commit` (one stack commit, its **Change-Id** kept), `add_missing_change_ids` (`ger change-id --fix`) |
| `core/rewrite/step_outcome.py` | The **step outcome**: the closing words of the last `ger rebase --continue/--skip/--abort`, `ger edit -n` or `ger push`, left in the worktree's git dir for `GET /stack` to serve (`record_outcome`, `last_outcome`, `refusal_recorded`, `StepOutcome`) |
| `core/rewrite/upstream_moved.py` | How far the upstream moved on past the local stack (`behind`), the one command that rebases onto it, and where that rebase would stop (simulated on every call); what `--drop-merged-equivalent` drops: `upstream_moved`, `UpstreamMoved`, `merged_with_same_code` |

### Push pipeline (`core/push/`)

Pushing the stack: the push plan and what it checks first, push options, what each commit becomes on Gerrit, and what git push answered.

| Module | Owns |
|--------|------|
| `core/push/checks.py` | What a push looks at before it runs: the branch it pushes, its ready boundary and the commits below it, the remote rebase check, what Gerrit already holds, the commits a merge brings in that `git push` uploads unlisted (`side_commits_warning`) |
| `core/push/options.py` | Push options (`PushOptions`) and their magic-ref form on the refspec (`push_refspec`) |
| `core/push/plan.py` | Push plan and push refusal: prepare, revise, execute |
| `core/push/result.py` | What `git push` answered and what `ger push` did after it: `PushResult`, Gerrit's `no new changes` |
| `core/push/targets.py` | What each commit a push sends becomes on Gerrit: a new change, or the next patch set of one (`NextPatchset`: rebase only or code changed, owner, reviewers, files it no longer changes), read from what the push loads anyway; after it, `pushed_changes`: the patch set each became, for the closing lines |
| `core/push/unchanged.py` | Push options on changes Gerrit already has at that commit: `planned_updates` (only what differs), `apply_updates` over REST, `OutdatedChange` (Gerrit has a newer patch set: nothing is set), and the warning when options reached nothing |

### Reviewers (`core/reviewers/`)

Reviewers: Gerrit accounts and names resolved to them, who a push asks for (branch config, strategies from .ger/reviewers/, after-push strategies), and account search.

| Module | Owns |
|--------|------|
| `core/reviewers/accounts.py` | `ReviewerAccount`, reviewer-name parsing and resolution to account ids, and who a push asks for |
| `core/reviewers/after_push.py` | Post-push reviewer strategies and the reviewer marks a push preview reads |
| `core/reviewers/completion.py` | Account search for completion UIs |
| `core/reviewers/validation.py` | Soft reviewer validation: `reviewer_key`, `ReviewerStatus` from Gerrit's exact account search (`fetch_reviewer_status`), and the issues the push prompt shows (`validation_from_statuses`) |
| `core/reviewers/_strategy.py` | Loading default-reviewer strategies from `.ger/reviewers/` |

### Reviewing others' changes (`core/review/`)

Reviewing others' changes: review chains and the inbox, the review checkout and its worktree, what a review acts on and the vote, the review delta, and Gerrit's reviewed flag per file.

| Module | Owns |
|--------|------|
| `core/review/chain.py` | Review chains from `ChangeView`s; whose turn a change you review is (`your_turn_since`: Gerrit's attention set, else your last vote), unreviewed age, wait age |
| `core/review/_chain_graph.py` | A review chain's relation graph: changes linked along first-parent SHAs, base-to-top order, the chain top (`chain_components`) |
| `core/review/chain_progress.py` | **Chain progress**: where each change of a review chain stands on its way in (`member_progress`: submittable, approved, comments, blocked, unreviewed) and how many stand where (`chain_progress`): `ger inbox`'s chain bar |
| `core/review/checkout.py` | Review checkout: `change-<number>` branches, staging, review state, walking a chain |
| `core/review/delta.py` | The **review delta**: `last_reviewed_patch_set`, `load_review_delta` (the patchset you reviewed against the current one, another patchset, or the local commit) |
| `core/review/inbox.py` | The inbox: **inbox section** queries (`build_to_review_query`), `load_inbox` (both sections), `section_summary`, what an outgoing chain waits on its author for (`author_action`), the **headline** (`pick_headline`; a rebase underway, handed in as a `RebaseHeadline`, leads it), and which changes you review and whose turn each is (`review_turns`: the *to review* query, narrowed to them; `to_review_needs_you_as_reviewer`: whether only changes that list you can match) |
| `core/review/reviewed_files.py` | Gerrit's per-file *reviewed* flag of one patchset (`reviewed_files`, `mark_reviewed`): `ger review --seen` and `ger serve`'s `/reviewed` share it |
| `core/review/target.py` | What a review acts on: the review chain it walks (`related_chain_numbers`), the changes a vote goes to (`vote_changes`, `changes_by_number`, `vote_targets`: drafts and ruled-out votes per change), and the vote: `plan_vote` (a `VotePlan`), `send_vote`. `ger review --vote` and `ger serve` share both |
| `core/review/votes.py` | The vote grammar (`+1` for Code-Review, `CR+1`, `V=-1`): `parse_votes` for every command that votes, `format_votes`, `votes_ruled_out` against a change's `ChangeView.permitted_votes`, and `your_votes`, whose votes a change holds |
| `core/review/_worktree.py` | The review worktree's folder: its path, creating it, a left-over folder moved aside, anything else refused |

### Checking a change out (`core/checkout/`)

Checking a change out to work on it (ger checkout): the local version, what to do with it, and doing it.

| Module | Owns |
|--------|------|
| `core/checkout/apply.py` | Doing what `ger checkout` decided (`apply_checkout`): moving the local version onto the patchset, taking the commits above as Gerrit has them or rebasing them, merging your edits into it; every outdated commit of the local stack (`update_stack`) |
| `core/checkout/plan.py` | Checking a change out to work on it: the **local version** (`find_local_versions`), what to do with it (`plan_checkout`, `choose_action`), which commits above it take Gerrit's patchset (`gerrit_above`) |

### Inline comments (`core/comments/`)

Inline comments: comment chains and whose turn each is, where a new comment sits and re- anchoring, writing your own, the local comment store, and suggested edits.

| Module | Owns |
|--------|------|
| `core/comments/anchor.py` | Where a new comment sits: the LOCATION grammar, its check against a commit, the anchored text |
| `core/comments/anchor_mapping.py` | Re-anchoring: where a local comment's anchor lands on another version of its file, moved or outdated (ADR-0011); the same line mapping between two commits (`map_commit_lines`) for CI findings of the last pushed patchset |
| `core/comments/chain.py` | The comment chain as data: `CommentChain`, `InlineComment`, `ContextLine`, whose turn it is (`ChainTurn`) and a comment's state (`CommentState`) |
| `core/comments/chains.py` | Inline comment threads, resolved and unresolved; whose **turn** each is (`chain_turn`, `chain_turns`: to answer, answered by your drafts, waiting on the other side); how a chain is named (`ChainRef`: id, id prefix, `PATH:LINE`, URL) |
| `core/comments/local_store.py` | The local comment store: notes and local drafts under `refs/ger/comments` (ADR-0010) |
| `core/comments/suggested_edits.py` | A comment's suggested edits: Gerrit fix suggestions and ```` ```suggestion ```` blocks of its text, in one shape |
| `core/comments/target.py` | Which change, commit and patchset a new comment is written on; a file only the change under review elsewhere has (`reviewed_elsewhere_target`) |
| `core/comments/write.py` | Writing your own comments: starting a chain (a Gerrit draft, a local draft or a note), editing and discarding one not yet published |

### Attention (`core/attention/`)

Attention: which commits need you and why, the cursor that walks them, the walk ger edit follows, and the agent runbook built on it.

| Module | Owns |
|--------|------|
| `core/attention/agent_runbook.py` | The **agent runbook**: `plan_runbook` (stops of the attention walk, what is the agent's and what is not) and **holds** (`load_holds`, `set_hold`) |
| `core/attention/cursor.py` | Attention cursor: Change-Id walk position, TTL, lazy adopt, history |
| `core/attention/edit_walk.py` | Edit-attention walk: load stack, resume/next/first target, the commit `ger edit` stops on (`EditTarget`), cursor status |
| `core/attention/reasons.py` | Attention: reason names, `determine_attention()`, `ci_failed()`, `comment_reasons()` (unresolved comments, drafts to publish or awaiting a reply, by whose turn), chain-blocking (the commit that blocks, `LogCommit.blocks_chain`, and why: `blocking_reason()`), edit attention |
| `core/attention/_strategy.py` | Loading attention strategies from `.ger/attention/` |

### CI (`core/ci/`)

CI: build links from Gerrit, CI content from CI servers, and the findings read from CI logs.

| Module | Owns |
|--------|------|
| `core/ci/build_messages.py` | Parsing Gerrit change messages, including CI URLs |
| `core/ci/content.py` | **CI content** shapes (`CiContent`, `CiFinding` and its severity, provenance, cache verdict), which warnings are collapsed (`collapse_warnings`), the `CiContentProvider` seam, and **introduced findings** (`introduced_fingerprints`) |
| `core/ci/findings.py` | Ordered finders that turn a CI log into **CI findings** (`find_ci_findings`): the finder order, build-driver verdicts and the generic fallback |
| `core/ci/_findings_blocks.py` | Finders for diagnostics printed as a block: rustc / clippy / ruff (`--> path:line:col`), Python tracebacks, CMake, eslint, npm |
| `core/ci/_findings_located.py` | Finder for one-line located diagnostics (`path:line: severity: msg`): ruff, pylint, mypy, gcc/clang, javac, scalac, tsc, rustfmt, the linker |
| `core/ci/_findings_tests.py` | Finders for test runners: pytest, cargo test, GoogleTest, CTest, `node --test` — the failed test, located by its failure section |
| `core/ci/_findings_tests_jvm.py` | Finders for test runners that name a file without its directory: Surefire, Gradle, ScalaTest, Jest |
| `core/ci/http.py` | `CiHttp`: the HTTP seam CI content providers fetch through; `UrllibCiHttp`, CI credential headers |
| `core/ci/_jenkins.py` | The built-in Jenkins CI content provider |
| `core/ci/links.py` | CI failure names and transformed build links |
| `core/ci/_log.py` | A CI log as clean lines (`clean_log_lines`: CI-system line prefixes removed), the workspace directories it names (`workspace_roots`), and what finders share: the `Finder` type, the path and level fragments |
| `core/ci/_paths.py` | Resolving **CI finding** paths to the files of a commit (`tracked_paths`, `resolve_finding_paths`) |
| `core/ci/service.py` | `CiContentService`: CI content for CI links — provider match, credentials, cache policy, body shape, finding paths resolved per commit; a moved-on commit's findings marked as the last pushed patchset's and mapped onto it (`fetch_for_commits`) |
| `core/ci/store.py` | `CiContentStore`: size-bounded LRU store of immutable CI content, apart from the Gerrit cache |
| `core/ci/strategy.py` | Loading CI link strategies and **CI content providers** from `.ger/ci/` |

### Git (`core/git/`)

Running git and what it answers: the subprocess seam, repository state, the editor, a commit's diff, upstreams.

| Module | Owns |
|--------|------|
| `core/git/commit_diff.py` | What one commit changed: `commit_diff` (files against the first parent), `diff_between`, `file_text`, and its unified diff with each line numbered (`numbered_diff`) |
| `core/git/editor.py` | Resolve and run `GIT_EDITOR` / `core.editor` / `VISUAL` / `EDITOR`; `module_editor_command` for a `GIT_SEQUENCE_EDITOR` that is one of our modules; `run_editor_cli` runs an editor's own command-line program, or the npm that builds its extension; `run_git_pager` shows text through git's pager |
| `core/git/rev_range.py` | The revision range a stack is read from: the default for a branch or a bare ref (`resolve_rev_range`), and the branches whose `@{upstream}` a range needs (`branches_needing_upstream`). Runs no git and never prompts |
| `core/git/run.py` | Running git: the subprocess wrapper (`git`, `git_out`, `commit_sha_or_none`, `GitError`), and `GitPipe` for a git that answers request by request |
| `core/git/state.py` | Repository state: branch, HEAD, upstream, Gerrit push destination, and the branch a stopped rebase belongs to |
| `core/git/tracked_changes.py` | What the index and work tree hold of yours, by what `git stash` saves of it (`tracked_changes`, `TrackedChanges`): changes to tracked files, submodules staged at another commit, submodules a file replaced. A submodule's own state is none of them |
| `core/git/upstream.py` | Which upstream a branch has and should have (the suggestion, recent picks), and setting it |
| `core/git/version.py` | Which git runs (`git_version`): asked once per git executable, kept in ger's cache |

### Settings (`core/config/`)

ger's settings: git config read once per run, the keys ger owns, writing them, and the ger config editor.

| Module | Owns |
|--------|------|
| `core/config/editor_file.py` | Temp-file key=value render/parse/diff for `ger config` |
| `core/config/form.py` | Editable settings catalog for `ger config`: sections, defaults, resolution |
| `core/config/keys.py` | The git config keys ger owns: `ConfigScope`, how git spells a key, built-in defaults, and `LEGACY_KEYS` (the `gerrit.*` / `inbox.*` names before `ger.*`) |
| `core/config/_listing.py` | `read_config_listing`: running and parsing `git config --list` with scopes and origins, the one place ger asks git for its whole configuration |
| `core/config/settings.py` | `Settings`: one `git config --list --show-scope` snapshot (values + winning scope) |
| `core/config/settings_reuse.py` | `SettingsReuse`: `ger serve`'s **Settings** snapshot, kept while a stat shows every file it came from unchanged ([ADR-0015](adr/0015-serve-keeps-settings-while-their-files-are-unchanged.md)) |
| `core/config/write.py` | Write helpers for branch / attention-cursor git config keys; `migrate_legacy_keys` and `scope_unscoped_secrets` (`ger config --migrate`, `ger setup`) |

### Extension registries (`core/extensions/`)

Extension registries (`.ger/<domain>/registry.py`): loading them, and whether a project-local one may run.

| Module | Owns |
|--------|------|
| `core/extensions/registry.py` | The shared two-tier loader for `.ger/<domain>/` extension registries; the local tier only when trusted. Imports a registry and its helpers only from its `RegistrySource`, never from disk or bytecode |
| `core/extensions/trust.py` | Whether a project-local registry may run: `ger.scriptsDir` from uncloned config, or a trusted digest of its code (`record_trust`, `untrusted_local_registries`); `RegistrySource` (`read_registry_source`: a registry's sources, read once, what is hashed is what runs); `source_digest` |

### Gerrit integration (`core/gerrit/`)

Talking to Gerrit: the `GerritRest` seam over HTTP, `GerritService` with its trust window and cache, change views, changeish resolution, and the event stream.

| Module | Owns |
|--------|------|
| `core/gerrit/change_queries.py` | Batched change queries over the seam: `OR` chunks under a URL budget, halving, per-ref fallback, freshness probe (`change_freshness_key`) |
| `core/gerrit/change_resolution.py` | Changeish resolution: narrowing a changeish to one change |
| `core/gerrit/change_view.py` | `ChangeView`: one ChangeInfo payload parsed once (labels, revisions, parents, owner, votes, reviewers) |
| `core/gerrit/changes.py` | `ChangeApi`: ChangeInfo payloads through the cache (`get_payloads` by id, `query` for a listing, `by_commit`: light request first, details only for what moved), footer lookups, reviewer writes |
| `core/gerrit/comments.py` | `CommentApi`: inline comments for a change through the follow-up cache; which changes hold drafts of yours (`drafted_changes`, one `has:draft` query, `DraftedChanges` asked once per call; `draft_counts`); whose turn a change's unresolved chains are, your drafts counted (`turns`, `turns_by_change`) |
| `core/gerrit/credentials.py` | Gerrit credentials, tied to their host: `GerritAuth`, `gerrit_auth_from_settings`, `gerrit_user_for` (`ger.<webUrl>.user` / `….token`; the unscoped `ger.token` with a warning) |
| `core/gerrit/_direct_address.py` | `fetch_addressed_change`: the one ChangeInfo a triplet, change number, `refs/changes/…` ref, URL or query names; a 404 is "not found", any other Gerrit failure is Gerrit's |
| `core/gerrit/event_source.py` | Where the **event stream** comes from: the `EventSource` seam, `SshEventSource` (the one place ssh runs), `discover_ssh_target` (host, port, user from what ger already knows) |
| `core/gerrit/event_stream.py` | Following the **event stream**: `EventStream` (one reader, reconnect, capped backoff, `StreamStatus`), `parse_event`, and what an event means (`apply_event`: drop that change's cached rows, ADR-0012) |
| `core/gerrit/http_rest.py` | `HttpGerritRest`, the seam over HTTP; every response is passed through `strip_terminal_controls` as it is parsed. `Reachability`: a host that did not answer, per run or kept by `ger serve` and asked in the background |
| `core/gerrit/narrowing.py` | Change-Id narrowing (spec §3.1): `narrow_matches`, `resolution_from_change_rows` — picking one of a Change-Id's changes by push branch, without contacting Gerrit |
| `core/gerrit/patchset.py` | One Gerrit patchset: which one a changeish names (`resolve_change`, `resolve_patchset`, `GerritPatchset`), its `refs/changes/…` ref, fetching it |
| `core/gerrit/paths.py` | Cache DB path and host key |
| `core/gerrit/project_id.py` | Gerrit project from config or remote URL |
| `core/gerrit/_resolution.py` | The resolution model: `Resolution`, `SelectedChange`, `ChangeAmbiguousError`, resolution notes |
| `core/gerrit/rest.py` | The `GerritRest` seam: the protocol, `GerritApiError` and `GerritUnavailableError` (Gerrit could not be asked at all), change-id path encoding, `parallel_map`, `self_account_id`, `strip_terminal_controls` (Gerrit text made safe to print; file paths kept as sent) and `printable_path` (a path escaped for printing) |
| `core/gerrit/service.py` | `GerritService`: cache-aware batching, trust window, `fetch_gerrit_data`, `fetch_review_chains` |
| `core/gerrit/setup.py` | The Gerrit connection a first run sets up, checked before `ger setup` saves it: the web URL's form (`web_url_problem`) and the plain-http opt-in (`needs_insecure_opt_in`), a run on the values as they would be saved (`run_with`) and who its credentials sign in as (`signed_in`, `SignedIn`) |
| `core/gerrit/stack_context.py` | `StackContext` (project, target and push branch of a stack), resolving it, triplets. Kept per run (`Repository.stack`), never per process |
| `core/gerrit/stack_resolution.py` | A changeish to a commit of the **local stack**: `resolve_stack_changeish`, the path every stack-rewriting command takes; `resolve_range_endpoint` for a `ger show` range endpoint |

### The Gerrit cache (`core/gerrit/cache/`)

The SQLite cache of Gerrit's answers: change rows keyed by triplet, follow-ups (comments, checks) and remembered facts, each with how long it may be believed.

| Module | Owns |
|--------|------|
| `core/gerrit/cache/_facts.py` | `RememberedFacts` (mixed into `GerritCache`): host capabilities, the user's account id, settled commits, each with its lifetime |
| `core/gerrit/cache/follow_ups.py` | `FollowUpCache` (mixed into `GerritCache`): a change's comments and Checks rows, valid while its freshness token stands; `DEFAULT_CHANGE_TRUST_WINDOW_SECONDS` |
| `core/gerrit/cache/rows.py` | What a cache row holds: the ChangeInfo fields the cache keys on, the comments context key, avatar stripping, follow-up payloads read back; `CacheInfo` (row counts) |
| `core/gerrit/cache/_schema.py` | The cache's tables and `SCHEMA_VERSION`: a version change drops and recreates them, there are no migrations |
| `core/gerrit/cache/store.py` | `GerritCache`: SQLite persistence of ChangeInfo keyed by triplet; the trust window (`load_changes`), `reconcile` (which rows are current, from freshness tokens), invalidation |

### Presentation (`render/`)

Output formatting shared by commands: commit rows, status words, comments, JSON views.

| Module | Owns |
|--------|------|
| `render/agent_runbook.py` | The agent runbook as Markdown (`runbook_markdown`) and JSON (`runbook_json`) |
| `render/ai_text.py` | `--ai` text for `ger log` (`stack_ai_lines`) and `ger inbox` (`inbox_ai_lines`): one plain line per commit or chain, in `status_fmt`'s words |
| `render/checkout_text.py` | What `ger checkout` says once it checked a change out (`checkout_lines`) |
| `render/ci_content.py` | **CI content** projections: JSON, human and Markdown, grouped by CI link label |
| `render/comments.py` | Inline comment chains in the terminal (boxes), and the words both views share (`chain_location`, `draft_label`, `chain_url`, `drafts_elsewhere`) |
| `render/_comments_markdown.py` | Inline comment chains as Markdown: `ger show --ai` and the agent runbook (`format_comment_chain_markdown`, `format_unresolved_section_markdown`) |
| `render/commit_row.py` | Full commit line layout for log/show |
| `render/_detail_lines.py` | The detail lines below a commit row: CI pipelines, reviewers, Change-Id |
| `render/diff_text.py` | A commit's diff for a reviewer: git's colours and each line's new-side number in a gutter (`diff_lines`; `ger show --diff`) |
| `render/download_meter.py` | The stderr meter for bytes still arriving (`DownloadMeter`) |
| `render/inbox_text.py` | `ger inbox`'s human text: a row per review chain by inbox section, and each section's summary (`render_inbox_text`) |
| `render/review_json.py` | JSON for **review chains** (`chain_json`), the **inbox sections** (`sections_json`, for `ger inbox --json` and `GET /overview`), the **headline** (`headline_json`) and the **review state** (`review_state_json`) |
| `render/show_json.py` | JSON for one commit's overlay state: `log_commit_json` (shared by `ger log` and `ger show`), comment chains |
| `render/show_markdown.py` | `ger show`'s Markdown (`--ai`) for one commit: `commit_markdown` |
| `render/show_text.py` | `ger show`'s human text for one commit (`commit_lines`), the brief one of a multi-commit view (`brief_commit_lines`) and the line between them (`commit_separator`) |
| `render/stack_log.py` | `ger log`'s text view: the rows with the ready boundary line (`row_lines`), the summary line (`summary_line`), the core's next steps in words (`next_steps`) and the rebase note (`rebase_note`) |
| `render/status_fmt.py` | Plain status tokens (patchset, CR, verified, comments) for editable contexts, and the hint words for attention reasons (`attention_hints` for `ger log`, `member_hints` for `ger inbox`) |
| `render/style.py` | ANSI color and hyperlink helpers, the run's color and hyperlink mode, UTF-8 stdio |
| `render/suggested_fixes.py` | Gerrit fix suggestions written out below a comment, one shape for the terminal and Markdown (`shown_fixes`, `fix_rows`, `fixes_markdown`), and a comment's whole text with them (`comment_text`, what `ger serve` sends) |
| `render/summary_highlight.py` | Subject highlighting from stop/warning patterns: the run's highlighter (`run_summary_highlighter`) and the one for a branch's stack |
| `render/wrap.py` | Word wrap for terminal prose: `ger show`'s comment boxes and commit message, and every `next:` or closing line (`note_lines`; `say` prints one, wrapped on a terminal, one line when piped) |

### Local service (`server/`)

`ger serve`: the local HTTP service over core, for editor integrations.

| Module | Owns |
|--------|------|
| `server/_actions.py` | Endpoints that change something: review checkout, draft reply, hold, stack rewrite, reword and their undo |
| `server/activity.py` | The **activity sequence** (`Activity`: raised, long-polled by `GET /activity`) and `follow_events`: the **event stream** wired to it, applied under the request lock |
| `server/api.py` | `GerApi`: the route table, the per-request `Context`, `refresh=1`, `handle_unlocked` (the long-poll that must not wait in line, and `/file`: one object read by its id, beside a checkout) |
| `server/_diff_views.py` | Read endpoints about what a change changed: diff (a commit, a patchset, the **review delta**, Gerrit against local), patchsets, file, and Gerrit's per-file *reviewed* flag (`/reviewed`, read and set, through `core/review/reviewed_files.py`) |
| `server/httpd.py` | HTTP transport: loopback, bearer token, JSON bodies, `failure_response` (failure to status), a request's trace (`ACTION_HEADER` in, `TRACE_HEADER` out) |
| `server/profile.py` | `ServeProfile`: `ger serve --profile`, one JSON line per request (received, ran, answered) and per git, Gerrit or CI call it made |
| `server/_request.py` | `Request` (query, body, path captures), `Context`, `BadRequest`, `safe_rev` (client input never reaches git as an option) |
| `server/_stack_views.py` | Read endpoints about moving the local stack: stack moves (conflict preview), the upstream and which to offer |
| `server/views.py` | Read endpoints: health, overview, stack (with rebase progress and how far the upstream moved), chain, show, review, agent runbook; `error_json` |
| `server/_vote.py` | The vote: what it would send (`GET /vote`, with the votes on offer) and sending it (`POST /vote`), through core's `plan_vote` and `send_vote` |

---

## Consolidation backlog

Concepts that still exist more than once, ranked by how far the copies have **drifted** — divergence is the cost, not line count. Each item names the exceptions that track it in [`tests/test_architecture.py`](../tests/test_architecture.py); fixing the item means deleting them. Resolve each drift to *one* stated behaviour, and record a choice that would otherwise be re-suggested as an ADR.

1. **One reviewer normalizer.** Reviewer logic is spread over `core/reviewers/accounts.py`, `core/reviewers/completion.py`, `core/reviewers/after_push.py`, `core/reviewers/_strategy.py`, `core/reviewers/validation.py` and `cli/push/_reviewer_catalog.py`. First step taken: how the push prompt classifies Gerrit's answer about a typed reviewer, and its cache key (`reviewer_key`), moved out of `cli/push/_reviewer_catalog.py` into `core/reviewers/validation.py`; the prompt's worker keeps the queue, rate limit and warmup, and its per-key caches with their generation bookkeeping are `cli/push/_reviewer_job_caches.py`. Still open: `reviewer_key` and `core/reviewers/accounts.py`'s name parsing are two normalizations of a typed reviewer name.
2. **Show resolution vs generic resolution.** `core/show.py` wraps `resolve_changeish` and builds a row for a remote-only change itself (through the service's `ChangeApi`, so the cache: every caller passes `changes`, which is now required), next to what `ger resolve` already exposes.
3. **Flags defined per command.** A flag several commands take (`--branch`, `-y`, `--dry-run`, `--debug-log`, …) was written out in each, with its own help text, so the same flag drifted apart. Tracked by `test_a_flag_means_one_thing` and `test_help_text_style`.

---

## Target architecture

The long-term goal, agreed 2026-11-21. It describes where the code is going, not what it does
today; the sections above describe today.

**One engine with a typed application API. The commands, `ger serve`, the editor extension and
agents are thin shells over the same operations.** The number of clients may grow, so the
contract between engine and shell is worth keeping clean.

### Principles

1. **Operations live in core.** Every user-visible operation is one core function from a
   request dataclass to a result dataclass. A command is *parse → call → render text*; an
   endpoint is *parse → call → serialise*. Neither composes an answer from several core
   modules, as `server/views.py` and `cli/commands/show.py` still do today (`ger log` and `GET /stack` share `load_stack_overview`).
2. **One contract, generated.** `--json` and HTTP serialise the same result types. The
   TypeScript types of `vscode/` are generated from them, not mirrored by hand. The contract
   is not presentation: the JSON builders (`render/show_json.py`, `render/review_json.py`,
   the JSON half of `render/agent_runbook.py`) leave `render/`, which then only formats text
   for a terminal. The service imports neither `render/` nor `cli/common.py`; today it needs
   the first for those builders and for the Markdown of `ger show --ai`, and the second for
   `failure_exit`.
3. **Verdicts in core, words and icons in the shells.** What a state *is* (how a commit relates
   to Gerrit, how urgent a chain is) is served as an enum. A shell only maps it to text or an icon.
4. **A shell prompts; core never does.** An operation that needs answers from a person has
   three steps:
   1. Core serves the state: the plan, whether it is ready and why not, and the values on offer
      (reviewer suggestions, history, validation).
   2. The shell runs its own prompt loop. The loop may differ between a terminal and an editor;
      the rules it shows come from core and are not repeated.
   3. The shell sends one command with the final choices. Core prepares again from them and
      executes, so no plan has to survive between two requests. The command names the head it
      previewed, and core refuses when the stack moved since.

   `ger push` is the first operation to take this shape
   ([ADR-0008](adr/0008-push-confirm-loop-stays-in-the-command.md) stands; the data behind its
   prompts and the readiness verdict move into core).
5. **Capability parity.** Every capability is reachable from the command line and from the
   service. Parity is about what can be done, not about command names: reorder, squash and drop
   are `ger rebase` on the command line and a drag in the editor. A capability offered by only
   one shell is a written exception with a reason, agreed by the maintainer, in a guardrail of
   `tests/test_architecture.py`. Known gaps today: push is not served; undo and the conflict
   preview have no command.
6. **State lives in git and the Gerrit cache, never in the process**
   ([ADR-0014](adr/0014-memos-live-on-the-run.md)). The service gets faster through memos keyed
   by object id, a snapshot checked against its files on every use
   ([ADR-0015](adr/0015-serve-keeps-settings-while-their-files-are-unchanged.md)), reads off the request lock and pushed events
   ([commit-chain roadmap](plans/commit-chain-roadmap.md)), not through a model held in memory.
7. **One stack-rewrite engine** with an operation log, as the
   [commit-chain roadmap](plans/commit-chain-roadmap.md) describes.

### Processes

- **One service per checkout, started by its client.** No daemon shared between checkouts: it
  would need discovery, a token on disk and a lifecycle of its own, it would run with the
  environment (ssh agent, proxy, `PATH`) of whoever started it first, and WSL, dev containers
  and ssh remotes each need their own anyway.
- **Commands run in-process.** A command never depends on a running service. Both read the same
  per-host Gerrit cache, so they give the same answers.

### Later, when it is measured to matter

**Services of one host coordinate through the cache database.** Today every editor window polls
the listings and holds its own event-stream connection; only change details are shared, through
the cache. Should that load become a problem, the services can share the rest without a new
process:

- A lease per host, a row in the cache database that its holder keeps renewing: only the holder
  follows the event stream. When it exits the lease runs out and another service takes over; a
  holder whose ssh fails gives the lease up.
- Listings are cached with a short trust window, so the polls of several windows become about
  one Gerrit request.
- A shared activity counter in the database tells the other services to wake their clients.

Events still only invalidate
([ADR-0012](adr/0012-events-invalidate-never-populate.md)). Before building it, check how the
cache behaves under several writers.

---

## Onboarding

Full checklist: **[Getting-Started.md](Getting-Started.md)**.

Daily flow: `ger log` → `ger show <ref>` → `ger push`. Interpret log output: [Reading-ger-log.md](Reading-ger-log.md).

---

## Spec maintenance

When changing behavior:

1. Update the relevant `spec/commands/<cmd>.md`.
2. Run unit tests; integration tests under `tests/integration/` (optional, Docker).
