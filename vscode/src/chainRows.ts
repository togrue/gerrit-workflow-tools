// What the "Review chains" view shows, as plain data: the headline, then both inbox sections, a
// row per chain, its changes under it, base last. A chain's row is its entry point and its
// progress, as `ger inbox` prints it: its top change's number, the chain progress bar, how many
// changes are submittable and the clock. Never a subject: the changes below name themselves. The webview
// (media/chains.js) draws it as a tree, the end-to-end suite prints it. Pure: no `vscode`, no I/O.

import { Chain, Member, Overview, Progress, Section, Stack } from "./api";
import { ChainSort, PROGRESS_ORDER, PROGRESS_WORDS, age, plural, progressWords, reasonWords, sortedChains, votes } from "./format";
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
 * matched by `webviewId == ger.overview`).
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
  /** Comments, review vote, CI vote (stackRows.ts, `badges`) of a change; none for a chain, whose bar says it. */
  badges: (Badge | null)[];
  /**
   * A chain's progress bar: how many of its changes stand where, best first, the states none is in
   * left out, and how many of the bar's `BAR_CELLS` cells each gets (`barCells`).
   */
  progress: { state: Progress; count: number; cells: number }[] | null;
  /** A change's mark: where it stands on its way in, in the bar's colour. */
  mark: Progress | null;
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
  return { detail: "", icon: null, tone: null, sync: null, syncIcon: null, syncTitle: null, tooltip: "", badges: [], progress: null, mark: null, active: false, children: null, open: false, target: null, context: null, actions: [], command: null, ...fields };
}

/** The change a chain row stands for: its top one. */
export function chainTop(chain: Chain): Member | undefined {
  return chain.members.find((m) => m.number === chain.top.number) ?? chain.members.at(-1);
}

/**
 * A chain's detail: how many of its changes Gerrit would submit now, of all; under To review the
 * owner and how long it has waited for you (`idle` once you reviewed it all), else how long it has
 * been idle; whether it is your local stack's.
 */
export function chainDetail(chain: Chain, section: string): string {
  const parts = [`${chain.progress.submittable}/${chain.depth} submittable`];
  if (section === "to-review") {
    parts.push(chain.owner.name);
    parts.push(chain.unreviewed_age_seconds ? `waiting ${age(chain.unreviewed_age_seconds)}` : `idle ${age(chain.wait_age_seconds)}`);
  } else {
    parts.push(`idle ${age(chain.wait_age_seconds)}`);
  }
  if (chain.local) {
    parts.push("in your stack");
  }
  return parts.join(" · ");
}

/** A change's detail: its number, what holds it up (`CI failed`, `2 unresolved comments`), whether it is in your stack. */
export function memberDetail(member: Member): string {
  const parts = [String(member.number)];
  if (member.progress === "comments") {
    parts.push(plural(member.comments_unresolved, "unresolved comment"));
  } else if (member.progress === "blocked") {
    parts.push(reasonWords(member.attention_reasons.filter((reason) => reason === "ci-failed" || reason === "review-issues")));
  }
  if (member.local_sha) {
    parts.push("in your stack");
  }
  return parts.join(" · ");
}

/** How many cells a chain's bar has, as `ger inbox` draws it. */
export const BAR_CELLS = 10;

/**
 * `width` cells shared out over `counts` by size, best first, as `ger inbox` shares them
 * (cli/commands/inbox.py, `_bar_cells`): every state a change is in keeps a cell, so one failing change of
 * twenty still shows. Cells, not widths: the page draws them with classes alone, as its content
 * policy allows no inline style.
 */
