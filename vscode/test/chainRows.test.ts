// What Review chains shows (src/chainRows.ts), and what it says while ger is not running
// (src/state.ts, welcome): the rows as data, before any page draws them.

import assert from "node:assert/strict";
import { test } from "node:test";

import { ChainRow, chainDetail, chainLines, chainRows, findRow, walkRows } from "../src/chainRows";
import { IncompatibleServe } from "../src/compat";
import { GerState, WELCOMED, welcome } from "../src/state";
import { SYNC_ICONS, stackVm } from "../src/stackRows";
import { commit, member, never, overview, reviewChain, section, stack } from "./fixtures";

const options = { sort: "state" as const, active: new Set<string>(), expanded: {} };

/** Your chain of three (the top one with CI failed, the base in your stack) and one change to review. */
function inbox() {
  const mine = reviewChain(
    "mine",
    [member(100, "Base", { local: true, verified: 1, code_review: 2 }), member(101, "Middle", { comments_unresolved: 2, attention_reasons: ["unresolved-comments"] }), member(102, "Top", { verified: -1, attention_reasons: ["ci-failed"], url: null })],
    { attention_reasons: ["ci-failed"], verified: -1, comments_unresolved: 2 },
  );
  const theirs = reviewChain("theirs", [member(200, "Theirs", { verified: 1 })], { owner: { name: "bob", email: null }, unreviewed_age_seconds: 600, attention_reasons: [], severity: "ok" });
  return { mine, theirs, overview: overview([section("to-review", [theirs]), section("outgoing", [mine], { ci_failures: 1, comments: 1 })]) };
}

test("the rows: what needs you, your chains first, then the ones to review; a chain lists its changes newest first", () => {
  const rows = chainRows(inbox().overview, options);
  assert.deepEqual(
    walkRows(rows, true).map(({ row, depth }) => `${"  ".repeat(depth)}${row.kind} ${row.label}`),
    ["info Nothing needs you right now", "section Outgoing", "  chain Top", "    change Top", "    change Middle", "    change Base", "section To review", "  chain Theirs"],
  );
  assert.deepEqual(rows[0], { ...rows[0], icon: "pass", tone: "good", target: null, context: null });
});

test("a section starts open and a chain closed; what you opened or closed by hand stays so", () => {
  const { overview: answer, mine } = inbox();
  const open = (rows: ChainRow[]) => walkRows(rows, false).map(({ row }) => row.label);
  assert.deepEqual(open(chainRows(answer, options)), ["Nothing needs you right now", "Outgoing", "Top", "To review", "Theirs"]);
  const expanded = { [`chain:outgoing/${mine.key}`]: true, "section:to-review": false };
  assert.deepEqual(open(chainRows(answer, { ...options, expanded })), ["Nothing needs you right now", "Outgoing", "Top", "Top", "Middle", "Base", "To review"]);
});

test("a chain row stands for its top change; a chain of one is that change, and opens nothing", () => {
  const rows = chainRows(inbox().overview, options);
  const chain = findRow(rows, "Top") as ChainRow;
  assert.deepEqual([chain.kind, chain.target, chain.context], ["chain", { chain: "mine", number: 102 }, { webviewSection: "chain", gerUrl: false, gerLocal: false }]);
  const single = findRow(rows, "Theirs") as ChainRow;
  assert.deepEqual([single.kind, single.children, single.target, single.context], ["chain", null, { chain: "theirs", number: 200 }, { webviewSection: "change", gerUrl: true, gerLocal: false }]);
  const base = findRow(chain.children ?? [], "Base") as ChainRow;
  assert.deepEqual([base.detail, base.context], ["100 · in your stack", { webviewSection: "change", gerUrl: true, gerLocal: true }]);
});

test("votes and comments are the Local stack's badges in their columns; the detail says the rest", () => {
  const { mine, theirs, overview: answer } = inbox();
  const rows = chainRows(answer, options);
  const badges = (row: ChainRow | undefined) => row?.badges.map((badge) => badge && `${badge.icon} ${badge.text}`);
  assert.deepEqual(badges(findRow(rows, "Top")), ["comment-unresolved 2", null, "error "]);
  assert.deepEqual(badges(findRow(findRow(rows, "Top")?.children ?? [], "Base")), [null, "thumbsup +2", "pass "]);
  assert.equal(chainDetail(mine, "outgoing"), "3 changes · active 4h ago");
  assert.equal(chainDetail(theirs, "to-review"), "bob · 1 change · waiting 10m · active 4h ago");
  const outgoing = findRow(rows, "Outgoing") as ChainRow;
  assert.deepEqual([outgoing.detail, outgoing.tooltip], ["1 chain · 1 with failed CI · 1 with comments", "owner:self is:open"]);
  assert.equal(findRow(chainRows(answer, { ...options, sort: "newest" }), "Outgoing")?.detail, "1 chain · 1 with failed CI · 1 with comments · newest first");
});

