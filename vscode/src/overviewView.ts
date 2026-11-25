// "Review chains": the headline, then both inbox sections. A webview (media/chains.js) draws the
// rows of chainRows.ts as a tree; this is what its clicks and context menu do, and what is kept
// across sessions: the order of the chains, and which rows you opened or closed.

import * as vscode from "vscode";

import { Chain, Member, Overview } from "./api";
import { memberTarget } from "./changeLoad";
import { ChainRow, ChainsVm, RowTarget, chainLines, chainRows, findRow, walkRows } from "./chainRows";
import { CHAIN_SORTS, ChainSort, plural } from "./format";
import { ChangeTarget, Model } from "./model";
import { welcome } from "./state";
import { feedback, ui } from "./ui";
import { Message, WebView } from "./webview";

const SORT_KEY = "ger.chainSort";
const EXPANDED_KEY = "ger.chainsExpanded";

/** The change of `overview` that `target` names, and its chain. */
function found(overview: Overview | undefined, target: RowTarget): { member: Member; chain: Chain } | undefined {
  for (const section of overview?.sections ?? []) {
    const chain = section.chains.find((c) => c.key === target.chain);
    const member = chain?.members.find((m) => m.number === target.number);
    if (chain && member) {
      return { member, chain };
    }
  }
  return undefined;
}

/** The change a headline points at, found again in the overview it came from. */
export function headlineTarget(model: Model): ChangeTarget | undefined {
  const headline = model.overview?.headline;
  if (!headline || headline.section === "local") {
    return undefined;
  }
  const hit = found(model.overview, { chain: headline.chain, number: headline.number });
  return hit ? memberTarget(hit.member, hit.chain, model.stack) : undefined;
}

/** Whether `arg` is what a row of Review chains hands a command: its context object, or its target. */
function isRowTarget(arg: unknown): arg is RowTarget {
  return typeof arg === "object" && arg !== null && typeof (arg as RowTarget).chain === "string" && typeof (arg as RowTarget).number === "number";
}

export class OverviewView extends WebView<ChainsVm> {
  /** Runs when a change row is chosen: `preserveFocus` while you walk the rows with the arrow keys. */
  onOpen: (target: ChangeTarget, preserveFocus: boolean) => unknown = () => undefined;

  constructor(
    extensionUri: vscode.Uri,
    private readonly model: Model,
    private readonly memento: vscode.Memento,
  ) {
    super(extensionUri, "chains");
    model.onDidChange(() => this.render());
  }

  /** How the chains of each section are ordered; remembered per workspace. */
  get sort(): ChainSort {
    const stored = this.memento.get<string>(SORT_KEY, "state");
    return stored in CHAIN_SORTS ? (stored as ChainSort) : "state";
  }

  /** Ask how to order the chains: by state (what needs you first, as the service orders them) or by last activity. */
  async chooseSort(): Promise<void> {
    const current = this.sort;
    const items = (Object.keys(CHAIN_SORTS) as ChainSort[]).map((sort) => ({
      label: CHAIN_SORTS[sort],
      description: sort === current ? "current" : undefined,
      detail: sort === "state" ? "What needs you most comes first" : undefined,
      sort,
    }));
    const picked = await ui().pick(items, { title: "Sort review chains", placeHolder: "Applies to both sections" });
    if (picked && picked.sort !== current) {
      await this.memento.update(SORT_KEY, picked.sort);
      this.render();
      feedback(`Chains sorted ${picked.label.charAt(0).toLowerCase()}${picked.label.slice(1)}`);
    }
  }

  /** Rows opened or closed by hand, by key; remembered per workspace, as a tree view remembers them. */
  private get expanded(): Record<string, boolean> {
    return this.memento.get<Record<string, boolean>>(EXPANDED_KEY, {});
  }

  /** Remember that the row `key` is open or closed; rows no longer shown are forgotten. */
  private async remember(key: string, open: boolean): Promise<void> {
    const shown = new Set(walkRows(this.vm().rows, true).map(({ row }) => row.key));
    const kept = Object.entries(this.expanded).filter(([k]) => k !== key && shown.has(k));
    await this.memento.update(EXPANDED_KEY, Object.fromEntries([...kept, [key, open]]));
  }

  vm(): ChainsVm {
    const overview = this.model.overview;
    // No overview: what is missing and what to do. A failed refresh keeps the last overview, marked out of date.
    const why = overview ? undefined : welcome(this.model.state, { incompatible: this.model.incompatible });
    return why ? { welcome: why, rows: [] } : { rows: chainRows(overview, { sort: this.sort, active: this.model.active, expanded: this.expanded, stack: this.model.stack }) };
  }

  /** The view as text: for the end-to-end suite. */
  lines(): string[] {
    return chainLines(this.vm());
  }

  /** The row labelled `label`, closed ones too: for the end-to-end suite. */
  find(label: string | RegExp): ChainRow | undefined {
    return findRow(this.vm().rows, label);
  }

  protected decorate(view: vscode.WebviewView): void {
    // The badge is chainsBadge's: on this view it would show only once the view has been on screen.
    view.description = this.model.stale ? "out of date" : undefined;
  }

  /** What a command from a row acts on: the change it names (a chain row names its top change). */
  static target(arg: unknown, model: Model): ChangeTarget | undefined {
    if (!isRowTarget(arg)) {
      return undefined;
    }
    const hit = found(model.overview, arg);
    return hit ? memberTarget(hit.member, hit.chain, model.stack) : undefined;
  }

  protected receive(message: Message): unknown {
    switch (message.type) {
      case "open": {
        const target = OverviewView.target(message.target, this.model);
        return target ? this.onOpen(target, message.keepFocus === true) : undefined;
      }
      case "expand":
        return typeof message.key === "string" ? this.remember(message.key, message.open === true) : undefined;
      case "command":
        return vscode.commands.executeCommand(message.command as string, ...((message.args as unknown[] | undefined) ?? []));
      default:
        return undefined;
    }
  }
}

/** Review chains while no folder is in a git checkout: what to open. */
export class NoRepoView extends WebView<ChainsVm> {
  constructor(extensionUri: vscode.Uri) {
    super(extensionUri, "chains");
  }

  vm(): ChainsVm {
    return { welcome: welcome("no-repo", { emptyWorkspace: !vscode.workspace.workspaceFolders?.length }), rows: [] };
  }

  protected receive(message: Message): unknown {
    return message.type === "command" ? vscode.commands.executeCommand(message.command as string, ...((message.args as unknown[] | undefined) ?? [])) : undefined;
  }
}

/**
 * The number of chains to review, on the Gerrit icon of the activity bar from startup. A webview
 * view exists only once it has been on screen, so its badge would not show before you open the
 * side bar; a tree view's does, and VS Code shows it on the container even while the view is
 * hidden. So the badge sits on `ger.badge`, a tree view that is never shown (`when: false`).
 */
export function chainsBadge(model: Model): vscode.Disposable {
  const tree = vscode.window.createTreeView<never>("ger.badge", { treeDataProvider: { getChildren: () => [], getTreeItem: (item) => item } });
  const update = () => {
    const waiting = model.overview?.sections?.find((s) => s.name === "to-review")?.chains.length ?? 0;
    tree.badge = waiting ? { value: waiting, tooltip: `${plural(waiting, "chain")} to review` } : undefined;
  };
  model.onDidChange(update);
  update();
  return tree;
}