export function barCells(counts: Readonly<Record<Progress, number>>, width = BAR_CELLS): { state: Progress; count: number; cells: number }[] {
  const present = PROGRESS_ORDER.filter((state) => counts[state] > 0);
  const total = present.reduce((sum, state) => sum + counts[state], 0);
  const cells = new Map(present.map((state) => [state, Math.max(1, Math.floor((counts[state] * width) / total))]));
  const used = () => [...cells.values()].reduce((sum, n) => sum + n, 0);
  while (used() > width) {
    const widest = present.reduce((a, b) => ((cells.get(b) ?? 0) > (cells.get(a) ?? 0) ? b : a));
    cells.set(widest, (cells.get(widest) ?? 0) - 1);
  }
  const byRemainder = [...present].sort((a, b) => ((counts[b] * width) % total) - ((counts[a] * width) % total));
  for (let i = 0, left = width - used(); i < left; i++) {
    const state = byRemainder[i % byRemainder.length];
    cells.set(state, (cells.get(state) ?? 0) + 1);
  }
  return present.map((state) => ({ state, count: counts[state], cells: cells.get(state) ?? 0 }));
}

/** The no-colour marks of `ger inbox`, by `Progress`: what the transcript prints for the bar and each change. */
export const PROGRESS_MARKS: Record<Progress, string> = { submittable: "=", approved: "+", comments: "~", blocked: "!", unreviewed: "." };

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
    detail: memberDetail(member),
    ...localSync(member, stack),
    tooltip: [PROGRESS_WORDS[member.progress], votes(member), reasonWords(member.attention_reasons)].filter(Boolean).join(" · "),
    badges: badges(member),
    mark: member.progress,
    target: { chain: chain.key, number: member.number },
    context,
    actions: rowActions(context),
  });
}

function chainRow(chain: Chain, section: Section, options: Options): ChainRow {
  const key = `chain:${section.name}/${chain.key}`;
  const top = chainTop(chain);
  const context: ChainRowContext = { webviewSection: "chain", gerUrl: Boolean(chain.top.url), gerLocal: Boolean(top?.local_sha) };
  const active = options.active.has(chain.key);
  const tooltip = [
    `${chain.top.number}: ${chain.top.subject}`,
    `${chain.project} · ${chain.branch} · ${chain.owner.name}`,
    progressWords(chain.progress),
    reasonWords(chain.attention_reasons) || "no open issues",
    active ? "New activity since you last looked." : "",
    chain.local ? "Commits of this chain are in your local stack." : "",
    chain.partial_chain ? "Part of this chain sits on an older patchset of its parent." : "",
  ];
  return row({
    key,
    kind: "chain",
    // The entry point: a click opens the top change.
    label: String(chain.top.number),
    detail: chainDetail(chain, section.name),
    // The chain stands for its top change, as everywhere else.
    ...localSync(top, options.stack),
    tooltip: tooltip.filter(Boolean).join("\n"),
    progress: barCells(chain.progress),
    active,
    // Base first is push order; the list reads top-down like `git log`, newest first. Open at
    // first: the changes are what name the chain.
    children: [...chain.members].reverse().map((member) => memberRow(member, chain, section.name, options.stack)),
    open: options.expanded[key] ?? true,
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
  if (name === "outgoing" && chains.length) {
    // Failed CI, unresolved comments or a negative vote: the author's turn.
    const needing = summary.needs_author ?? 0;
    notes.push(`${needing} need${needing === 1 ? "s" : ""} you`);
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
    const bar = row.progress ? row.progress.map(({ state, count }) => PROGRESS_MARKS[state].repeat(count)).join("") : "";
    const right = [bar, ...row.badges.map(said)].filter(Boolean).join(", ");
    const mark = row.mark ? `${PROGRESS_MARKS[row.mark]} ` : "";
    const context = row.context ? `  {${[row.context.webviewSection, row.context.gerUrl ? "url" : "", row.context.gerLocal ? "local" : ""].filter(Boolean).join(" ")}}` : "";
    const detail = [row.active ? "● new activity" : "", row.detail, row.syncTitle ? row.syncTitle.split(":")[0] : ""].filter(Boolean).join(" · ");
    return `${"  ".repeat(depth)}${mark}${row.label}${detail ? ` — ${detail}` : ""}${right ? `  [${right}]` : ""}${context}`;
  });
}

/** The row in `rows` (closed ones too) labelled `label`, or matching it. */
export function findRow(rows: readonly ChainRow[], label: string | RegExp): ChainRow | undefined {
  return walkRows(rows, true).find(({ row }) => (typeof label === "string" ? row.label === label : label.test(row.label)))?.row;
}
