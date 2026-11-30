"""Architecture guardrails: layer direction, one owner per concept, size and interface ratchets.

Every rule carries a table of known exceptions. Each entry is today's debt and names the
item in ``docu/architecture.md`` § Consolidation backlog that retires it. The tables only
shrink: a rule goes red on a new violation *and* on an entry that no longer occurs, so
fixing the debt means deleting its entry here.

Adding an entry is a design decision for a human, not a way to get a change through.
"""

from __future__ import annotations

import argparse
import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

from gerrit_workflow_tools.bash_completion_generator import _parser_builders
from gerrit_workflow_tools.cli_ger import _COMMANDS


PKG = "gerrit_workflow_tools"
PKG_DIR = Path(__file__).resolve().parents[1] / "src" / PKG


def _modules() -> dict[str, Path]:
    """Package-relative path (``core/stack.py``) → file, for every module in the package."""
    return {p.relative_to(PKG_DIR).as_posix(): p for p in sorted(PKG_DIR.rglob("*.py"))}


MODULES = _modules()
SOURCES = {rel: p.read_text(encoding="utf-8") for rel, p in MODULES.items()}


def _rel_for_dotted(dotted: str) -> str | None:
    if dotted != PKG and not dotted.startswith(PKG + "."):
        return None
    parts = dotted.split(".")[1:]
    for candidate in ("/".join(parts) + ".py", "/".join([*parts, "__init__.py"])):
        if candidate in MODULES:
            return candidate
    return None


@dataclass(frozen=True)
class Import:
    importer: str
    target: str
    name: str | None = None


# Extension registries (.ger/<domain>/registry.py) import from the package too; the
# examples stand in for them, so what they use counts as part of a package's interface.
EXAMPLE_DIR = PKG_DIR.parents[1] / "example"
EXAMPLE_SOURCES = {
    f"../example/{p.relative_to(EXAMPLE_DIR).as_posix()}": p.read_text(encoding="utf-8")
    for p in sorted(EXAMPLE_DIR.rglob("*.py"))
}


def _imports() -> list[Import]:
    """Every first-party import, including lazy ones inside functions and TYPE_CHECKING blocks."""
    found: list[Import] = []
    for rel, src in {**SOURCES, **EXAMPLE_SOURCES}.items():
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    target = _rel_for_dotted(alias.name)
                    if target:
                        found.append(Import(rel, target))
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                base = _rel_for_dotted(node.module)
                if base is None:
                    continue
                for alias in node.names:
                    submodule = _rel_for_dotted(f"{node.module}.{alias.name}")
                    if submodule:
                        found.append(Import(rel, submodule))
                    else:
                        found.append(Import(rel, base, alias.name))
    return found


IMPORTS = _imports()

COMMAND_MODULES = {_rel_for_dotted(path.partition(":")[0]) for _desc, path in _COMMANDS.values()}


def _check(rule: str, found: set[str], debt: dict[str, str], fix: str) -> None:
    """Fail on anything in *found* that is not debt, and on debt that is no longer found."""
    new = sorted(found - debt.keys())
    stale = sorted(debt.keys() - found)
    lines: list[str] = []
    if new:
        lines.append(f"{rule} — new violation(s):")
        lines += [f"  {v}" for v in new]
        lines.append(f"  Fix: {fix}")
    if stale:
        lines.append(f"{rule} — exception(s) no longer needed; delete them from {Path(__file__).name}:")
        lines += [f"  {v}" for v in stale]
    assert not lines, "\n".join(lines)


# --- Layer direction ---------------------------------------------------------------


def test_core_imports_only_core() -> None:
    found = {
        f"{i.importer} -> {i.target}"
        for i in IMPORTS
        if i.importer.startswith("core/") and not i.target.startswith("core/") and i.target != "__init__.py"
    }
    _check(
        "core/ imports outside core/",
        found,
        {},
        "core never depends on commands, rendering or prompts. Move the needed logic into core/, "
        "or return data and let the caller render it.",
    )


