# Files seen

| | |
|--|--|
| **Status** | Partial: Gerrit's per-file *reviewed* flag is read and set by core (`core/review/reviewed_files.py`), by `ger review --seen` / `--unseen`, and served (`GET` / `POST /reviewed`); the extension does not use it |
| **Today** | [spec/commands/review.md](../../spec/commands/review.md), [spec/commands/serve.md](../../spec/commands/serve.md) |

"Have I seen every file?" The Change view says `3 / 4 files seen` and marks each file. A file is
marked when its diff was scrolled through, and the mark can be cleared by hand. Gerrit's own web
UI shows the same flag as a tick.
