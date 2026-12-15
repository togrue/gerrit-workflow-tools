// Scratch suite (not for commit): reviewing a chain in a real VS Code, real ger, real Gerrit.
import { execFileSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import * as vscode from "vscode";

import type { ExtensionApi } from "../../src/extension";
import type { Level, MessageOptions, TerminalOptions, Ui } from "../../src/ui";
import { vscodeUi } from "../../src/ui";
import { fileUri } from "../../src/diffTabs";
import { Cdp } from "./cdp";

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(condition: () => boolean | Promise<boolean>, ms = 30_000): Promise<boolean> {
  for (const deadline = Date.now() + ms; Date.now() < deadline; ) {
    if (await condition()) return true;
    await wait(250);
  }
  return Boolean(await condition());
}

const OUT = process.env.WALK_OUT!;
const RAW = path.join(OUT, "raw");
const LOG = path.join(OUT, "log.md");
const STOP_AFTER = Number(process.env.WALK_STOP_AFTER ?? 99);
const log = (...lines: string[]) => fs.appendFileSync(LOG, lines.join("\n") + "\n");
const plain = (text: string) =>
  text
    .replace(/\x1b\][^\x07]*\x07/g, "")
    .replace(/\x1b\[[0-9;?]*[A-Za-z]/g, "")
    .replace(/\r/g, "");

type Answer = { button: string } | { pick: string } | { type: string } | { dismiss: true };

/** The real VS Code UI where it can be seen, the script where VS Code under test would not answer. */
class WalkUi implements Ui {
  queue: Answer[] = [];
  prompt?: (what: string) => Promise<void>;
  constructor(private readonly say: (line: string) => void) {}

  async message(level: Level, text: string, options: MessageOptions, buttons: string[]): Promise<string | undefined> {
    this.say(`${options.modal ? "DIALOG" : "notification"} (${level}): ${text}${options.detail ? ` | detail: ${options.detail}` : ""} ${buttons.map((b) => `[${b}]`).join(" ")}`);
    const show = level === "error" ? vscode.window.showErrorMessage : level === "warning" ? vscode.window.showWarningMessage : vscode.window.showInformationMessage;
    if (options.modal) {
      // VS Code under test cancels modal dialogs: shown as a notification instead, for the picture.
      void show(`[modal dialog] ${text}${options.detail ? ` — ${options.detail}` : ""}`, ...buttons, "Cancel");
    } else {
      void show(text, ...buttons);
    }
    const answer = this.queue.shift();
    if (this.prompt && (buttons.length || options.modal)) await this.prompt(options.modal ? "dialog" : "notification");
    const pressed = answer && "button" in answer ? answer.button : undefined;
    this.say(`    -> ${pressed ?? "dismissed"}`);
    if (pressed) await vscode.commands.executeCommand("notifications.clearAll");
    return pressed;
  }
  async pick<T extends vscode.QuickPickItem>(items: T[], options: vscode.QuickPickOptions): Promise<T | undefined> {
    this.say(`picker: ${options.title ?? ""} ${options.placeHolder ?? ""}: ${items.map((i) => i.label).join(" | ")}`);
    void vscode.window.showQuickPick(items, options);
    const answer = this.queue.shift();
    if (this.prompt) await this.prompt("picker");
    await vscode.commands.executeCommand("workbench.action.closeQuickOpen");
    const wanted = answer && "pick" in answer ? answer.pick : undefined;
    const picked = items.find((i) => i.label === wanted);
    this.say(`    -> ${picked?.label ?? "escaped"}`);
    return picked;
  }
  async input(options: vscode.InputBoxOptions): Promise<string | undefined> {
    const answer = this.queue.shift();
    const typed = answer && "type" in answer ? answer.type : undefined;
    this.say(`input: ${options.title ?? ""} | ${options.prompt ?? ""} | placeholder ${options.placeHolder ?? ""} | value ${options.value ?? ""}`);
    void vscode.window.showInputBox({ ...options, value: typed ?? options.value });
    if (this.prompt) await this.prompt("input");
    await vscode.commands.executeCommand("workbench.action.closeQuickOpen");
    this.say(`    -> ${typed ?? "escaped"}`);
    return typed;
  }
  status(text: string, milliseconds: number): void {
    this.say(`status: ${text}`);
    vscodeUi.status(text, Math.max(milliseconds, 10000));
  }
  progress<R>(location: vscode.ProgressLocation | { viewId: string }, title: string | undefined, task: () => Thenable<R>): Thenable<R> {
    this.say(`progress: ${title ?? ""}`);
    return vscodeUi.progress(location, title, task);
  }
  terminal(options: TerminalOptions, text: string): void {
    this.say(`terminal "${options.name}": ${text}`);
    vscodeUi.terminal(options, text);
  }
  copy(text: string): Thenable<void> {
    this.say(`clipboard: ${text.split("\n")[0]}`);
    return vscodeUi.copy(text);
  }
  openExternal(uri: vscode.Uri): Thenable<boolean> {
    this.say(`browser: ${uri.toString(true)}`);
    return Promise.resolve(true);
  }
  openFolder(uri: vscode.Uri): Thenable<unknown> {
    this.say(`new window: ${uri.fsPath}`);
    return Promise.resolve();
  }
  document(content: string, language: string): Thenable<() => string | undefined> {
    this.say(`document (${language}): ${content.split("\n")[0]}`);
    return vscodeUi.document(content, language);
  }
  save(name: string): Thenable<string | undefined> {
    this.say(`save dialog: ${name}`);
    return Promise.resolve(undefined);
  }
}

interface Run {
  cmd: string;
  out: string;
  done: boolean;
  exit?: number;
  at: number;
}

type View = "chains" | "stack" | "change";

export async function run(): Promise<void> {
  fs.mkdirSync(RAW, { recursive: true });
  const repo = vscode.workspace.workspaceFolders?.[0].uri.fsPath ?? "";
  const said: string[] = [];
  const ui = new WalkUi((line) => said.push(line));
  const git = (...args: string[]) => execFileSync("git", args, { cwd: repo, encoding: "utf8" }).trim();
  let cdp: Cdp | undefined;
  const devtools = process.env.WALK_DEVTOOLS!;
  try {
    // Terminal output, through shell integration.
    const runs: Run[] = [];
    const byExecution = new Map<unknown, Run>();
    const win = vscode.window as any;
    win.onDidStartTerminalShellExecution?.(async (e: any) => {
      const r: Run = { cmd: e.execution.commandLine?.value ?? "?", out: "", done: false, at: Date.now() };
      runs.push(r);
      byExecution.set(e.execution, r);
      try {
        for await (const data of e.execution.read()) {
          r.out += data;
          r.at = Date.now();
        }
      } catch {
        /* ignore */
      }
    });
    win.onDidEndTerminalShellExecution?.((e: any) => {
      const r = byExecution.get(e.execution);
      if (r) {
        r.done = true;
        r.exit = e.exitCode;
      }
    });

    const extension = vscode.extensions.getExtension<ExtensionApi>("gerrit-workflow-tools.ger-vscode");
    const api = (await extension!.activate())!;
    api.useUi(ui);
    await until(() => api.model.state === "ready", 120_000);
    await api.model.refresh();
    log(`# walk ${new Date().toISOString()}`, `state ${api.model.state} ${api.model.failure ?? ""}`, "");

    cdp = await Cdp.workbench(devtools);
    const wb = cdp;
    await vscode.commands.executeCommand("workbench.view.extension.ger");
    await vscode.commands.executeCommand("workbench.action.closeAuxiliaryBar").then(undefined, () => undefined);
    await wait(1500);

    // ---- layout ---------------------------------------------------------------------
    const sideBar = await wb.rect(".part.sidebar");
    if (sideBar) await wb.drag(sideBar.right, sideBar.top + 300, sideBar.left + 600, sideBar.top + 300);
    const headers = async (): Promise<[string, number][]> =>
      JSON.parse(await wb.eval<string>(`JSON.stringify([...document.querySelectorAll('.part.sidebar .pane-header')].map(h => [h.textContent, h.getBoundingClientRect().top]))`));
    const moveHeader = async (name: string, to: number) => {
      const h = (await headers()).find(([text]) => text.startsWith(name));
      if (h) await wb.drag(300, h[1] - 1, 300, to);
    };
    await moveHeader("Change", 500);
    await moveHeader("Local stack", 410);
    log(`headers ${JSON.stringify(await headers())}`);
    const tallPanel = async () => {
      const panel = await wb.rect(".part.panel");
      if (panel && panel.height > 10 && panel.top > 600) await wb.drag(panel.left + panel.width / 2, panel.top - 3, panel.left + panel.width / 2, 560);
    };

    // ---- webviews ---------------------------------------------------------------------
    const frameCache = new Map<string, Cdp>();
    const frame = async (view: View): Promise<{ c: Cdp; id: string }> => {
      for (const t of await Cdp.targets(Cdp.port(devtools))) {
        if (t.type !== "iframe" || !t.url.includes("ger-vscode")) continue;
        const id = /[?&]id=([^&]+)/.exec(t.url)?.[1] ?? "";
        let c = frameCache.get(id);
        if (!c) {
          c = await Cdp.connect(t.webSocketDebuggerUrl);
          frameCache.set(id, c);
        }
        const is = await c.eval<boolean>(`Boolean(document.querySelector('iframe')?.contentDocument?.querySelector('script[src*="/${view}.js"]'))`).catch(() => false);
        if (is) return { c, id };
      }
      throw new Error(`no webview for ${view}`);
    };
    /** Where the element `finder` (an expression over the page's document `d`) is, in the window. */
    const locate = async (view: View, finder: string, scroll: "nearest" | "center" | "start" = "nearest") => {
      const { c, id } = await frame(view);
      const at = await c.eval<string | null>(`(() => {
        const inner = document.querySelector('iframe');
        const d = inner.contentDocument;
        const el = (${finder});
        if (!el) return null;
        el.scrollIntoView({ block: ${JSON.stringify(scroll)} });
        const r = el.getBoundingClientRect();
        const o = inner.getBoundingClientRect();
        return JSON.stringify({ x: o.left + r.left + Math.min(r.width / 2, 40), y: o.top + r.top + r.height / 2 });
      })()`);
      if (!at) return null;
      const outer = JSON.parse(
        await wb.eval<string>(`JSON.stringify([...document.querySelectorAll('iframe')].find(f => f.src.includes(${JSON.stringify(id)}))?.getBoundingClientRect() ?? null)`),
      );
      if (!outer) return null;
      const inner = JSON.parse(at);
      return { x: outer.left + inner.x, y: outer.top + inner.y };
    };
    const byText = (selector: string, text: string) =>
      `[...d.querySelectorAll(${JSON.stringify(selector)})].find(e => e.textContent.includes(${JSON.stringify(text)}))`;
    const gerritShown = async () => {
      const title = await wb.eval<string>("document.querySelector('.part.sidebar .composite.title')?.textContent ?? ''");
      if (!/Gerrit/i.test(title)) {
        await snap(`sidebar-shows-${title.trim().slice(0, 30) || "nothing"}`, 300);
        await vscode.commands.executeCommand("workbench.view.extension.ger");
        said.push(`(the side bar showed "${title.trim()}": clicked the Gerrit icon in the activity bar)`);
        await wait(1200);
      }
    };
    const clickIn = async (view: View, finder: string, what: string) => {
      await gerritShown();
      const at = await locate(view, finder);
      if (!at) throw new Error(`not found in ${view}: ${what}`);
      await wb.move(at.x, at.y);
      await wait(300);
      await wb.click(at.x, at.y);
      said.push(`(clicked ${what} in ${view})`);
    };
    const hoverIn = async (view: View, finder: string) => {
      const at = await locate(view, finder);
      if (at) await wb.move(at.x, at.y);
    };
    /** Click a button of the row whose label has `text`: hover the row first, so its buttons show. */
    const rowButton = async (view: View, rowSel: string, text: string, title: string) => {
      const row = byText(rowSel, text);
      await hoverIn(view, row);
      await wait(300);
      await clickIn(view, `(${row})?.querySelector('button[title=${JSON.stringify(title)}]')`, `"${title}" on "${text}"`);
    };
    const pageText = async (view: View) =>
      (await frame(view)).c.eval<string>("document.querySelector('iframe')?.contentDocument?.body?.innerText ?? ''");
    /** Click a view title action in the workbench (by aria-label prefix), under the pane header `pane`. */
    const titleAction = async (pane: string, label: string) => {
      const ok = await wb.eval<boolean>(`(() => {
        const pane = [...document.querySelectorAll('.part.sidebar .pane')].find(p => p.querySelector('.pane-header')?.textContent.startsWith(${JSON.stringify(pane)}));
        const a = pane && [...pane.querySelectorAll('.pane-header .action-label')].find(a => (a.getAttribute('aria-label') ?? '').startsWith(${JSON.stringify(label)}));
        if (!a) return false;
        a.click();
        return true;
      })()`);
      if (!ok) throw new Error(`no title action ${label} on ${pane}`);
      said.push(`(clicked view title action "${label}" on ${pane})`);
    };

    // ---- what is on screen, and pictures ---------------------------------------------------
    const screen = async (): Promise<string[]> => [
      `status bar | ${api.statusItem.text}`,
      `state  | ${api.model.state}${api.model.failure ? ` — ${api.model.failure}` : ""}`,
      ...api.overviewView
        .lines()
        .filter((l) => /stats|Outgoing|To review|^\S/.test(l))
        .map((l) => `chains | ${l}`),
      ...api.stackView.lines().map((l) => `stack  | ${l}`),
      `change | title: ${api.changeView.target ? (api.changeView.heading ?? "(not drawn)") : "(nothing shown)"}`,
      ...(await api.changeView.lines()).map((l) => `change | ${l}`),
      `editor | ${vscode.window.activeTextEditor?.document.uri.toString() ?? "(none)"}`,
      `git    | ${git("status", "-sb").split("\n").join(" ; ")}`,
    ];
    let shot = 0;
    let step = 0;
    const snap = async (label: string, delay = 800) => {
      await wait(delay);
      shot += 1;
      const name = `${String(shot).padStart(3, "0")}-s${step}-${label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 50)}.png`;
      await wb.take(path.join(RAW, name));
      log(`### ${name}`, "", "```", ...said.splice(0), "---", ...(await screen()), "```", "");
    };
    ui.prompt = async (what) => {
      await wait(700);
      await snap(`prompt-${what}`, 0);
    };
    const settle = async (ms = 1500) => {
      await wait(ms);
      await api.model.refresh().catch(() => undefined);
      await wait(800);
      await api.changeView.idle();
    };
    const clearToasts = () => vscode.commands.executeCommand("notifications.clearAll");
    const begin = (n: number, title: string) => {
      step = n;
      log(`## Step ${n}: ${title}`, "");
      if (n > STOP_AFTER) throw new Error(`stopped before step ${n}`);
    };

    // ---- terminal ---------------------------------------------------------------------
    /** Wait for the terminal command matching `match` that started after `since`; Enter at each prompt it stops at. */
    const terminalRun = async (match: RegExp, since: number, opts: { enters?: number; promptShots?: string[]; timeout?: number } = {}) => {
      const found = await until(() => runs.some((r, i) => i >= since && match.test(r.cmd)), 30_000);
      if (!found) {
        log(`!! no terminal command ${match} (runs: ${runs.map((r) => r.cmd).join(" | ")})`);
        return undefined;
      }
      const r = runs.find((x, i) => i >= since && match.test(x.cmd))!;
      let enters = opts.enters ?? 0;
      let n = 0;
      const deadline = Date.now() + (opts.timeout ?? 180_000);
      while (!r.done && Date.now() < deadline) {
        await wait(500);
        if (!r.done && enters > 0 && Date.now() - r.at > 3500) {
          await snap(opts.promptShots?.[n] ?? `terminal-prompt-${n + 1}`, 0);
          log("terminal so far:", "```", plain(r.out).slice(-3000), "```");
          n += 1;
          enters -= 1;
          vscode.window.activeTerminal?.sendText("", true);
          r.at = Date.now();
        }
      }
      log(`terminal: \`${r.cmd}\` exit ${r.exit} done ${r.done}`, "```", plain(r.out).slice(-4000), "```");
      return r;
    };
    /** Type a command into the ger terminal, as the user would. */
    const typeInTerminal = async (text: string) => {
      const term = vscode.window.terminals.find((t) => t.name === "ger") ?? vscode.window.createTerminal({ name: "ger", cwd: repo });
      term.show(true);
      const since = runs.length;
      term.sendText(text);
      said.push(`(typed in the terminal: ${text})`);
      return terminalRun(new RegExp(text.slice(0, 12).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")), since);
    };

    /** Type a command whose prompt the user answers with `answer`: a picture of the prompt, then the answer. */
    const typeAndAnswer = async (text: string, answer: string, shotName: string) => {
      const term = vscode.window.terminals.find((t) => t.name === "ger") ?? vscode.window.createTerminal({ name: "ger", cwd: repo });
      term.show(true);
      await wait(800);
      await tallPanel();
      const since = runs.length;
      term.sendText(text);
      said.push(`(typed in the terminal: ${text})`);
      const found = await until(() => runs.length > since, 20_000);
      if (!found) {
        log(`!! terminal command did not start: ${text}`);
        return;
      }
      const r = runs[runs.length - 1];
      await until(() => r.done || /\[y\/N\]/.test(plain(r.out)), 60_000);
      if (!r.done) {
        await snap(shotName, 1500);
        log("terminal so far:", "```", plain(r.out).slice(-3000), "```");
        term.sendText(answer, true);
        said.push(`(answered "${answer}" in the terminal)`);
        await until(() => r.done, 90_000);
        await wait(1200);
      }
      log(`terminal: \`${r.cmd}\` exit ${r.exit}`, "```", plain(r.out).slice(-4000), "```");
    };
    const chainRow = (text: string) => `(${byText(".row", text)})?.querySelector('.label')`;
    const fileRow = (name: string) => `(${byText(".file", name)})`;
    const threadRow = (text: string) => `(${byText(".thread", text)})?.querySelector('.label')`;
    const BOTTOM = "expr: tokenize arithmetic expressions";
    const PARSER = "expr: parse tokens to RPN";
    const EVAL = "expr: evaluate RPN using calc.ops";
    /** Put the cursor on `line` of the editor that has focus, open a comment box there, type `text`, save it as a draft. */
    const commentOnLine = async (line: number, text: string, name: string) => {
      const editor = vscode.window.activeTextEditor;
      if (!editor) throw new Error("no editor for a comment");
      editor.selection = new vscode.Selection(line - 1, 0, line - 1, 0);
      editor.revealRange(new vscode.Range(line - 1, 0, line - 1, 0), vscode.TextEditorRevealType.InCenter);
      said.push(`(cursor on line ${line} of ${path.basename(editor.document.uri.path)}, pressed Ctrl+Alt+C: Add Comment)`);
      await vscode.commands.executeCommand("ger.comment.add");
      await wait(800);
      const [box] = api.threads.openBoxes;
      if (!box) {
        log("!! no comment box opened");
        await snap(`${name}-no-box`);
        return;
      }
      await snap(`${name}-box-open`);
      const box2 = JSON.parse(await wb.eval<string>(`JSON.stringify((() => { const e = [...document.querySelectorAll('.review-widget .comment-form .monaco-editor, .review-widget .comment-form textarea')].filter(e => e.getBoundingClientRect().width > 0).pop(); if (!e) return null; const r = e.getBoundingClientRect(); return { x: r.left + 40, y: r.top + 12 }; })())`));
      if (box2) await wb.click(box2.x, box2.y);
      else log("!! comment box editor not found in the DOM");
      await wait(300);
      await wb.call("Input.insertText", { text });
      said.push(`(typed "${text}")`);
      await snap(`${name}-typed`, 400);
      const save = api.changeView.newComment === "local-draft" ? "ger.comment.saveLocalDraft" : "ger.comment.saveDraft";
      said.push(`(pressed ${save === "ger.comment.saveDraft" ? "Save Draft" : "Save Local Draft"})`);
      await vscode.commands.executeCommand(save, { thread: box, text });
      await settle();
      await snap(`${name}-saved`);
    };
    void fileUri;
    void typeInTerminal;
    void threadRow;

    // =========================================================================================
    begin(1, "first look");
    await snap("start");
    log("chains page:", "```", await pageText("chains"), "```");

    begin(2, "open alice's chain");
    const expanded = await (await frame("chains")).c.eval<string>(
      `(() => { const d = document.querySelector('iframe').contentDocument; return (${byText(".row", "tests: cover the expression evaluator")})?.getAttribute('aria-expanded') ?? 'none'; })()`,
    );
    log(`chain row aria-expanded: ${expanded}`);
    await clickIn("chains", chainRow("tests: cover the expression evaluator"), "Alice's chain row");
    await settle();
    await snap("chain-clicked");
    log("chains page:", "```", await pageText("chains"), "```");

    begin(3, "bottom change");
    await clickIn("chains", chainRow(BOTTOM), "the bottom change");
    await settle();
    await snap("bottom-change-view");
    log("change page:", "```", await pageText("change"), "```");

    begin(4, "a file");
    await clickIn("change", fileRow("tokens.py"), "calc/expr/tokens.py under Files");
    await settle(2000);
    await snap("tokens-diff");

    begin(5, "review change (default: review worktree)");
    await clearToasts();
    ui.queue = [{ dismiss: true }];
    await rowButton("chains", ".row", BOTTOM, "Review Change");
    await until(() => said.some((l) => /notification|DIALOG/.test(l)), 60_000);
    await settle();
    await snap("review-worktree-opened");

    begin(6, "leave it, reviews in place");
    await clearToasts();
    await vscode.commands.executeCommand("ger.reviewDone");
    said.push("(Change view › … › Leave Review Checkout)");
    await settle();
    await snap("left-worktree-review");
    git("config", "ger.reviewCheckout", "branch");
    said.push("(git config ger.reviewCheckout branch: reviews in this window from now on)");

    begin(7, "review in place");
    await clearToasts();
    ui.queue = [{ dismiss: true }];
    await rowButton("chains", ".row", BOTTOM, "Review Change");
    await until(() => said.some((l) => /notification|DIALOG/.test(l)), 60_000);
    await settle(2500);
    await snap("review-in-place");
    log("stack page:", "```", await pageText("stack"), "```", "change page:", "```", await pageText("change"), "```");

    begin(8, "comment on a line");
    await clickIn("change", fileRow("tokens.py"), "calc/expr/tokens.py under Files");
    await settle(2000);
    await snap("tokens-diff-in-review");
    await commentOnLine(12, "Should whitespace other than spaces (tabs) be accepted here?", "tokens-comment");

    begin(9, "vote +1");
    await clearToasts();
    await typeAndAnswer("ger review --vote +1", "y", "vote-prompt");
    await settle(2000);
    await snap("voted");

    begin(10, "next change: the parser");
    await clickIn("chains", chainRow(PARSER), "the parser change");
    await settle();
    await snap("parser-change-view");
    await clearToasts();
    ui.queue = [{ dismiss: true }];
    await rowButton("chains", ".row", PARSER, "Review Change");
    await until(() => said.filter((l) => /notification/.test(l)).length > 0, 60_000);
    await settle(2500);
    await snap("parser-in-review");
    log("change page:", "```", await pageText("change"), "```");

    begin(11, "bob's comment");
    await clearToasts();
    await vscode.commands.executeCommand("ger.nextComment");
    said.push("(pressed Alt+F9: Next Unresolved Comment)");
    await settle(2000);
    await snap("next-unresolved-comment");

    begin(12, "reply to bob");
    const bob = api.changeView.chains().find((c) => (c.comments[0]?.author ?? "").toString().includes("Bob") || !c.resolved);
    log(`bob's chain: ${bob ? JSON.stringify(bob.comments[0]?.message).slice(0, 120) : "none"}`);
    ui.queue = [{ type: "Agreed, and a test for unbalanced parentheses would show it." }];
    await clickIn("change", `(${byText(".thread", bob?.comments[0]?.message?.slice(0, 20) ?? "")})?.querySelector('.label')`, "Bob's comment row").catch((e: Error) => log(`!! ${e.message}`));
    await settle(1500);
    await rowButton("change", ".thread", bob?.comments[0]?.message?.slice(0, 20) ?? "", "Reply as Draft…");
    await settle();
    await snap("replied-as-draft");
    // In the file Alt+F9 opened: does Add Comment work there?
    await commentOnLine(20, "Nit: a docstring on precedence would help readers.", "parser-comment-in-alt-f9-file");
    await clearToasts();
    await clickIn("change", fileRow("parser.py"), "calc/expr/parser.py under Files");
    await settle(2000);
    await commentOnLine(20, "Nit: a docstring on precedence would help readers.", "parser-comment");

    begin(13, "vote +1 on the parser");
    await clearToasts();
    await typeAndAnswer("ger review --vote +1", "y", "parser-vote-prompt");
    await settle(2000);
    await snap("parser-voted");

    begin(14, "third change: needs work");
    await clickIn("chains", chainRow(EVAL), "the evaluate change");
    await settle();
    await clearToasts();
    ui.queue = [{ dismiss: true }];
    await rowButton("chains", ".row", EVAL, "Review Change");
    await until(() => said.filter((l) => /notification/.test(l)).length > 0, 60_000);
    await settle(2500);
    await clickIn("change", fileRow("evaluate.py"), "calc/expr/evaluate.py under Files");
    await settle(2000);
    await snap("evaluate-diff");
    ui.queue = [{ type: "Division by zero is not handled: 1/0 raises ZeroDivisionError from deep inside." }];
    await rowButton("change", ".file", "evaluate.py", "Comment on This File…");
    await settle();
    await snap("file-comment-saved");
    await typeAndAnswer("ger review --vote -1", "y", "evaluate-vote-prompt");
    await settle(2000);
    await snap("evaluate-voted");

    begin(15, "done reviewing");
    await clearToasts();
    await vscode.commands.executeCommand("ger.reviewDone");
    said.push("(Change view › … › Leave Review Checkout)");
    await settle(2000);
    await snap("left-review");
    await titleAction("Review chains", "Refresh");
    await settle(3000);
    await locate("chains", byText(".row", "tests: cover the expression evaluator"), "center");
    await vscode.commands.executeCommand("workbench.action.closeAllEditors");
    await snap("final-overview");
    log("chains page:", "```", await pageText("chains"), "```");
  } catch (error) {
    log("## FAILED", "```", error instanceof Error ? (error.stack ?? error.message) : String(error), "```");
    try {
      await cdp?.take(path.join(RAW, "999-failed.png"));
    } catch {
      /* ignore */
    }
  } finally {
    cdp?.close();
  }
}
