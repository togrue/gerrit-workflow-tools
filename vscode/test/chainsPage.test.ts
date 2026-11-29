// The Review chains page (media/chains.js) run on the stand-in DOM of fakePage.ts: a tree with one
// selected row, what a click, a key or a right-click does, what the extension is told to open or
// to remember, and what the page says while ger is not running.

import assert from "node:assert/strict";
import { test } from "node:test";

import { ChainsVm, chainRows } from "../src/chainRows";
import { welcome } from "../src/state";
import { FakeElement, fakePage } from "./fakePage";
import { member, overview, reviewChain, section } from "./fixtures";

/** Your chain of two (Top over Base, row 101) and someone's single change (row 200), as the extension draws them. */
function model(expanded: Record<string, boolean> = {}): ChainsVm {
  const mine = reviewChain("mine", [member(100, "Base", { local: true }), member(101, "Top")]);
  const theirs = reviewChain("theirs", [member(200, "Theirs")]);
  return { rows: chainRows(overview([section("outgoing", [mine]), section("to-review", [theirs])]), { sort: "state", active: new Set(), expanded }) };
}

function chainsPage(vm: ChainsVm = model()) {
  const page = fakePage("chains", vm);
  const list = () => page.root.querySelector(".list") as FakeElement;
  const labels = () => list().querySelectorAll(".row").map((element) => element.querySelector(".label")?.textContent);
  const row = (label: string, nth = 0) => list().querySelectorAll(".row").filter((element) => element.querySelector(".label")?.textContent === label)[nth] as FakeElement;
  const selected = () =>
    list()
      .querySelectorAll(".row")
      .filter((element) => element.classList.contains("selected"))
      .map((element) => element.querySelector(".label")?.textContent);
  const posts = (type: string) => (page.flush(), page.posted).filter((message) => message.type === type);
  const click = (label: string, init = {}, nth = 0) => {
    row(label, nth).dispatch("click", init);
    page.flush();
  };
  const key = (name: string, init = {}) => {
    const event = list().dispatch("keydown", { key: name, ...init });
    page.flush();
    return event;
  };
  return { ...page, list, labels, row, selected, posts, click, key };
}

test("the rows are a tree: sections and chains open, a chain row its top change's number, each row with its level and whether it is open", () => {
  const page = chainsPage();
  assert.equal(page.list().getAttribute("role"), "tree");
  assert.deepEqual(page.labels(), ["Nothing needs you right now", "Outgoing", "101", "Top", "Base", "To review", "200", "Theirs"]);
  assert.deepEqual(
    ["Outgoing", "101", "Theirs"].map((label) => [page.row(label).getAttribute("role"), page.row(label).getAttribute("aria-level"), page.row(label).getAttribute("aria-expanded")]),
    [
      ["treeitem", "1", "true"],
      ["treeitem", "2", "true"],
      ["treeitem", "3", null],
    ],
  );
  // The bar after the number, best first; a dot in front of each change.
  const bar = page.row("101").querySelector(".progress") as FakeElement;
  assert.deepEqual(bar.querySelectorAll("span").map((cell) => cell.classList.contains("progress-unreviewed")), Array(10).fill(true), "ten cells, as ger inbox draws them");
  assert.equal(page.row("Top").querySelector(".mark")?.classList.contains("progress-unreviewed"), true);
});

test("a click on a chain shows its top change, its chevron opens or closes it and the extension is told to remember; a click on a change shows it", () => {
  const page = chainsPage();
  page.click("101");
  assert.deepEqual(page.posts("open"), [{ type: "open", target: { chain: "mine", number: 101 }, keepFocus: true }], "the entry point");
  assert.deepEqual(page.posts("expand"), [], "a click on the number leaves the tree as it is");
  (page.row("101").querySelector(".twist") as FakeElement).click();
  page.flush();
  assert.deepEqual(page.labels(), ["Nothing needs you right now", "Outgoing", "101", "To review", "200", "Theirs"]);
  assert.deepEqual(page.posts("expand"), [{ type: "expand", key: "chain:outgoing/mine", open: false }]);
  page.posted.length = 0;
  page.click("Theirs");
  assert.deepEqual(page.posts("open"), [{ type: "open", target: { chain: "theirs", number: 200 }, keepFocus: true }]);
  // What the extension sends back keeps it closed.
  page.send({ type: "render", vm: model({ "chain:outgoing/mine": false }) });
  assert.equal(page.labels().length, 6);
});

test("one row at a time: Shift and Ctrl do not add to the selection", () => {
  const page = chainsPage();
  page.click("101");
  page.click("Theirs", { shiftKey: true });
  assert.deepEqual(page.selected(), ["Theirs"]);
  page.click("Top", { ctrlKey: true });
  assert.deepEqual(page.selected(), ["Top"]);
  assert.equal(page.key("a", { ctrlKey: true }).defaultPrevented, false, "Ctrl+A is VS Code's");
});

