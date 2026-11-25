// package.json (menus, keybindings) and the code that feeds it are coupled only by strings: a
// `when` clause against the context object a webview row hands the menu, `ger.*` context keys
// against `setContext`, command ids against what is registered. Nothing else notices when one side moves.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";

import { ChainRowContext, allRowContexts, chainRows, walkRows } from "../src/chainRows";
import { member, overview, reviewChain, section } from "./fixtures";

const root = path.join(__dirname, "..", "..");
const manifest = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const source = (file: string) => fs.readFileSync(path.join(root, "src", file), "utf8");
const allSource = fs
  .readdirSync(path.join(root, "src"))
  .filter((file) => file.endsWith(".ts"))
  .map(source)
  .join("\n");

interface Entry {
  command?: string;
  when?: string;
  group?: string;
  view?: string;
  contents?: string;
  key?: string;
}
const menus: Record<string, Entry[]> = manifest.contributes.menus;
const rowMenu = menus["webview/context"];

type Context = Record<string, string | boolean>;

/**
 * Whether a `when` clause holds for a context object: the clauses the row menus use, terms
 * joined by `&&`, each `key == value`, `key` or `!key`. Anything else fails the test.
 */
function holds(when: string, context: Context): boolean {
  return when.split("&&").every((raw) => {
    const term = raw.trim();
    const compared = /^(\w+) == ([\w.-]+)$/.exec(term);
    if (compared) {
      return String(context[compared[1]]) === compared[2];
    }
    const bare = /^(!?)(\w+)$/.exec(term);
    assert.ok(bare, `a when clause the row menus do not use: ${term}`);
    return Boolean(context[bare[2]]) !== (bare[1] === "!");
  });
}

const chainContext = (row: ChainRowContext): Context => ({ webviewId: "ger.overview", ...row });
const describe = (row: ChainRowContext) => `${row.webviewSection}${row.gerUrl ? " url" : ""}${row.gerLocal ? " local" : ""}`;

/** The rows of Review chains (by `describe`) each command of the row menu is offered on. */
function offered(): Map<string, Set<string>> {
  const map = new Map<string, Set<string>>();
  for (const entry of rowMenu.filter((e) => (e.when ?? "").startsWith("webviewId == ger.overview"))) {
    const rows = map.get(entry.command ?? "") ?? new Set<string>();
    allRowContexts()
      .filter((row) => holds(entry.when ?? "", chainContext(row)))
      .forEach((row) => rows.add(describe(row)));
    map.set(entry.command ?? "", rows);
  }
  return map;
}

test("each row action of Review chains is offered on exactly the rows it is meant for", () => {
  const expected: Record<string, (row: ChainRowContext) => boolean> = {
    "ger.review": (row) => !row.gerLocal,
    "ger.checkout": (row) => !row.gerLocal,
    "ger.stack.edit": (row) => row.gerLocal,
    "ger.openInGerrit": (row) => row.gerUrl,
    "ger.agentBrief": (row) => row.webviewSection === "change",
    // Every change has a Change-Id and a commit: the local one, else its current patch set's.
    "ger.copyChangeId": () => true,
    "ger.copySha": () => true,
  };
  const menu = offered();
  assert.deepEqual([...menu.keys()].filter((command) => !(command in expected)), [], "a row action without an expectation here");
  for (const [command, wanted] of Object.entries(expected)) {
    assert.deepEqual([...(menu.get(command) ?? [])].sort(), allRowContexts().filter(wanted).map(describe).sort(), command);
  }
  // A section, the headline or a line of ours hands no row context: the menu offers nothing there.
  assert.ok(rowMenu.every((entry) => !holds(entry.when ?? "", { webviewId: "ger.overview" })));
});

test("a button on a row of Review chains runs a command its context menu offers there too", () => {
  const chain = reviewChain("k", [member(1, "Base", { local: true }), member(2, "Top", { url: null })]);
  const theirs = reviewChain("t", [member(3, "Theirs")]);
  const rows = chainRows(overview([section("outgoing", [chain]), section("to-review", [theirs])]), { sort: "state", active: new Set(), expanded: {} });
  const menu = offered();
  const buttons = walkRows(rows, true).flatMap(({ row }) => (row.context ? row.actions.map((action) => [action.command, describe(row.context as ChainRowContext)]) : []));
  assert.ok(buttons.length >= 4, "the rows have buttons");
  for (const [command, row] of buttons) {
    assert.ok(menu.get(command)?.has(row), `${command} on a ${row} row`);
  }
});