# The bottom of core: every other module may use these, they use nothing above them.
SUBSTRATE = {
    "core/call_trace.py",
    "core/change_id.py",
    "core/changeish.py",
    "core/config.py",
    "core/config_listing.py",
    "core/config_keys.py",
    "core/config_write.py",
    "core/git_run.py",
}


def test_substrate_stays_at_the_bottom() -> None:
    found = {
        f"{i.importer} -> {i.target}"
        for i in IMPORTS
        if i.importer in SUBSTRATE and i.target not in SUBSTRATE and i.target != "__init__.py"
    }
    _check(
        "core substrate imports upward",
        found,
        {},
        f"{', '.join(sorted(SUBSTRATE))} must not import anything above them.",
    )


def test_render_does_not_import_cli() -> None:
    found = {
        f"{i.importer} -> {i.target}"
        for i in IMPORTS
        if i.importer.startswith("render/") and i.target.startswith("cli_")
    }
    _check(
        "render/ imports the CLI layer",
        found,
        {},
        "render/ formats domain objects; it must not reach into cli_*.",
    )


def test_command_modules_are_leaves() -> None:
    """Nothing imports a command module except the dispatcher and the completion generator."""
    importers_by_design = {"cli_ger.py", "bash_completion_generator.py"}
    found = {
        f"{i.importer} -> {i.target}"
        for i in IMPORTS
        if i.target in COMMAND_MODULES and i.importer not in importers_by_design and i.importer != i.target
    }
    _check(
        "command module imported by another module",
        found,
        {},
        "Behaviour two commands share belongs in core/ (logic), render/ (output) or cli_common.py (runtime).",
    )


def test_no_private_names_imported_across_modules() -> None:
    found = {
        f"{i.importer} -> {i.target}:{i.name}"
        for i in IMPORTS
        if i.name and i.name.startswith("_") and not i.name.startswith("__")
    }
    _check(
        "private name imported from another module",
        found,
        {
            # By design until cli_ger exposes a public registry accessor.
            "bash_completion_generator.py -> cli_ger.py:_ALIASES": "command registry",
            "bash_completion_generator.py -> cli_ger.py:_COMMANDS": "command registry",
        },
        "Promote the helper to a public name in its owning module (move it down a layer if needed). Never copy it.",
    )


def test_argument_groups_come_from_cli_args() -> None:
    """The shared argparse groups have one home, cli_args.py; cli_common.py is the runtime."""
    defined = {
        node.name
        for node in ast.parse(SOURCES["cli_args.py"]).body
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
    }
    found = {
        f"{i.importer} -> {i.name}"
        for i in IMPORTS
        if i.target == "cli_common.py" and i.name in defined and i.importer != "cli_common.py"
    }
    _check(
        "argument group imported from cli_common.py",
        found,
        {},
        "Import argument groups from cli_args.py.",
    )


# --- One owner per concept ---------------------------------------------------------


@dataclass(frozen=True)
class Concept:
    name: str
    pattern: str
    owners: dict[str, str]
    debt: dict[str, str] = field(default_factory=dict)
    scope: str = ""
    fix: str = ""


