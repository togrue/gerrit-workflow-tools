// What the "Review chains" view shows, as plain data: the headline, then both inbox sections, a
// row per chain showing its top change, its changes under it, base last. The webview
// (media/chains.js) draws it as a tree, the end-to-end suite prints it. Pure: no `vscode`, no I/O.

import { Chain, Member, Overview, Section, Stack } from "./api";
import { ChainSort, age, plural, reasonWords, sortedChains } from "./format";
import { Badge, SYNC_ICONS, SYNC_WORDS, Sync, Tone, badges, sync } from "./stackRows";
import { WelcomeLine } from "./state";

/** The titles of the two sections, by the name the service gives them. */
export const SECTION_TITLES: Record<string, string> = { "to-review": "To review", outgoing: "Outgoing" };

/** What a row says when it stands for no change. */
export const TREE_WORDS = {
  nothingNeedsYou: "Nothing needs you right now",
  nothingToReview: "Nothing to review",
  noChanges: "No open changes",
};

/**
 * What a chain or change row hands VS Code's context menu (`webview/context` in package.json,
 * matched by `webviewId == ger.overview`). A chain of one change is a `change` row: it is the change.
 */
export interface ChainRowContext {
  webviewSection: "chain" | "change";
  /** Gerrit has a page for it. */
  gerUrl: boolean;
  /** It is a commit of your local stack. */
  gerLocal: boolean;
}

/** Every context a row can hand the menu: test/package.test.ts checks the menus against them. */
export function allRowContexts(): ChainRowContext[] {
  const all: ChainRowContext[] = [];
  for (const webviewSection of ["chain", "change"] as const) {
    for (const gerUrl of [false, true]) {
      for (const gerLocal of [false, true]) {
        all.push({ webviewSection, gerUrl, gerLocal });
      }
    }
  }
  return all;
}

/** What a command run on a row acts on: a change of a chain, by number (a chain row: its top change). */
export interface RowTarget {
  chain: string;
  number: number;
}

/** A button on a row, shown while the pointer is over it or it is selected. */
export interface RowAction {
  command: string;
  icon: string;
  title: string;
}

export interface ChainRow {
  /** Stays the same across refreshes: it keeps the selection, and whether the row is open. */
  key: string;
  kind: "headline" | "info" | "section" | "chain" | "change";
  label: string;
  /** Dimmer text after the label. */
  detail: string;
  /** The icon in front of a row that is no change: the headline, a line of ours. */
  icon: string | null;
  tone: Tone | null;
  /**
   * A change that is a commit of your local stack (a chain row: its top change): how that commit
   * relates to Gerrit, drawn as Local stack draws it. Null for anyone else's change: no icon.
   */
  sync: Sync | null;
  syncIcon: string | null;
  syncTitle: string | null;
  /** The hover text. */
  tooltip: string;
  /** Comments, review vote, CI vote (stackRows.ts, `badges`); none for a row that is no change. */
  badges: (Badge | null)[];
  /** Something happened on the chain since you last looked. */
  active: boolean;
  /** The rows under it; null for a row that does not open. */
  children: ChainRow[] | null;
  open: boolean;
  /** A chain or change row: what its commands act on. Clicking a row with no `children` shows it. */
  target: RowTarget | null;
  context: ChainRowContext | null;
  actions: RowAction[];
  /** A command a click runs, for a row that is no change (the headline). */
  command: string | null;
}

export interface ChainsVm {
  /** While ger is not running: why, and what to do. */
  welcome?: WelcomeLine[];
  rows: ChainRow[];
}

/** The buttons of a change row, as the tree had them inline: open it for review or to work on, or on Gerrit. */
function rowActions(context: ChainRowContext): RowAction[] {
  const actions: RowAction[] = [];
  if (context.webviewSection === "change") {
    if (context.gerLocal) {
      actions.push({ command: "ger.stack.edit", icon: "edit", title: "Edit Commit Here" });
    } else {
      actions.push({ command: "ger.review", icon: "eye", title: "Review Change" }, { command: "ger.checkout", icon: "cloud-download", title: "Check Out to Work On" });
    }
  }
  if (context.gerUrl) {
    actions.push({ command: "ger.openInGerrit", icon: "link-external", title: "Open in Gerrit" });
  }
  return actions;
}