test("in front of a change of your stack is Local stack's sync icon for its commit; anyone else's change has none", () => {
  const ahead = commit("Base", { sha: "100".padEnd(40, "a"), patchset_status: "newer", code_change: "rebased" });
  const rows = chainRows(inbox().overview, { ...options, stack: stack([ahead]) });
  const base = findRow(findRow(rows, "Top")?.children ?? [], "Base");
  assert.deepEqual([base?.sync, base?.syncIcon, base?.icon], ["rebased", SYNC_ICONS.rebased, null]);
  assert.equal(base?.syncTitle, stackVm(stack([ahead]), undefined, never).rows[0].syncTitle, "the very words of its Local stack row");
  for (const label of ["Top", "Theirs"]) {
    assert.deepEqual([findRow(rows, label)?.sync, findRow(rows, label)?.icon], [null, null], label);
  }
  // A chain row is its top change: in your stack, its commit's icon.
  const mine = reviewChain("mine", [member(100, "Base", { local: true })]);
  assert.equal(findRow(chainRows(overview([section("outgoing", [mine])]), { ...options, stack: stack([ahead]) }), "Base")?.sync, "rebased");
  // Not in the stack the model holds (it moved since): no icon rather than a guess.
  assert.equal(findRow(chainRows(overview([section("outgoing", [mine])]), options), "Base")?.sync, null);
});

test("new activity is a mark on the chain, and its hover says so with the chain's reasons", () => {
  const { mine, overview: answer } = inbox();
  const chain = findRow(chainRows(answer, { ...options, active: new Set([mine.key]) }), "Top") as ChainRow;
  assert.equal(chain.active, true);
  assert.deepEqual(chain.tooltip.split("\n"), ["Top", "widget · main · alice", "CI failed", "New activity since you last looked."]);
  assert.match(chainLines({ rows: [chain] })[0], /^Top — ● new activity · 3 changes · active 4h ago {2}\[comments 2, ci bad\] {2}\{chain\}$/);
});

test("the buttons of a row are the tree's inline actions: review or check out someone's change, edit your own, open it on Gerrit", () => {
  const rows = chainRows(inbox().overview, options);
  const commands = (row: ChainRow | undefined) => row?.actions.map((action) => action.command);
  assert.deepEqual(commands(findRow(rows, "Theirs")), ["ger.review", "ger.checkout", "ger.openInGerrit"]);
  assert.deepEqual(commands(findRow(findRow(rows, "Top")?.children ?? [], "Base")), ["ger.stack.edit", "ger.openInGerrit"]);
  assert.deepEqual(commands(findRow(rows, "Top")), [], "a chain of several: its menu, not buttons");
});

test("the headline leads and runs Open the Most Important Change; an inbox that could not be read says why, under it", () => {
  const headline = { section: "local" as const, reason: "rebase" as const, severity: "error" as const, stop: "conflict" as const, chain: null, number: 101, subject: "Middle", sha: null, url: null, text: "Conflict in 101" };
  const rows = chainRows(overview([], { headline, error: { code: "GERRIT", message: "Gerrit unreachable" } }), options);
  assert.deepEqual(rows.map((row) => [row.kind, row.label, row.icon, row.tone, row.command]), [
    ["headline", "Conflict in 101", "target", "bad", "ger.openHeadline"],
    ["info", "Gerrit unreachable", "error", "bad", null],
  ]);
  assert.deepEqual(chainRows(undefined, options), []);
});

test("while ger is not running Review chains says why, with the next step as buttons: every state but ready", () => {
  const states: GerState[] = ["starting", "ready", "untrusted", "no-repo", "no-executable", "setup", "incompatible", "failed"];
  assert.deepEqual(states.filter((state) => welcome(state)).sort(), [...WELCOMED].sort());
  assert.equal(welcome("ready"), undefined);
  const links = (state: GerState) => welcome(state)?.flatMap((line) => line.links.map((link) => link.label));
  assert.deepEqual(links("no-executable"), ["Install ger", "Retry", "Open Settings"]);
  assert.deepEqual(welcome("no-executable")?.[1].links[0], { label: "Open Settings", command: "workbench.action.openSettings", args: ["ger.executable"] });
  assert.deepEqual(links("setup"), ["Run ger setup", "Retry"]);
  assert.deepEqual(links("failed"), ["Retry", "Show Log"]);
  assert.match(welcome("no-repo", { emptyWorkspace: true })?.[0].text ?? "", /^Open a folder with a Gerrit checkout/);
  assert.match(welcome("no-repo")?.[0].text ?? "", /^None of the folders in this window is in a git checkout/);
  // An API version it cannot use: the refusal, which names the versions, comes first.
  const refusal = new IncompatibleServe("3.0", "2.1", false);
  assert.equal(welcome("incompatible", { incompatible: refusal })?.[0].text, refusal.message);
  assert.deepEqual(chainLines({ welcome: welcome("setup"), rows: [] }), [
    "This repository is not set up for Gerrit yet: ger needs its web address (`ger.webUrl`) and your credentials, and `ger setup` asks for them.  [Run ger setup]  [Retry]",
  ]);
});