CONCEPTS = [
    Concept(
        name="git log record separator (%x1e)",
        pattern=r"x1e",
        owners={"core/stack.py": "reads commit rows"},
        fix="Read commit rows through core/stack.py instead of formatting and splitting `git log` yourself.",
    ),
    Concept(
        name="subprocess",
        pattern=r"\bsubprocess\.(run|Popen|call|check_call|check_output)\(",
        owners={
            "core/git_run.py": "runs git",
            "core/git_editor.py": "opens the user's editor (not git)",
            "core/gerrit/event_source.py": "runs ssh for Gerrit's event stream (not git)",
        },
        fix="Run git through core/git_run.py; extend git_run if it lacks what you need.",
    ),
    Concept(
        name="HttpGerritRest construction",
        pattern=r"HttpGerritRest(\.from_settings)?\(",
        owners={
            "core/gerrit/http_rest.py": "defines it",
            "core/gerrit/service.py": "builds its client on first use",
            "cli_fetch_api.py": "GETs raw paths from the real server by purpose",
            "reviewer_catalog.py": "background worker in the push prompt (ADR-0006)",
        },
        fix="Reach Gerrit through the run context's service (run.gerrit).",
    ),
    Concept(
        name="GerritService construction",
        pattern=r"\bGerritService\(",
        owners={"core/run_context.py": "one service per run, opened at the entry point"},
        fix="Take the run context and use run.gerrit; a command gets its run from init_cli_runtime.",
    ),
    Concept(
        name="ChangeInfo field read",
        pattern=r"""(\.get\(|\[)["'](current_revision|revisions|labels|unresolved_comment_count)["']""",
        owners={"core/gerrit/change_view.py": "parses a ChangeInfo once"},
        fix="Read the field from ChangeView.from_payload(payload) instead of the raw dict.",
    ),
    Concept(
        name="attention reason literal",
        pattern=r"""["'](ci-failed|unresolved-comments|no-reviewers|missing-change-id|invalid-change-id|chain-blocked|review-issues|awaiting-review|not-pushed|ahead-of-gerrit|outdated-patchset)["']""",
        owners={"core/attention.py": "decides attention and names its reasons"},
        fix="Use core.attention.Attention. Render maps attention_reasons to text; it never re-derives them.",
    ),
    Concept(
        name="y/n confirmation parsing",
        pattern=r"""in \(\s*["']y["']|== ["']y["']|\[[yY]/[nN]\]""",
        owners={"cli_terminal.py": "ask_choice and confirm parse every prompt's reply"},
        fix="Ask through cli_terminal.confirm, or ask_choice when the answers are not yes and no.",
    ),
    Concept(
        name="'(s)' plural",
        pattern=r"(?<![\w.])[a-z]+\(s\)[ ?{,]",  # `draft(s) `, not a call such as `parse(s)`
        owners={"core/words.py": "counted says a count with its noun, agreeing"},
        debt={
            # A substrate module: it may not import core/words.py. Its --debug-log summary only.
            "core/call_trace.py": "substrate",
        },
        fix="The count is known: say it with core.words.counted (`1 draft`, `2 drafts`).",
    ),
]


def test_each_concept_has_one_owner() -> None:
    failures: list[str] = []
    for concept in CONCEPTS:
        rx = re.compile(concept.pattern)
        found = {
            rel
            for rel, src in SOURCES.items()
            if rel.startswith(concept.scope) and rel not in concept.owners and rx.search(src)
        }
        try:
            _check(
                concept.name, found, concept.debt, f"{concept.fix} Owners: {', '.join(concept.owners) or 'none yet'}."
            )
        except AssertionError as e:
            failures.append(str(e))
    assert not failures, "\n\n".join(failures)


def _is_terminal_io(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id in ("print", "input")
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "write"
        and isinstance(func.value, ast.Attribute)
        and func.value.attr in ("stdout", "stderr")
    )


def test_core_has_no_terminal_io() -> None:
    found = {
        rel
        for rel, src in SOURCES.items()
        if rel.startswith("core/")
        and any(isinstance(n, ast.Call) and _is_terminal_io(n) for n in ast.walk(ast.parse(src)))
    }
    _check(
        "core/ prints or prompts",
        found,
        {},
        "core never prints or prompts. Return data or raise; the command decides what to show or ask.",
    )


# --- Every command uses the shared runtime -----------------------------------------


def test_commands_use_shared_runtime() -> None:
    """AGENTS.md: build the runtime with init_cli_runtime, wrap the body in run_cli_command."""
    found = set()
    for rel in sorted(m for m in COMMAND_MODULES if m):
        for helper in ("init_cli_runtime(", "run_cli_command("):
            if helper not in SOURCES[rel]:
                found.add(f"{rel} lacks {helper[:-1]}")
    _check(
        "command bypasses the shared runtime",
        found,
        {
            # By design: runs from shell startup files, reads no config, and must not load core/.
            "cli_bash_completion.py lacks init_cli_runtime": "import-light",
            "cli_bash_completion.py lacks run_cli_command": "import-light",
        },
        "Call cli_common.init_cli_runtime and wrap the body in cli_common.run_cli_command.",
    )