function row(fields: Partial<ChainRow> & Pick<ChainRow, "key" | "kind" | "label">): ChainRow {
  return { detail: "", icon: null, tone: null, sync: null, syncIcon: null, syncTitle: null, tooltip: "", badges: [], active: false, children: null, open: false, target: null, context: null, actions: [], command: null, ...fields };
}

/** The change a chain row stands for: its top one. */
export function chainTop(chain: Chain): Member | undefined {
  return chain.members.find((m) => m.number === chain.top.number) ?? chain.members.at(-1);
}

/** A chain's detail: whose it is (to review), how many changes, how long it waits, when it last moved. */
export function chainDetail(chain: Chain, section: string): string {
  const parts = [plural(chain.depth, "change")];
  if (section === "to-review") {
    parts.unshift(chain.owner.name);
    parts.push(`waiting ${age(chain.unreviewed_age_seconds)}`);
  }
  parts.push(`active ${age(chain.wait_age_seconds)} ago`);
  return parts.join(" · ");
}

interface Options {
  sort: ChainSort;
  /** Chains with news since you last looked, by key. */
  active: ReadonlySet<string>;
  /** Rows opened or closed by hand, by key; the others are as they start: sections open, chains closed. */
  expanded: Readonly<Record<string, boolean>>;
  /** The local stack: the commits of the changes that are in it. */
  stack?: Stack;
}

/** The sync icon of `member` as Local stack shows its commit; nothing when it is not a commit of the stack. */
function localSync(member: Member | undefined, stack: Stack | undefined): Pick<ChainRow, "sync" | "syncIcon" | "syncTitle"> {
  const commit = member?.local_sha ? stack?.commits.find((c) => c.sha === member.local_sha) : undefined;
  if (!commit) {
    return { sync: null, syncIcon: null, syncTitle: null };
  }
  const state = sync(commit);
  return { sync: state, syncIcon: SYNC_ICONS[state], syncTitle: SYNC_WORDS[state] };
}

function memberRow(member: Member, chain: Chain, section: string, stack: Stack | undefined): ChainRow {
  const context: ChainRowContext = { webviewSection: "change", gerUrl: Boolean(member.url), gerLocal: member.local_sha !== null };
  return row({
    key: `change:${section}/${chain.key}/${member.number}`,
    kind: "change",
    label: member.subject,
    detail: [String(member.number), member.local_sha ? "in your stack" : ""].filter(Boolean).join(" · "),
    ...localSync(member, stack),
    tooltip: reasonWords(member.attention_reasons) || "no open issues",
    badges: badges(member),
    target: { chain: chain.key, number: member.number },
    context,
    actions: rowActions(context),
  });
}

function chainRow(chain: Chain, section: Section, options: Options): ChainRow {
  const key = `chain:${section.name}/${chain.key}`;
  const single = chain.members.length === 1;
  const top = chainTop(chain);
  const context: ChainRowContext = { webviewSection: single ? "change" : "chain", gerUrl: Boolean(chain.top.url), gerLocal: Boolean(top?.local_sha) };
  const active = options.active.has(chain.key);
  const tooltip = [
    chain.top.subject,
    `${chain.project} · ${chain.branch} · ${chain.owner.name}`,
    reasonWords(chain.attention_reasons) || "no open issues",
    active ? "New activity since you last looked." : "",
    chain.local ? "Commits of this chain are in your local stack." : "",
    chain.partial_chain ? "Part of this chain sits on an older patchset of its parent." : "",
  ];
  return row({
    key,
    kind: "chain",
    label: chain.top.subject,
    detail: chainDetail(chain, section.name),
    // The chain stands for its top change, as everywhere else.
    ...localSync(top, options.stack),
    tooltip: tooltip.filter(Boolean).join("\n"),
    badges: badges(chain),
    active,
    // Base first is push order; the list reads top-down like `git log`, newest first.
    children: single ? null : [...chain.members].reverse().map((member) => memberRow(member, chain, section.name, options.stack)),
    open: !single && (options.expanded[key] ?? false),
    target: top ? { chain: chain.key, number: top.number } : null,
    context,
    actions: rowActions(context),
  });
}