test("Left closes a row, then steps out; Right opens it, then steps into it; walking shows each change and a chain's top, the keyboard staying", () => {
  const page = chainsPage();
  page.click("Nothing needs you right now");
  page.key("ArrowDown");
  page.key("ArrowDown");
  assert.deepEqual(page.selected(), ["101"]);
  page.key("ArrowDown");
  assert.deepEqual(page.selected(), ["Top"]);
  page.key("ArrowDown");
  assert.deepEqual(page.selected(), ["Base"]);
  assert.deepEqual(page.posts("open").map((message) => [message.target, message.keepFocus]), [
    [{ chain: "mine", number: 101 }, true],
    [{ chain: "mine", number: 101 }, true],
    [{ chain: "mine", number: 100 }, true],
  ]);
  page.key("ArrowLeft");
  assert.deepEqual(page.selected(), ["101"], "out to the chain");
  assert.ok(page.key("ArrowLeft").defaultPrevented);
  assert.equal(page.row("101").getAttribute("aria-expanded"), "false");
  page.key("ArrowRight");
  assert.equal(page.row("101").getAttribute("aria-expanded"), "true");
  page.key("ArrowRight");
  assert.deepEqual(page.selected(), ["Top"], "into it");
  page.key("ArrowLeft");
  page.key("ArrowLeft");
  page.key("ArrowLeft");
  assert.deepEqual(page.selected(), ["Outgoing"]);
  page.key("Enter");
  assert.deepEqual(page.labels(), ["Nothing needs you right now", "Outgoing", "To review", "200", "Theirs"], "Enter on a section closes it");
});

test("typing a letter walks to the next row that starts with it", () => {
  const page = chainsPage();
  page.click("Nothing needs you right now");
  assert.ok(page.key("t").defaultPrevented);
  assert.deepEqual(page.selected(), ["Top"]);
  page.flush(); // the pause ends the word
  page.key("t");
  assert.deepEqual(page.selected(), ["To review"]);
  page.flush();
  page.key("t");
  page.key("h");
  assert.deepEqual(page.selected(), ["Theirs"]);
});

test("a row's buttons run their command on that change; its context object names it for the menu", () => {
  const page = chainsPage();
  const button = page.row("Theirs").querySelectorAll("button").find((element) => element.getAttribute("data-command") === "ger.review") as FakeElement;
  button.click();
  assert.deepEqual(page.posts("command"), [{ type: "command", command: "ger.review", args: [{ chain: "theirs", number: 200 }] }]);
  assert.deepEqual(JSON.parse(page.row("Theirs").getAttribute("data-vscode-context") ?? "{}"), {
    webviewSection: "change",
    gerUrl: true,
    gerLocal: false,
    preventDefaultContextMenuItems: true,
    chain: "theirs",
    number: 200,
  });
  assert.deepEqual(JSON.parse(page.row("Outgoing").getAttribute("data-vscode-context") ?? "{}"), { preventDefaultContextMenuItems: true }, "a section has no menu");
});

test("the headline runs Open the Most Important Change on a click", () => {
  const headline = { section: "outgoing" as const, reason: "ci-failed", severity: "error" as const, chain: "mine", number: 101, subject: "Top", url: null, text: "CI failed on 101: Top" };
  const mine = reviewChain("mine", [member(101, "Top")]);
  const page = chainsPage({ rows: chainRows(overview([section("outgoing", [mine])], { headline }), { sort: "state", active: new Set(), expanded: {} }) });
  page.click("CI failed on 101: Top");
  assert.deepEqual(page.posts("command"), [{ type: "command", command: "ger.openHeadline" }]);
});

test("while ger is not running the page says why, as VS Code's welcome text does, and each button runs its command", () => {
  const page = chainsPage({ welcome: welcome("no-executable"), rows: [] });
  assert.equal(page.root.querySelector(".list"), null);
  const paragraphs = page.root.querySelectorAll("p").map((p) => p.textContent);
  assert.deepEqual(paragraphs, [
    "The program that runs ger was not found. Install it (in a terminal, with uv or pipx), then press Retry.",
    "Already installed? Set ger.executable to how to run it (for example uv run ger, or the full path of the program).",
  ]);
  assert.deepEqual(page.root.querySelectorAll("b").map((b) => b.textContent), ["ger.executable"]);
  assert.deepEqual(page.root.querySelectorAll("code").map((code) => code.textContent), ["uv run ger"]);
  const buttons = page.root.querySelectorAll("button");
  assert.deepEqual(buttons.map((b) => b.textContent), ["Install ger", "Retry", "Open Settings"]);
  buttons[2].click();
  assert.deepEqual(page.posts("command"), [{ type: "command", command: "workbench.action.openSettings", args: ["ger.executable"] }]);
});
