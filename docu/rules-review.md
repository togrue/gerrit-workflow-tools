# Rules review

A periodic pass that checks the codebase follows the rules in [AGENTS.md](../AGENTS.md) in
practice, not only where a test enforces them. The tests hold the line; this pass looks for
what slips around them. Any agent can run it from this brief alone.

## Scope

The commits on `dev` since the last review. The last review is the newest closed GitHub issue
labelled `rules-review`; with none, the last 50 commits.

## What to look for

1. **Near-duplicates.** Two pieces of code that do the same job under different names: a
   second normalizer, parser, resolver or formatter beside an existing one. Check each against
   the [module catalog](architecture.md#module-catalog): the concept's owner should have been
   extended instead. Known cases are in the
   [consolidation backlog](architecture.md#consolidation-backlog); report only new ones, or
   known ones that grew.
2. **Baselines that grew.** Any entry added to or raised in `SIZE_BASELINE`,
   `TOO_MANY_BASELINE` or `SUPPRESSION_BASELINE` in
   [`tests/test_architecture.py`](../tests/test_architecture.py), any new exception in the
   dictionaries the `_check` rules there take, and any new name in vulture's whitelist in
   `pyproject.toml`. Each needs a reason in its commit; report the ones without.
3. **Suppressions.** New mypy type-ignore and noqa comments (the ratchet counts them, but a
   commit may raise its pin), and broad `except Exception` added without a comment saying why.
4. **Test-only code in `src/`.** Run `uv run vulture src scripts`: what it reports is kept
   alive only by tests. The known test hooks are `wait_until_idle` and the
   `clear_*_strategy_cache` aliases; `StreamMode.ON` is reached by its value. Report the rest.
5. **Docs left behind.** A renamed or removed concept still named in `docu/` or AGENTS.md
   that `tests/test_docs.py` does not catch, such as a term in prose rather than in backticks.

## Output

One GitHub issue labelled `rules-review`, titled with the date and the commit range. One
section per finding: the files, what rule it breaks, and the smallest fix. No findings is a
result too: say so in the issue and close it. Do not fix anything in the review itself; the
fixes are ordinary changes.
