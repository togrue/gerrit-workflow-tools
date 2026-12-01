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
| (none) | Print `source "…/ger.bash"` line |
| `--install` | Append marked block to rc file (default `~/.bashrc`) |
| `--uninstall` | Remove marked block |
| `--rc-file PATH` | Target rc file for install/uninstall |

Install paths, manual setup, and regenerating `contrib/completion/ger.bash`: [Completion.md](../../Completion.md).

---

## See also

- [SPEC.md](../../SPEC.md)
- [Completion.md](../../Completion.md)