# --- Ratchets ----------------------------------------------------------------------

MAX_LINES = 800

# Files already over MAX_LINES, pinned at their size. They may only shrink; lower the
# number when they do. A file here that must grow needs an extraction commit first.
# The cap is loose on purpose: a module is judged by its package's interface (below), not
# by its length. A tight cap only rewards splitting one concept over several files.
SIZE_BASELINE: dict[str, int] = {}


def test_module_size_ratchet() -> None:
    problems: list[str] = []
    for rel, src in SOURCES.items():
        n = len(src.splitlines())
        pinned = SIZE_BASELINE.get(rel)
        if pinned is None and n > MAX_LINES:
            problems.append(f"{rel}: {n} lines > {MAX_LINES}. Split it along a concept boundary before adding more.")
        elif pinned is not None and n > pinned:
            problems.append(
                f"{rel}: grew to {n} lines (pinned at {pinned}). Make room first: extract a concept "
                f"into its owner in a separate refactor commit, then add your change."
            )
        elif pinned is not None and n < pinned:
            target = "delete its entry" if n <= MAX_LINES else f"lower its pin to {n}"
            problems.append(f"{rel}: shrank to {n} lines — {target} in SIZE_BASELINE.")
    problems += [f"{rel}: in SIZE_BASELINE but no longer exists." for rel in SIZE_BASELINE if rel not in SOURCES]
    assert not problems, "\n".join(problems)


# --- Package interfaces -------------------------------------------------------------
#
# A package is one directory of the source tree; a subpackage is a package of its own.
# Its interface is what modules outside it import from it: each distinct name, and each
# module imported whole, counted once. Lazy imports count, and so do the example extension
# registries (``example/``, the API a project's registry uses); the tests do not. A package's
# __init__.py re-exports nothing: a command imports only the modules it uses, so a run
# loads only that part of the program.


def _package_of(rel: str) -> str:
    return rel.rpartition("/")[0] or "(root)"


def _interfaces() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for i in IMPORTS:
        package = _package_of(i.target)
        if _package_of(i.importer) != package:
            found.setdefault(package, set()).add(f"{i.target}:{i.name or '*'}")
    return found


# The size of each package's interface. A pin may only go down: lower it when the
# interface shrinks. Raising one, or adding a package, is a design decision for a human.
# A deep package does a lot behind few names.
INTERFACE_BASELINE: dict[str, int] = {
    "(root)": 5,
    "core": 374,
    "core/ci": 22,
    "core/gerrit": 51,
    "render": 73,
    "server": 8,
}


def test_package_interface_ratchet() -> None:
    interfaces = _interfaces()
    packages = {_package_of(rel) for rel in MODULES}
    problems: list[str] = []
    for package in sorted(packages):
        n = len(interfaces.get(package, set()))
        pinned = INTERFACE_BASELINE.get(package)
        if pinned is None:
            problems.append(f"{package}: a package with no pin; its interface has {n} names.")
        elif n > pinned:
            problems.append(
                f"{package}: its interface grew to {n} names (pinned at {pinned}). Use what it already "
                f"offers, or move the code that needs more into the package."
            )
        elif n < pinned:
            problems.append(f"{package}: its interface shrank to {n} names — lower its pin in INTERFACE_BASELINE.")
    problems += [
        f"{p}: in INTERFACE_BASELINE but no longer a package." for p in INTERFACE_BASELINE if p not in packages
    ]
    assert not problems, "\n".join(problems)


def _is_private_module(rel: str) -> bool:
    name = rel.rpartition("/")[2]
    return name.startswith("_") and not name.startswith("__")


def test_private_modules_stay_in_their_package() -> None:
    found = {
        f"{i.importer} -> {i.target}"
        for i in IMPORTS
        if _is_private_module(i.target) and _package_of(i.importer) != _package_of(i.target)
    }
    _check(
        "private module imported from another package",
        found,
        {},
        "A _module is its package's implementation. Import what the package offers publicly, "
        "or make the module public, which widens the package's interface.",
    )