function sectionRow(section: Section, options: Options): ChainRow {
  const key = `section:${section.name}`;
  const { name, summary } = section;
  const chains = sortedChains(section.chains, options.sort);
  const notes = [plural(chains.length, "chain")];
  if (summary.ci_failures) {
    notes.push(`${summary.ci_failures} with failed CI`);
  }
  if (summary.comments) {
    notes.push(`${summary.comments} with comments`);
  }
  if (options.sort !== "state") {
    notes.push(options.sort === "newest" ? "newest first" : "oldest first");
  }
  const none = row({ key: `info:${name}`, kind: "info", label: name === "to-review" ? TREE_WORDS.nothingToReview : TREE_WORDS.noChanges });
  return row({
    key,
    kind: "section",
    label: SECTION_TITLES[name] ?? name,
    detail: notes.join(" · "),
    tooltip: section.query,
    children: chains.length ? chains.map((chain) => chainRow(chain, section, options)) : [none],
    open: options.expanded[key] ?? true,
  });
}

/** The rows for `overview`; with none (ger is not running), no rows: the welcome says why. */
export function chainRows(overview: Overview | undefined, options: Options): ChainRow[] {
  if (!overview) {
    return [];
  }
  const rows: ChainRow[] = [];
  const headline = overview.headline;
  if (headline) {
    // A rebase underway still leads when the inbox cannot be read.
    rows.push(
      row({
        key: "headline",
        kind: "headline",
        label: headline.text,
        icon: "target",
        tone: headline.severity === "error" ? "bad" : "warn",
        tooltip: "The most important thing right now. Click to open it.",
        command: "ger.openHeadline",
      }),
    );
  }
  if (overview.error) {
    return rows.concat(row({ key: "info:error", kind: "info", label: overview.error.message, icon: "error", tone: "bad" }));
  }
  if (!headline) {
    rows.push(row({ key: "info:nothing", kind: "info", label: TREE_WORDS.nothingNeedsYou, icon: "pass", tone: "good" }));
  }
  // Your own chains first: failed CI and comments there are yours to fix.
  const order = ["outgoing", "to-review"];
  const sections = [...(overview.sections ?? [])].sort((a, b) => order.indexOf(a.name) - order.indexOf(b.name));
  return rows.concat(sections.map((section) => sectionRow(section, options)));
}

/** Every row, depth first, with its depth; `all`: the rows of closed ones too. */
export function walkRows(rows: readonly ChainRow[], all: boolean, depth = 0): { row: ChainRow; depth: number }[] {
  return rows.flatMap((row) => [{ row, depth }, ...(row.children && (all || row.open) ? walkRows(row.children, all, depth + 1) : [])]);
}

/** The view as text, one line per row, closed ones too: what the end-to-end transcript shows of it. */
export function chainLines(vm: ChainsVm): string[] {
  if (vm.welcome) {
    return vm.welcome.map((line) => [line.text, ...line.links.map((link) => `[${link.label}]`)].join("  "));
  }
  const said = (badge: Badge | null) => (badge ? `${badge.kind}${badge.text ? ` ${badge.text}` : ` ${badge.tone}`}` : "");
  return walkRows(vm.rows, true).map(({ row, depth }) => {
    const right = row.badges.map(said).filter(Boolean).join(", ");
    const context = row.context ? `  {${[row.context.webviewSection, row.context.gerUrl ? "url" : "", row.context.gerLocal ? "local" : ""].filter(Boolean).join(" ")}}` : "";
    const detail = [row.active ? "● new activity" : "", row.detail, row.syncTitle ? row.syncTitle.split(":")[0] : ""].filter(Boolean).join(" · ");
    return `${"  ".repeat(depth)}${row.label}${detail ? ` — ${detail}` : ""}${right ? `  [${right}]` : ""}${context}`;
  });
}

/** The row in `rows` (closed ones too) labelled `label`, or matching it. */
export function findRow(rows: readonly ChainRow[], label: string | RegExp): ChainRow | undefined {
  return walkRows(rows, true).find(({ row }) => (typeof label === "string" ? row.label === label : label.test(row.label)))?.row;
}
