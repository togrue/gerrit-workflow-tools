# `ger config`

| | |
|--|--|
| **Status** | Implemented |
| **Module** | `src/gerrit_workflow_tools/cli/commands/config.py` |
| **Requires** | Interactive terminal (stdin and stdout are TTYs), except `--migrate` |

Opens ger's git config settings in your git editor as a temporary `key=value` file (same shape as `git config --list`). Save and close to apply; delete all content to abort.

Credentials (`ger.token`, `ger.password`) are not included — use [`ger setup`](setup.md).

---

## Usage

```
ger config
ger config --migrate
```

Shared `--color`, `--hyperlinks`, and `--debug-log` flags apply. It starts outside a git repository too (`init_cli_runtime(args, repository=False)`).

`--migrate` moves every old key name (`gerrit.*`, `inbox.*`, `branch.<name>.gerrit*`) to its `ger.*` name in local and global config, prints one line per key (`gerrit.project -> ger.project (local)`, or `… removed; the new name was set already` when that wins) and `moved N keys`, and exits `0`; with none, `nothing to migrate: no old key names, no unscoped secret`. It also moves an unscoped `ger.token` or `ger.password` to the host `ger.webUrl` names (`ger.token -> ger.https://gerrit.example.com.token (global)`), at the scope it was set; where the host has its own at that scope, that one wins and the unscoped one is removed. Without `ger.webUrl` the secrets stay. It needs no terminal and opens no editor. It is the command the old-key warning names ([Renamed keys](../../Configuration.md#renamed-keys-gerrit-inbox-branchnamegerrit)).

Non-interactive environments print an error and exit non-zero, as every command does that needs a terminal it does not have.

---

## Editor file

Sections, in order: General, `ger show`, `ger log`, `ger push`, `ger inbox`, `ger review`, `ger rebase`, `ger edit`, `ger serve`. Commands with no settings are omitted. Branch-scoped keys appear under `ger push` when a working branch resolves.

Each setting is:

1. description comment
2. `# default: …` (empty defaults as `(unset)`)
3. optional `# allowed: …`
4. `# scope: local` / `global` / `unset (uncomment to write local)` (or another git scope name)
5. `key=value` when stored, or `# key=<default>` when unset

Editor: `GIT_EDITOR` → `core.editor` → `VISUAL` → `EDITOR` → `vi`. GUI editors need a wait flag (`code --wait`, etc.).

---

## Apply rules

| Edit | Write |
|------|--------|
| Uncomment an unset key (any value, including the default) | `git config --local` |
| Change a local value | `git config --local` |
| Change a global value | `git config --global` |
| Comment out a stored key | `git config --unset` at that scope |
| Leave an active line unchanged (including an explicit stored default) | no write |

Every write also removes the key's old name (`gerrit.*`, `inbox.*`, `branch.<name>.gerrit*`) at that scope, so a commented-out key does not come back under its old name. A key stored only under its old name shows its value and scope like any other.

Empty file after the editor exits → abort, non-zero exit. Parse errors → a non-zero exit with line numbers. Every catalog key must appear exactly once (active or commented).

Resolution lives in `resolve_config_form` (`core/config/form.py`); file format in `render_config_editor_text` / `parse_config_editor_text` (`core/config/editor_file.py`). Scope comes from `Settings.scope` (`git config --list --show-scope`).

`ger.showAfterEdit` (default on) is the `ger edit` flag that makes `ger edit --next` and `--first-attention-commit` run `ger show` after a successful move. See [edit.md](edit.md) and [Configuration.md](../../Configuration.md#ger-edit).

---

## Exit codes

`0` when the command completed, non-zero when something went wrong ([exit-codes.md](../exit-codes.md)); the non-zero value is not part of the contract.

---

## See also

- [Configuration.md](../../Configuration.md) — key reference
- [`ger setup`](setup.md) — first-run web URL, user, and token
- [`ger edit`](edit.md) — `ger.showAfterEdit`