# Modules of a package only that package uses, still public until the package they
# belong in exists (docu/architecture.md § Consolidation backlog: packages by concept).
PUBLIC_INTERNAL_DEBT: dict[str, str] = {
    "core/attention_strategy.py": "packages by concept",
    "core/code_facts.py": "packages by concept",
    "core/config_listing.py": "packages by concept",
    "core/gerrit/cache_facts.py": "packages by concept",
    "core/gerrit/cache_follow_ups.py": "packages by concept",
    "core/gerrit/cache_rows.py": "packages by concept",
    "core/gerrit/cache_schema.py": "packages by concept",
    "core/gerrit/change_queries.py": "packages by concept",
    "core/gerrit/direct_address.py": "packages by concept",
    "core/gerrit/resolution.py": "packages by concept",
    "core/git_version.py": "packages by concept",
    "core/local_comments.py": "packages by concept",
    "core/patchset_history.py": "packages by concept",
    "core/ready_calc.py": "packages by concept",
    "core/replay_session.py": "packages by concept",
    "core/review_chain_graph.py": "packages by concept",
    "core/review_worktree.py": "packages by concept",
    "core/reviewers_strategy.py": "packages by concept",
    "core/tracked_changes.py": "packages by concept",
    "render/comments_markdown.py": "packages by concept",
    "render/detail_lines.py": "packages by concept",
    "server/actions.py": "packages by concept",
    "server/diff_views.py": "packages by concept",
    "server/request.py": "packages by concept",
    "server/stack_views.py": "packages by concept",
    "server/vote.py": "packages by concept",
}


def test_modules_only_their_package_uses_are_private() -> None:
    importers: dict[str, set[str]] = {}
    for i in IMPORTS:
        importers.setdefault(i.target, set()).add(i.importer)
    found = {
        rel
        for rel, by in importers.items()
        if not _is_private_module(rel)
        and not rel.endswith("__init__.py")
        and _package_of(rel) != "(root)"
        and rel not in COMMAND_MODULES
        and all(_package_of(b) == _package_of(rel) for b in by)
    }
    _check(
        "module used only inside its package is public",
        found,
        PUBLIC_INTERNAL_DEBT,
        "Rename it to _<name>.py: it is the package's implementation, not part of its interface.",
    )


