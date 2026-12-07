# AGENTS.md

Instructions for coding agents working on `ger`, a CLI for Gerrit stacked reviews.
Read this in full. Follow the links only when the task touches that area.

## Mindset

**One model of Gerrit state.** There is a single internal representation of a change,
a stack, and its review state. Not one per command. If a command needs a shape the
model does not have, extend the model. Do not build a private one beside it. The core
is meant to outlive the CLI. A long-running local service is the intended direction,
so core must stay callable without a terminal: it never prints, never prompts, and
assumes nothing about living for the length of one command.

**The vocabulary is binding.** *Local stack*, *ready boundary*, *changeish*, *triplet*,
*Gerrit overlay*, *annotated stack*, *trust window*. Each of these means exactly one
thing, in code, tests, docs, commit messages, and conversation. Definitions:
[docu/CONTEXT.md](docu/CONTEXT.md). Do not invent a synonym for a term that already exists. That
is how the same concept ends up implemented twice under two names.

**Show what you can.** A command reports everything it can report and fails only on
what it genuinely cannot do.

**Extend the owner.** Every concept has exactly one owning module, listed in the
[module catalog](docu/architecture.md#module-catalog). Search for the *concept*, not for
a name you guessed, and extend its owner. A `_private` helper you need gets promoted and
moved down a layer. Behaviour a second command needs moves into `core/`. The best change
leaves the codebase with fewer ways to do a thing than before.

## Workflow

1. **Locate.** Name the owning module for every concept the task touches. If the task
   does not fit the model, say so and propose the extension before writing code.
2. **Make room.** When the owner lacks the shape you need, a file you must grow is
   pinned in the size ratchet, or a package's interface would grow, land a behaviour-preserving refactor commit first:
   extract, promote, merge copies. Tests stay green; no feature code in it.
3. **Build** the change on top, in its own commit. Test through public entry points (a
   command's `main`, a `core/` function), with `ChangeStore` standing in for Gerrit.
4. **Finish.** Done means `bash check.sh` and the full test suite are green on the commit
   you hand over, plus `npm test` and `npm run e2e` when `vscode/` changed (see
   [Build and check](#build-and-check)). The pre-commit hook runs only the fast guardrails
   and CI runs the rest too late, so a change that has not passed both locally is not
   done. The commit body states the net line change in `src/` (from `git diff --stat`).

## Shape

```
cli/main.py         one entry point; dispatches to commands by name
cli/commands/       one module per subcommand; arg parsing and printing only
cli/common.py       shared CLI runtime: ExitCode, run_cli_command, init_cli_runtime
cli/args.py         the argparse groups commands share: one definition per flag
cli/push/, rebase/  what ger push and the rebasing commands show and ask
core/               the domain, one package per concept: stack/, rewrite/, push/,
                    review/, comments/, attention/, ci/, reviewers/, checkout/,
                    git/, config/, extensions/
core/gerrit/        talking to Gerrit: the GerritRest seam, GerritService, cache/
render/             shared output formatting
server/             ger serve: HTTP in, core call, JSON out (a peer of cli/)
```

A package's interface is what other packages import from it, pinned per package in
`tests/test_architecture.py`; a module only its package uses is private (a leading underscore).
`__init__.py` files re-export nothing, so a command loads only the modules it uses. Prefer
a deep package: much behind few names.

`vscode/` at the repository root is the VS Code extension, a client of `ger serve` with its
own build (`npm`). It holds no Gerrit logic: a field it needs is added to core and served.

Everything two commands could share is shared: argument parsing, the runtime
bootstrap, exit-code mapping, output formatting, and the domain model itself. A command
module should read as *parse args → call core → render*. Logic that survives being moved
into `core/` belongs there.

Fixed obligations on every command:

- Build the runtime with `cli.common.init_cli_runtime`. Do not re-inline it. `ger bash-completion`
  alone is exempt, to stay fast at shell startup.
- Wrap the body in `cli.common.run_cli_command`. That is the only place errors map to codes.
- Reach Gerrit through the run context's service: `init_cli_runtime(args, gerrit=gerrit)` returns the
  run, and `run.gerrit` is its `GerritService`. Never construct HTTP yourself.
- Exit with `cli.common.ExitCode` members: `0` when the command completed, non-zero when
  something went wrong ([spec/exit-codes.md](docu/spec/exit-codes.md)). Which non-zero value is
  not part of the contract.

What a run reads once (settings, worktree, working branch, stack context) lives on the run
(`run.repo`); pass it, or the answer, down. Never add a process-wide memo of git or config
answers: only a key that cannot change, such as an object id, may be memoised
([ADR-0014](docu/adr/0014-memos-live-on-the-run.md)).

Across the `core/` boundary, pass dataclasses and enums, not tuples or raw REST dicts.
Normalise a REST payload once, in `core/`, and reuse the result everywhere.

## Guardrails

[`tests/test_architecture.py`](tests/test_architecture.py) pins the layer direction, one
owner per concept, the size ratchets and each package's interface. [`tests/test_docs.py`](tests/test_docs.py) keeps
every link, code identifier and catalog in the docs true to the code. Both run in the
pre-commit hook in about a second.

A red guardrail is a design signal: its message names where the code belongs. Each rule
lists today's debt as known exceptions, tied to an item in the
[consolidation backlog](docu/architecture.md#consolidation-backlog). The lists only
shrink: fixing debt means deleting its entry, and the test goes red on an entry that is
no longer needed. Growing a list or raising a pin is a design decision for the human:
propose it with the reason and wait.

## Cost and caching

Subprocess calls and REST fetches are expensive. Batch them and cache them. A cached
value may be served only when it is known to be valid. The cache is a trust window on
`GerritService`, not a guess. Never widen that window to make something faster, and
never add a cache that cannot say whether it is stale
([ADR-0001](docu/adr/0001-offline-is-a-trust-window-not-a-gerritrest.md)).

## Build and check

```bash
uv sync
if [ -f ./scripts/pytest-on-remote.sh ]; then
  ./scripts/pytest-on-remote.sh
else
  uv run pytest -q
fi
bash check.sh       # ruff format, ruff check --fix, mypy src, mypy tests, vulture (twice)
cd vscode && npm ci && npm test && npm run e2e   # headless Linux: npm run e2e -- --get-vscode first
```

The pytest-on-remote script in the block above is personal and not in the repository: it runs the
suite on a Linux remote, which is much faster than Windows, and its tracebacks show Linux paths
(`/home/...`). Without it, `uv run pytest -q` is the way, and the result counts the same.

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs the same on every pull request,
pytest on Linux and Windows. The integration tests against Gerrit in Docker run nightly and on
demand. A pull request is merged into `dev` only when CI is green.

Prefer a test that pins agreement *between* commands over another per-module test.
Copies drift silently when each is only tested against itself.
`tests/test_change_resolution_consistency.py` is the pattern.

## Docs

Docs change in the same commit as the code they describe. When you rename or delete a
symbol, search `docu/` (its `CONTEXT.md` included) and this file for it. When code and spec disagree,
one of them is wrong: fix it. Docs outside `docu/future/` describe only what the code does
today; a plan or idea goes into [docu/future/](docu/future/README.md) as a topic file in its
category, and the topic file is deleted when it ships. Record a decision that would otherwise be re-litigated as
an ADR.

## Where the answers are

| Question | Read |
|----------|------|
| What does this term mean? | [docu/CONTEXT.md](docu/CONTEXT.md) |
| Which module owns this concept? | [architecture.md § Module catalog](docu/architecture.md#module-catalog) |
| What is still duplicated? | [architecture.md § Consolidation backlog](docu/architecture.md#consolidation-backlog) |
| How should this command behave? | [docu/SPEC.md](docu/SPEC.md), [docu/spec/commands/](docu/spec/commands/) |
| Where should this go next? Is it planned? | [docu/future/](docu/future/README.md). Ideas only, not current behaviour |
| Why is it done this odd way? | [docu/adr/](docu/adr/). Read before "simplifying" |
| What does Gerrit's API return? | [Gerrit REST API](https://gerrit-review.googlesource.com/Documentation/rest-api.html) |
| Which git config keys exist? | [docu/Configuration.md](docu/Configuration.md) |