test("the context menus of the webviews read only what their rows hand over", () => {
  // media/stack.js builds each commit row's context object; chainRows.ts each row's of Review chains.
  const page = fs.readFileSync(path.join(root, "media", "stack.js"), "utf8");
  const handed: Record<string, Set<string>> = {
    "ger.stack": new Set([...page.matchAll(/^\s+(ger\w+|webviewSection):/gm)].map((m) => m[1])),
    "ger.overview": new Set(Object.keys(allRowContexts()[0])),
  };
  for (const entry of rowMenu) {
    const when = entry.when ?? "";
    const view = /^webviewId == (ger\.stack(?= && webviewSection == commit\b)|ger\.overview)\b/.exec(when)?.[1];
    assert.ok(view, `${entry.command}: a row menu entry names its view (and, in Local stack, its section) first: ${when}`);
    const read = [...when.matchAll(/\b(ger[A-Z]\w*|webviewSection)\b/g)].map((m) => m[1]);
    assert.deepEqual(read.filter((key) => !handed[view].has(key)), [], `${entry.command}: read by a menu, never set by a row`);
  }
  assert.ok(handed["ger.stack"].has("webviewSection"));
});

test("the views are webviews, their pages are packaged, and none takes welcome text from the manifest", () => {
  const views: { id: string; type?: string }[] = manifest.contributes.views.ger;
  assert.deepEqual(views.filter((view) => view.type === "webview").map((view) => view.id), ["ger.overview", "ger.stack", "ger.change"]);
  for (const file of ["common.js", "chains.js", "stack.js", "change.js", "views.css"]) {
    assert.ok(fs.existsSync(path.join(root, "media", file)), file);
  }
  // VS Code draws a manifest's welcome text in tree views only: a webview says it itself (state.ts, welcome and waitingFor).
  assert.equal(manifest.contributes.viewsWelcome, undefined);
  assert.equal(menus["view/item/context"], undefined, "a tree row's menu: no view shows a tree");
});

