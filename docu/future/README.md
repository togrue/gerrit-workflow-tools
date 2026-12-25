# Future: how `ger` should work, and what it could do

Everything else under `docu/` describes the code as it is. This directory holds where it
should go: designs agreed but not built, ideas, and open questions. Tasks and issues are
derived from here.

## How it is organised

Three levels, so you can find a topic, refer to it and update it without reading the rest:

1. **This file**: the categories.
2. **A category's `README.md`**: one line per topic, with its status, plus what the topics
   share (current state, ordering).
3. **A topic file**: one idea you could turn into a task. It starts with a header table:

   | | |
   |--|--|
   | **Status** | *Not started*, *Partial* (what exists, where) or *Open question* |
   | **Today** | Link to the spec that describes the current behaviour |
   | **Depends on** | Other topics, if any |

## Rules

- **One idea, one topic file.** A topic too large for one task gets sections that are each one
  task, under headings you can link to.
- **Partly done?** Say which part exists and where in the code; keep only the remainder.
- **When a topic ships**, its behaviour goes into the spec (`spec/`, `flows.md`,
  `architecture.md`, `CONTEXT.md`) in the same commit as the code, the topic file is deleted,
  and its line leaves the category index. A dropped idea is deleted too, or recorded as an ADR
  when the reason would otherwise be re-litigated.
- **A new idea** goes into the category it belongs to; a new category gets a line here.
- Code identifiers here may name code that does not exist yet; `tests/test_docs.py` checks only
  the links in this directory.

## Categories

| Category | What |
|----------|------|
| [stack/](stack/README.md) | Rewriting the local stack: one rewrite engine, undo and an operation log, planning a new order before executing it, sync and restack, absorb/split/insert, conflicts recorded like Jujutsu (open) |
| [extension/](extension/README.md) | The VS Code views: the yardstick and principles, ger in the background instead of the terminal, one selection model, room for the Change view, staging at a stop, the commit as its diff, comments, push and vote from the views, the stack view |
| [cli/](cli/README.md) | The command line: one table of status marks, change numbers as names, one publish command, missing Change-Ids, a missing upstream |
| [review/](review/README.md) | Reviewing and being reviewed: inbox watermark, guided reply, local drafts, orphaned comments, `ger assign` |
| [ci/](ci/README.md) | CI content: introduced findings in the CLI, diff against the CI patchset, smaller additions |
| [agents/](agents/README.md) | Agents in the review and rework loops: vote policy, a publish queue for the human, fixing notes, a reply-loop skill |
| [architecture/](architecture/README.md) | Target architecture, the JSON contract, service speed, services sharing one host |
| [testing/](testing/README.md) | Test ownership and mutation tiers |

Per-step gaps between the CLI and the extension are tracked in [flows.md](../flows.md) (pinned
by `tests/test_parity.py`); the known code debt is in
[architecture.md § Consolidation backlog](../architecture.md#consolidation-backlog). Both are
current state and stay where they are.