# A noqa comment for one of Ruff's size rules (C901 complexity, PLR0912 branches, PLR0913
# arguments, PLR0915 statements) silences the signal that a function should be split.
# Counts per file, over the repository's Python, may only go down.
TOO_MANY_BASELINE = {
    "scripts/audit_test_coverage.py": 1,
    "scripts/test_redundancy/mutrun.py": 2,
    "scripts/test_redundancy/mutsup.py": 3,
    "scripts/test_redundancy/overlap.py": 3,
    "scripts/test_redundancy/verdicts.py": 3,
    "src/gerrit_workflow_tools/cli_changeid.py": 1,
    "src/gerrit_workflow_tools/cli_comment.py": 1,
    "src/gerrit_workflow_tools/cli_config.py": 2,
    "src/gerrit_workflow_tools/cli_edit.py": 3,
    "src/gerrit_workflow_tools/cli_fix.py": 4,
    "src/gerrit_workflow_tools/cli_log.py": 1,
    "src/gerrit_workflow_tools/cli_push.py": 1,
    "src/gerrit_workflow_tools/cli_rebase.py": 3,
    "src/gerrit_workflow_tools/cli_reply.py": 2,
    "src/gerrit_workflow_tools/cli_review.py": 4,
    "src/gerrit_workflow_tools/core/annotated_stack.py": 2,
    "src/gerrit_workflow_tools/core/annotated_targets.py": 1,
    "src/gerrit_workflow_tools/core/attention_strategy.py": 1,
    "src/gerrit_workflow_tools/core/call_trace.py": 1,
    "src/gerrit_workflow_tools/core/change_checkout.py": 1,
    "src/gerrit_workflow_tools/core/change_checkout_apply.py": 1,
    "src/gerrit_workflow_tools/core/ci/service.py": 1,
    "src/gerrit_workflow_tools/core/ci/_findings_tests.py": 1,
    "src/gerrit_workflow_tools/core/ci/strategy.py": 1,
    "src/gerrit_workflow_tools/core/comment_chains.py": 1,
    "src/gerrit_workflow_tools/core/comment_write.py": 2,
    "src/gerrit_workflow_tools/core/config_form.py": 1,
    "src/gerrit_workflow_tools/core/edit_attention_walk.py": 1,
    "src/gerrit_workflow_tools/core/ger_registry.py": 2,
    "src/gerrit_workflow_tools/core/gerrit/cache.py": 1,
    "src/gerrit_workflow_tools/core/gerrit/cache_follow_ups.py": 2,
    "src/gerrit_workflow_tools/core/gerrit/change_resolution.py": 5,
    "src/gerrit_workflow_tools/core/gerrit/event_stream.py": 1,
    "src/gerrit_workflow_tools/core/gerrit/service.py": 1,
    "src/gerrit_workflow_tools/core/gerrit_show.py": 5,
    "src/gerrit_workflow_tools/core/git_run.py": 2,
    "src/gerrit_workflow_tools/core/http_connect.py": 1,
    "src/gerrit_workflow_tools/core/inbox.py": 1,
    "src/gerrit_workflow_tools/core/push.py": 3,
    "src/gerrit_workflow_tools/core/push_checks.py": 1,
    "src/gerrit_workflow_tools/core/push_options.py": 1,
    "src/gerrit_workflow_tools/core/push_reviewers.py": 3,
    "src/gerrit_workflow_tools/core/ready_calc.py": 2,
    "src/gerrit_workflow_tools/core/ready_strategy.py": 2,
    "src/gerrit_workflow_tools/core/reorder.py": 1,
    "src/gerrit_workflow_tools/core/reorder_preview.py": 2,
    "src/gerrit_workflow_tools/core/review_chain.py": 2,
    "src/gerrit_workflow_tools/core/review_delta.py": 1,
    "src/gerrit_workflow_tools/core/review_target.py": 1,
    "src/gerrit_workflow_tools/core/reviewers_strategy.py": 1,
    "src/gerrit_workflow_tools/core/reword.py": 1,
    "src/gerrit_workflow_tools/core/step_outcome.py": 1,
    "src/gerrit_workflow_tools/push_confirm.py": 4,
    "src/gerrit_workflow_tools/push_input_line.py": 1,
    "src/gerrit_workflow_tools/push_input_prompt.py": 2,
    "src/gerrit_workflow_tools/push_outcome.py": 1,
    "src/gerrit_workflow_tools/rebase_enricher.py": 2,
    "src/gerrit_workflow_tools/rebase_run.py": 2,
    "src/gerrit_workflow_tools/render/ci_content.py": 1,
    "src/gerrit_workflow_tools/render/comments.py": 2,
    "src/gerrit_workflow_tools/render/comments_markdown.py": 2,
    "src/gerrit_workflow_tools/render/commit_row.py": 1,
    "src/gerrit_workflow_tools/reviewer_catalog.py": 1,
    "src/gerrit_workflow_tools/server/activity.py": 2,
    "src/gerrit_workflow_tools/server/diff_views.py": 1,
    "src/gerrit_workflow_tools/server/httpd.py": 1,
    "src/gerrit_workflow_tools/server/views.py": 1,
    "tests/change_store.py": 4,
    "tests/integration/integration_helpers.py": 1,
}

_REPO = PKG_DIR.parents[1]
_NOQA = re.compile(r"#\s*noqa:([^#\n]*)")
_SIZE_RULE = re.compile(r"\b(?:C901|PLR09\d\d)\b")