test("the count of chains to review sits on a tree view that is never shown, and nowhere else", () => {
  // A webview view's badge shows only once the view has been on screen; a hidden tree view's shows from startup.
  const views: { id: string; type?: string; when?: string }[] = manifest.contributes.views.ger;
  assert.deepEqual(views.filter((view) => view.type !== "webview"), [{ id: "ger.badge", name: "Chains to review", when: "false" }]);
  assert.deepEqual([...allSource.matchAll(/\.badge = /g)].length, 1, "one place sets a badge");
  assert.match(source("overviewView.ts"), /createTreeView<never>\("ger\.badge"/);
});

test("every command in a menu or keybinding is declared, and every declared command is registered", () => {
  const declared = new Set<string>(manifest.contributes.commands.map((c: Entry) => c.command));
  const used = [...Object.values(menus).flat(), ...manifest.contributes.keybindings].map((entry: Entry) => entry.command);
  assert.deepEqual(
    used.filter((command) => command && !declared.has(command)),
    [],
    "used in a menu or keybinding, not declared",
  );
  // The table in extension.ts (or, with another command table, anywhere in src): `"ger.x": …` keys.
  const registered = new Set([...allSource.matchAll(/^\s*"(ger\.[\w.]+)":/gm)].map((m) => m[1]));
  assert.deepEqual([...declared].filter((command) => !registered.has(command)), [], "declared, not registered");
  assert.deepEqual([...registered].filter((command) => !declared.has(command)), [], "registered, not declared");
  // Every declared command has a palette decision: shown (when it can work) or hidden (when: false).
  const palette = new Set(menus.commandPalette.map((entry) => entry.command));
  const undecided = [...declared].filter((command) => !palette.has(command) && !/^(ger\.(refresh|showLog|reportIssue))$/.test(command));
  assert.deepEqual(undecided, [], "no commandPalette entry: it would be offered when it cannot work");
});

test("every ger.* context key a when clause reads is set by the code", () => {
  const clauses: string[] = [
    ...Object.values(menus).flat().map((entry) => entry.when ?? ""),
    ...manifest.contributes.keybindings.map((entry: Entry) => entry.when ?? ""),
  ];
  const read = new Set<string>();
  for (const clause of clauses) {
    // Without regex literals and the right-hand side of comparisons (`view == ger.stack` names a view, not a key).
    const bare = clause.replace(/\/(?:\\.|[^/\\])+\//g, "").replace(/(==|!=)\s*[\w.\-]+/g, "$1");
    for (const [key] of bare.matchAll(/\bger\.\w+/g)) {
      read.add(key);
    }
  }
  const set = new Set([...allSource.matchAll(/"setContext",\s*"(ger\.\w+)"/g)].map((m) => m[1]));
  assert.deepEqual([...read].filter((key) => !set.has(key)).sort(), [], "read in package.json, never set: the menu can never show");
  assert.deepEqual([...set].filter((key) => !read.has(key)).sort(), [], "set, never read in package.json");
});

test("stepping through comments is a command and a key, not an icon in the Change view's title bar", () => {
  const title = menus["view/title"].filter((entry) => /view == ger\.change\b/.test(entry.when ?? "")).map((entry) => entry.command);
  const palette = menus.commandPalette.filter((entry) => entry.when !== "false").map((entry) => entry.command);
  for (const command of ["ger.nextComment", "ger.prevComment"]) {
    assert.ok(!title.includes(command), `${command} is back in the Change view's title bar`);
    assert.ok(palette.includes(command), `${command} is not in the command palette`);
  }
});

test("a reply in an editor thread is Save or Cancel, with Gerrit's Resolved checkbox as a toggle in the thread's header", () => {
  const reply = menus["comments/commentThread/context"].filter((entry) => !(entry.when ?? "").includes("&& commentThreadIsEmpty"));
  assert.deepEqual(reply.map((entry) => entry.command), ["ger.thread.reply", "ger.thread.cancel"]);
  // VS Code empties the reply box when any button by it runs: a toggle there would lose what you typed.
  const header = menus["comments/commentThread/title"];
  assert.deepEqual(
    header.map((entry) => [entry.command, entry.when]),
    [
      ["ger.thread.markResolved", "commentController == ger && commentThread == unresolved"],
      ["ger.thread.markUnresolved", "commentController == ger && commentThread == resolved"],
    ],
  );
  for (const value of ["resolved", "unresolved", "yours"]) {
    assert.ok(source("comments.ts").includes(`"${value}"`), `comments.ts no longer sets the thread context ${value}`);
  }
});

test("the box of a comment you are editing is Save, Cancel and Discard, as on Gerrit; Discard deletes as the trash does", () => {
  const box = menus["comments/comment/context"];
  // VS Code draws a comment box's buttons right to left: Save bottom right, then Cancel, Discard, as on Gerrit.
  assert.deepEqual(box.map((entry) => [entry.command, entry.group]), [
    ["ger.comment.save", "inline@1"],
    ["ger.comment.cancel", "inline@2"],
    ["ger.comment.discard", "inline@3"],
  ]);
  // Only your unpublished comments are edited; Discard goes where Delete goes, never on a new comment's box.
  const trash = menus["comments/comment/title"].find((entry) => entry.command === "ger.comment.delete");
  assert.equal(box[2].when, trash?.when);
  assert.ok(!menus["comments/commentThread/context"].some((entry) => entry.command === "ger.comment.discard"));
  // One way to delete: the same handler, so the same question before anything is deleted.
  const handler = (command: string) => source("extension.ts").match(new RegExp(`"${command.replace(/\./g, "\\.")}": \\(([^)]*)\\) => ([^\\n]*)`))?.slice(1);
  assert.ok(handler("ger.comment.delete"), "ger.comment.delete is not registered");
  assert.deepEqual(handler("ger.comment.discard"), handler("ger.comment.delete"));
  // The Change view's Discard runs the row's trash too (test/changePage.test.ts presses it).
  assert.match(source("changeView.ts"), /executeCommand<[^>]*>\("ger\.chain\.delete", arg\)/);
});

test("Esc in a ger comment box first leaves the box, then closes the thread; edit boxes and new comments keep VS Code's Esc", () => {
  const esc: Entry[] = manifest.contributes.keybindings.filter((entry: Entry) => entry.key === "escape");
  const box = esc.find((entry) => entry.command === "ger.comment.escape")?.when ?? "";
  assert.ok(box.includes("commentEditorFocused") && box.includes("commentController == ger"));
  assert.ok(box.includes("!commentThreadIsEmpty") && box.includes("!comment"), "a new comment box or an edit box has no comment to step back to");
  const close = esc.filter((entry) => entry.command === "ger.comment.close").map((entry) => entry.when ?? "");
  assert.equal(close.length, 2);
  assert.ok(close.every((when) => when.includes("!commentEditorFocused")), "Esc in a box never closes the thread at once");
  assert.deepEqual(esc.map((entry) => entry.command).filter((command) => !/^ger\.comment\.(escape|close)$/.test(command ?? "")), []);
});
