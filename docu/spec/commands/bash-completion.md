# `ger bash-completion`

| | |
|--|--|
| **Status** | Implemented |
| **Module** | `src/gerrit_workflow_tools/cli/commands/bash_completion.py` |
| **Requires** | Bash |

Print, install, or uninstall tab-completion for `ger` subcommands.

---

## Usage

```
ger bash-completion [--install | --uninstall] [--rc-file PATH]
```

| Flag | Action |
|------|--------|
| (none) | Print a `source "…/ger.bash"` line (followed by an `echo` naming `--install`) |
| `--install` | Append marked block to rc file (default `~/.bashrc`); a file that already has the block is left unchanged |
| `--uninstall` | Remove marked block; exit non-zero when the file or the block is missing |
| `--rc-file PATH` | Target rc file for install/uninstall |

It runs outside a git repository too, and is not traced by `GER_TRACE`. Install paths, manual setup, and regenerating `contrib/completion/ger.bash`: [Completion.md](../../Completion.md).

---

## See also

- [SPEC.md](../../SPEC.md)
- [Completion.md](../../Completion.md)