def test_too_many_noqa_ratchet() -> None:
    found: dict[str, int] = {}
    for top in ("src", "tests", "scripts"):
        for p in sorted((_REPO / top).rglob("*.py")):
            codes = _NOQA.findall(p.read_text(encoding="utf-8"))
            found[p.relative_to(_REPO).as_posix()] = sum(len(_SIZE_RULE.findall(c)) for c in codes)
    problems: list[str] = []
    for rel, n in found.items():
        pinned = TOO_MANY_BASELINE.get(rel, 0)
        if n > pinned:
            problems.append(
                f"{rel}: {n} size-rule noqa (C901/PLR09xx; pinned at {pinned}). "
                "Split the function instead of silencing Ruff."
            )
        elif n < pinned:
            target = "delete its entry" if n == 0 else f"lower its pin to {n}"
            problems.append(f"{rel}: down to {n} size-rule noqa — {target} in TOO_MANY_BASELINE.")
    problems += [f"{rel}: in TOO_MANY_BASELINE but no longer exists." for rel in TOO_MANY_BASELINE if rel not in found]
    assert not problems, "\n".join(problems)


# Other suppressions, counted per tree: mypy's type-ignore comments and every noqa code that
# is not a size rule above. Each hides a finding instead of fixing it, so the totals may only go down.
SUPPRESSION_BASELINE = {
    ("src", "type: ignore"): 13,
    ("src", "noqa"): 0,
    ("tests", "type: ignore"): 33,
    ("tests", "noqa"): 8,
    ("scripts", "type: ignore"): 2,
    ("scripts", "noqa"): 0,
}

_TYPE_IGNORE = re.compile(r"#\s*type:\s*ignore\b")
_ANY_NOQA = re.compile(r"#\s*noqa\b(:[^#\n]*)?")
_NOQA_CODE = re.compile(r"\b[A-Z]+\d+\b")


def _other_noqa_count(src: str) -> int:
    n = 0
    for m in _ANY_NOQA.finditer(src):
        codes = _NOQA_CODE.findall(m.group(1) or "")
        n += 1 if not codes else sum(not _SIZE_RULE.fullmatch(c) for c in codes)
    return n


def test_suppression_ratchet() -> None:
    found = dict.fromkeys(SUPPRESSION_BASELINE, 0)
    for top in ("src", "tests", "scripts"):
        for p in (_REPO / top).rglob("*.py"):
            src = p.read_text(encoding="utf-8")
            found[top, "type: ignore"] += len(_TYPE_IGNORE.findall(src))
            found[top, "noqa"] += _other_noqa_count(src)
    problems: list[str] = []
    for (top, kind), n in found.items():
        pinned = SUPPRESSION_BASELINE[top, kind]
        if n > pinned:
            problems.append(f"{top}/: {n} `# {kind}` (pinned at {pinned}). Fix the finding instead of silencing it.")
        elif n < pinned:
            problems.append(f"{top}/: down to {n} `# {kind}` — lower its pin in SUPPRESSION_BASELINE.")
    assert not problems, "\n".join(problems)


# --- One flag, one definition ------------------------------------------------------


def _command_parsers() -> dict[str, argparse.ArgumentParser]:
    """Every parser ``ger`` builds, by command (``cache clear`` for a subcommand's)."""
    found: dict[str, argparse.ArgumentParser] = {}

    def walk(name: str, parser: argparse.ArgumentParser) -> None:
        found[name] = parser
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for sub, child in action.choices.items():
                    walk(f"{name} {sub}", child)

    for name, build in sorted(_parser_builders().items()):
        walk(name, build())
    return found


PARSERS = _command_parsers()

# "With --publish: skip the confirmation." scopes a shared flag to one mode of its command.
_SCOPED_HELP = re.compile(r"^With --[\w-]+: ")


def _flag_definition(action: argparse.Action) -> tuple[object, ...]:
    text = _SCOPED_HELP.sub("", action.help or "")
    return (
        tuple(action.option_strings),
        type(action).__name__,
        action.metavar,
        tuple(action.choices) if action.choices else None,
        text[:1].upper() + text[1:],
    )


def _flag_uses() -> dict[str, dict[str, argparse.Action]]:
    """Long flag → command → its action, for every flag more than one command takes."""
    uses: dict[str, dict[str, argparse.Action]] = {}
    for command, parser in PARSERS.items():
        for action in parser._actions:
            longs = [o for o in action.option_strings if o.startswith("--")]
            if longs and action.dest != "help":
                uses.setdefault(longs[0], {})[command] = action
    return {flag: by_command for flag, by_command in uses.items() if len(by_command) > 1}


def test_a_flag_means_one_thing() -> None:
    """A flag two commands take is one definition: short option, action, metavar and help.

    ``ger show --branch`` and ``ger ci --branch`` are the same question, so they get the same
    answer from one helper in ``cli_args.py``. A leading ``With --x:`` only scopes the help to a
    mode of the command. An exception is either a flag that deliberately means something else
    per command (``--flag``) or one command's own, different flag of that name (``command --flag``).
    """
    exceptions = {
        # Deliberate: the same word, a different thing in each command. Not renamed in this pass.
        "--all": "push: past the ready boundary; inbox: every project; sha: every ref; fix -a: git commit -a",
        "--force": "checkout: replace a local version; push: over a diverged patchset; review: move change-<n>",
        "--discard": "comment: a comment by id; reply: your draft in the chain",
        "--done": "reply: reply 'Done'; review: leave the review",
        "--edit": "comment: a comment by id; reword: stop to amend",
        "--local": "comment: a local draft; setup: this repository's config",
        "--url": "log, inbox: print URLs (--show-url); setup: the Gerrit URL to use",
        "--verbose": "each command's own richer output; hidden where it does nothing",
        "--change": "one helper (add_change_option); the help says what the command does with the change",
        "--format": "one helper (add_output_format_args); the help names the command's ai view",
        "checkout --branch": "the branch to put the change on, not the branch whose stack is read",
        "review --next": "the next change in the review chain, not the next edit-attention commit",
    }
    found: set[str] = set()
    for flag, by_command in _flag_uses().items():
        definitions = {command: _flag_definition(action) for command, action in by_command.items()}
        own = {command for command in definitions if f"{command} {flag}" in exceptions}
        rest = {definitions[command] for command in definitions.keys() - own}
        # A command's own flag is still needed only while it differs from what the others define.
        found |= {f"{command} {flag}" for command in own if definitions[command] not in rest}
        if len(rest) > 1:
            found.add(flag)
    _check(
        "one flag, several definitions",
        found,
        exceptions,
        "Register the flag through its shared helper in cli_args.py (add one there if the flag has none), "
        "so every command defines it the same way.",
    )


# --- Help text style ---------------------------------------------------------------


def _help_texts() -> dict[str, str]:
    """``command flag`` → help text, for every advertised argument and subcommand of every parser."""
    texts: dict[str, str] = {}
    for command, parser in PARSERS.items():
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for choice in action._choices_actions:
                    if choice.help:
                        texts[f"{command} {choice.dest}"] = choice.help
            elif action.help and action.help != argparse.SUPPRESS and action.dest != "help":
                longs = [o for o in action.option_strings if o.startswith("--")] or [action.dest]
                texts[f"{command} {longs[0]}"] = action.help
    return texts


def _style_problems(text: str) -> list[str]:
    text = text.strip()
    problems = []
    if text[:1].isalpha() and not text[:1].isupper():
        problems.append("starts lower case")
    if not text.endswith("."):
        problems.append("no final period")
    if "``" in text or "**" in text:
        problems.append("RST markup (``code`` or **bold**)")
    return problems


def test_help_text_style() -> None:
    """The style in the cli_args.py docstring: sentence case, a final period, plain text.

    ``--help`` is printed as is, so RST markup shows up as literal backticks and asterisks.
    """
    found = {
        f"{key}: {', '.join(problems)}"
        for key, text in _help_texts().items()
        if (problems := _style_problems(text % {"prog": "ger"} if "%(" in text else text.replace("%%", "%")))
    }
    _check(
        "help text off the house style",
        found,
        {},
        "Sentence case, end with a period, `single backticks` at most (cli_args.py docstring).",
    )
