// What the "Change" view shows, as plain data: what the change needs, its commit message, which
// version is compared with what, the files with their line counts, the comment chains and the
// CI findings. The webview draws it, the end-to-end suite prints it. Pure: no `vscode`, no I/O.

import * as path from "node:path";

import { Attended, CiContent, CiFinding, Comment, CommentChain, Diff, Patchsets, RebaseAction, Severity, ShownCommit } from "./api";
import { attentionIcon, commitVotes, fileState, plural, reasonWords, sentence } from "./format";
import { Badge, SYNC_WORDS, StackAction, StackInfo, Tone, actionsText, badges, sync, conflictRow, rebaseButtons } from "./stackRows";
import { Waiting } from "./state";

/** The newer side, the version looked at ("To"): your commit, Gerrit's current patchset, or patchset `n`. */
export type Version = "local" | "current" | number;
/** The older side, what it is compared with ("From"): its base commit, the patchset you last reviewed, Gerrit's current one, or patchset `n`. */
export type From = "base" | "reviewed" | "current" | number;
/** The default comparison, remembered across changes: what a change opened next starts on. */
export type Mode = "base" | "reviewed" | "gerrit";

export const MODES: Record<Mode, string> = {
  base: "Against its base commit",
  reviewed: "Since my last review",
  gerrit: "Gerrit vs. local",
};

/** The codicon the default-mode toggle wears for each mode. */
export const MODE_ICONS: Record<Mode, string> = { base: "git-commit", reviewed: "eye", gerrit: "cloud-upload" };

/** What a change allows: patchsets to compare once it is on Gerrit, your commit when it is in your stack. */
export interface Sides {
  pushed: boolean;
  local: boolean;
}

/** The default modes `sides` allows, in the toggle's order: Gerrit vs. local needs your commit and a patchset, Since my last review a patchset. */
export function modesFor(sides: Sides): Mode[] {
  return (["base", "reviewed", "gerrit"] as Mode[]).filter((mode) => mode === "base" || (sides.pushed && (mode === "reviewed" || sides.local)));
}

/**
 * From and To of `mode` for a change: base → your commit (else Gerrit's current patchset); your
 * last review → Gerrit's current patchset; Gerrit's current patchset → your commit. A mode the
 * change does not allow is its base comparison.
 */
export function modeSides(mode: Mode, sides: Sides): { from: From; to: Version } {
  const allowed = modesFor(sides).includes(mode) ? mode : "base";
  if (allowed === "reviewed") {
    return { from: "reviewed", to: "current" };
  }
  if (allowed === "gerrit") {
    return { from: "current", to: "local" };
  }
  return { from: "base", to: sides.local ? "local" : "current" };
}

/** A patchset number for `side`, once the patchsets are known: "current" and "reviewed" resolved. Else the side itself. */
export function resolveSide<T extends From | Version>(side: T, patchsets: Patchsets | undefined): T | number {
  if (side === "current" && patchsets?.current) {
    return patchsets.current;
  }
  if (side === "reviewed" && patchsets?.reviewed) {
    return patchsets.reviewed;
  }
  return side;
}

/**
 * A comparison as asked for, made one core can answer: From older than To. Picking To at or
 * below the patchset From names sets From back to the base commit; once the patchsets are
 * known, a From that names one at or above To does the same. Before they are known, From and
 * To naming the same patchset ("current" both) does too: nothing refits the pick later.
 */
export function fitSides(from: From, to: Version, patchsets: Patchsets | undefined): { from: From; to: Version } {
  const [older, newer] = [resolveSide(from, patchsets), resolveSide(to, patchsets)];
  const notOlder = older === newer || (typeof older === "number" && typeof newer === "number" && older >= newer);
  return notOlder ? { from: "base", to } : { from, to };
}

/** Gerrit's name for the commit message as a file: comments on it carry it, `/file` serves its text. */
export const COMMIT_MSG = "/COMMIT_MSG";

export const NOT_FILES = [COMMIT_MSG, "/PATCHSET_LEVEL", "/MERGE_LIST"];

/** What the commit message's row under Files says: its name, and its tooltip against the base or between versions. */
export const MESSAGE_ROW = {
  name: "Commit message",
  modified: "How the commit message changed from From to To.",
};

export type CiView =
  | { state: "closed" | "loading" }
  | { state: "error"; error: string }
  | { state: "loaded"; contents: CiContent[]; introduced: Set<string> | null };

/** What the view still waits for; until each comes, it is drawn as loading. */
export interface Loading {
  /** `/show`: the comment chains, and whatever the clicked row could not say. */
  commit: boolean;
  /** The version against its parent: the commit message and the files. */
  base: boolean;
  /** The review delta. */
  delta: boolean;
  /** Whether it is known if the change is ready to submit: a Review chains row does not say. */
  ready: boolean;
}

/** A rebase stopped at the commit shown, before applying it (`stoppedAt`). */
export interface Stopped {
  stop: "conflict" | "resolved";
  unmerged: string[];
  /** The ways on core allows from there (`rebase.actions`), as on Local stack's banner. */
  actions: RebaseAction[];
}

/** Everything the view is built from. */
export interface ChangeState {
  /** A commit of your local stack. */
  local: boolean;
  /** As `/show` answered, or (while `loading.commit`) as the clicked row said. */
  shown: ShownCommit;
  /** Comment chains, in the order shown. */
  chains: CommentChain[];
  /** The version looked at against its parent; it carries the commit message. */
  base: Diff | undefined;
  /** The review delta: From against To, or (someone's change, From its base) since your review. */
  delta: Diff | undefined;
  patchsets: Patchsets | undefined;
  /** The newer side ("To"). */
  version: Version;
  /** The older side ("From"). */
  from: From;
  /** The default mode, remembered; From and To are its sides unless picked by hand. */
  mode: Mode;
  /** Why the commit message cannot be edited; empty when it can. */
  readOnly: string;
  ci: CiView;
  /**
   * The rebase underway stopped at this commit and has not applied it: on a conflict (`unmerged`,
   * the files still conflicted), or with the conflicts resolved. Core's verdict, from the stack.
   */
  stopped?: Stopped;
  /** What has not come yet; absent once everything has. */
  loading?: Loading;
}

export interface Icon {
  icon: string;
  tone?: Tone | "dim";
}

export interface FileRow {
  path: string;
  name: string;
  dir: string;
  state: string;
  /** Null for a binary file. */
  added: number | null;
  deleted: number | null;
  tooltip: string;
}

export interface ReplyRow {
  author: string;
  /** `draft`, `local-draft`, `note`; empty for a published comment. */
  state: string;
  text: string;
}

export interface ThreadRow extends Icon {
  id: string;
  /** The first line of the first comment; `body` is all of it, by `author`. Expanding the row shows each comment in full. */
  text: string;
  body: string;
  author: string;
  /** It sits on a line of a file: a click opens it there, in its editor thread. Else (the whole change, the commit message) a click expands it here. */
  file: boolean;
  notes: string[];
  tooltip: string;
  /** Somebody's chain on Gerrit: it can be answered. */
  reply: boolean;
  /** It is still open: "Done" resolves it, and it can be kept from the agent. */
  open: boolean;
  held: boolean;
  resolved: boolean;
  /** Where it stands once your drafts are published: Gerrit's Resolved checkbox starts there. */
  resolving: boolean;
  /** Your draft reply is there: Save with no text still sets whether it resolves the chain. */
  draft: boolean;
  /** A chain you started and have not published: its text can be edited. */
  edit: boolean;
  /** What deleting your unpublished comment in it is called; empty when you have none there. */
  discard: string;
  replies: ReplyRow[];
}

export interface FindingRow extends Icon {
  text: string;
  notes: string[];
  tooltip: string;
  path: string | null;
  line: number | null;
}

export interface CiLinkRow extends Icon {
  text: string;
  detail: string;
  url: string;
  tooltip: string;
  /** The findings to read first: errors, and warnings when nothing else explains the failure. */
  findings: FindingRow[];
  /** Warnings below the errors, collapsed by default. */
  warnings: FindingRow[];
}

export interface Option {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface ChangeVm {
  waiting?: Waiting;
  /** Nothing is shown: what to do to see a change. */
  empty?: string;
  problem?: string;
  /** Which change is drawn (its Change-Id, else its commit): the page keeps what you opened and typed per change. */
  key?: string;
  /** What is on its way: the page holds the commit message's place, its read-only note and plainness (as `message` will say) included. */
  loading?: { message: boolean; readOnly: string; plain: boolean };
  /**
   * `badges` as the Local stack draws them; `detail` says them in words (or that the change is not on
   * Gerrit, where `text` does not say so already). `why`: how the commit stands against Gerrit's
   * patchset, for the tooltip only: the head and the dimmed votes already show it. `actions`: the way
   * on from a rebase stopped here, as Local stack's banner offers it.
   */
  head?: Icon & { text: string; detail: string; why?: string; badges: Badge[]; actions?: StackAction[] };
  /**
   * `text` without the Change-Id footer, which `changeId` names (empty when there is none): the page
   * shows it read-only under the message, and core puts it back on Apply (`keep_change_id`). `plain`: a message
   * that cannot be reworded here at all (someone's change, a patchset on Gerrit), drawn as text, not a box.
   */
  /** `author` is the name the head shows; `authorEmail` only its tooltip. */
  message?: { key: string; text: string; changeId: string; author: string; authorEmail: string; readOnly: string; plain: boolean };
  /**
   * The From and To pickers, and the toggle of the default mode: `mode` is the default, `next` the
   * one a click makes it, `active` whether From and To are the default's (else picked by hand).
   */
  compare?: {
    from: { options: Option[]; selected: string };
    to: { options: Option[]; selected: string };
    mode: { mode: Mode; icon: string; next: Mode; active: boolean; title: string };
  };
  /** Someone's change you reviewed before: what is new, one click away. */
  hint?: { text: string; show: boolean };
  /** A rebase stopped here on a conflict: the files still conflicted, as Local stack lists them under its banner. */
  conflicts?: { summary: string; rows: StackInfo[] };
  /** `message`: the commit message as a row above the files, when it differs; not counted with them. */
  files?: { title: string; summary: string; added: number; deleted: number; note: string; tooltip: string; rows: FileRow[]; message?: FileRow };
  /** The comment chains; absent once loaded with none. */
  comments?: { summary: string; open: boolean; threads: ThreadRow[] };
  /** `noLinks`: what to say when no build log was found; empty when that is not to be said. */
  ci?: { summary: string; state: CiView["state"]; error: string; noLinks: string; links: CiLinkRow[] };
}

/** How a commit of your stack stands against Gerrit's patchset, in the head's tooltip. */
export const AHEAD_WORDS = "This commit is ahead of Gerrit";
export const OUTDATED_WORDS = "Gerrit has a newer patchset than this commit: comments and CI are about Gerrit's version.";

/** A failed CI vote without a log to read. */
export const NO_CI_LINK = "No CI link was found for the failed build";

/** What the view says while no change is chosen. */
export const NOTHING_SHOWN = "Select a change in Review chains or a commit in Local stack to see its commit message, files, comments and CI findings.";

/** Why a commit message cannot be edited: someone's change, a patchset on Gerrit, a rebase underway. */
export const READ_ONLY = {
  remote: "Only a commit of your local stack can be reworded here.",
  patchset: "This is a patchset on Gerrit: choose the local commit to edit its message.",
  rebase: "A rebase is in progress: finish or abort it first.",
};

export const LOADING = "loading…";

/** Never reworded here: a box would only say so. A rebase underway passes; the message stays a box. */
function isPlain(readOnly: string): boolean {
  return readOnly === READ_ONLY.remote || readOnly === READ_ONLY.patchset;
}

/** The Change view of the commit a rebase stopped at before applying it. */
export const STOPPED_WORDS = {
  conflict: (file: string) => `Conflict in ${file} — resolve it, then Continue`,
  conflicts: (count: number) => `Conflicts in ${count} files — resolve them, then Continue`,
  resolved: "Conflicts resolved — Continue",
  files: "Files, as before the rebase",
  filesTooltip: "The rebase has not applied this commit yet: these are its files as they were before the rebase, against its old parent. What is left to resolve is under Conflicts.",
};

/** The head of a commit a rebase stopped at before applying it: what is left to do, and the buttons to go on. */
function stoppedHead(stopped: Stopped): Icon & { text: string; actions: StackAction[] } {
  const [one, ...more] = stopped.unmerged;
  const text =
    stopped.stop === "resolved" || one === undefined ? STOPPED_WORDS.resolved : more.length ? STOPPED_WORDS.conflicts(stopped.unmerged.length) : STOPPED_WORDS.conflict(one);
  const icon: Icon = stopped.stop === "resolved" ? { icon: "debug-continue", tone: "warn" } : { icon: "warning", tone: "bad" };
  return { ...icon, text, actions: rebaseButtons(stopped) };
}

const SEVERITY_TONE: Record<Severity, Tone | undefined> = { error: "bad", warning: "warn", pending: undefined, ok: "good" };

/** The head's icon: the one the change wears in Review chains (`attentionIcon`). */
function headIcon(commit: Readonly<Attended>): Icon {
  const { icon, severity } = attentionIcon(commit);
  const tone = SEVERITY_TONE[severity];
  return tone ? { icon, tone } : { icon };
}

export const YOURS: Record<string, string> = { note: "your private note", "local-draft": "your local draft", draft: "your draft" };

/** A chain you started and have not published: a draft, a local draft or a private note. */
export function isYours(chain: CommentChain): boolean {
  return (chain.comments[0]?.state ?? "published") !== "published";
}

/** Your unpublished reply in `chain`: a chain holds at most one. */
export function yourDraft(chain: CommentChain): Comment | undefined {
  return chain.comments.slice(1).find((comment) => comment.state === "draft");
}

/** Your unpublished comment in `chain` that can be edited or deleted: the chain itself when you started it, else your draft reply. */
export function ownComment(chain: CommentChain): Comment | undefined {
  const own = isYours(chain) ? chain.comments[0] : yourDraft(chain);
  return own?.comment_id ? own : undefined;
}

export const DISCARD: Record<string, string> = { note: "Delete Your Private Note…", "local-draft": "Delete Your Local Draft…", draft: "Delete Your Draft…" };

/** `PS 3 · current, you reviewed`: a patchset as both pickers list it, short enough for From and To to share a row. */
function patchsetLabel(number: number, patchsets: Patchsets): string {
  const marks = [number === patchsets.current ? "current" : "", number === patchsets.reviewed ? "you reviewed" : ""].filter(Boolean);
  return `PS ${number}${marks.length ? ` · ${marks.join(", ")}` : ""}`;
}

/** What each picker says while the patchsets are not known yet, for the sides that name one. */
export const SIDE_WORDS = {
  base: "Base",
  current: "Current PS",
  /** Gerrit's current patchset by its number, as the commit's status names it: the list need not have come. */
  currentNumbered: (number: number) => `PS ${number} · current`,
  reviewed: "PS you reviewed last",
  notReviewed: "PS you reviewed last (none)",
};

/** Gerrit's current patchset before the list has come: by its number when the commit's status says it. */
function currentLabel(shown: ShownCommit): string {
  return shown.current_patch_set ? SIDE_WORDS.currentNumbered(shown.current_patch_set) : SIDE_WORDS.current;
}

/** The patchsets newest first: both pickers list the versions as a timeline, the newest on top. */
function newestFirst(patchsets: Patchsets): number[] {
  return patchsets.patchsets.map((patchset) => patchset.number).reverse();
}

/** The To picker: your commit (in your stack), then every patchset on Gerrit. */
function toPicker(state: ChangeState): { options: Option[]; selected: string } {
  const { shown, patchsets } = state;
  const options: Option[] = [];
  if (state.local) {
    options.push({ value: "local", label: `Local ${shown.short_sha}` });
  }
  if (shown.pushed && patchsets) {
    options.push(...newestFirst(patchsets).map((number) => ({ value: String(number), label: patchsetLabel(number, patchsets) })));
  } else if (shown.pushed) {
    options.push({ value: "current", label: currentLabel(shown) });
  }
  const wanted = String(resolveSide(state.version, patchsets));
  return { options, selected: options.some((option) => option.value === wanted) ? wanted : (options[0]?.value ?? "") };
}

/** The From picker: every patchset on Gerrit older than To, then the base commit. */
function fromPicker(state: ChangeState): { options: Option[]; selected: string } {
  const { shown, patchsets } = state;
  const to = resolveSide(state.version, patchsets);
  const options: Option[] = [];
  if (shown.pushed && patchsets) {
    options.push(...newestFirst(patchsets).map((number) => ({ value: String(number), label: patchsetLabel(number, patchsets), disabled: typeof to === "number" && number >= to })));
    if (state.from === "reviewed" && patchsets.reviewed === null) {
      options.push({ value: "reviewed", label: SIDE_WORDS.notReviewed, disabled: true });
    }
  } else if (shown.pushed) {
    options.push({ value: "current", label: currentLabel(shown), disabled: to === "current" }, { value: "reviewed", label: SIDE_WORDS.reviewed });
  }
  options.push({ value: "base", label: SIDE_WORDS.base });
  const wanted = String(resolveSide(state.from, patchsets));
  return { options, selected: options.some((option) => option.value === wanted) ? wanted : "base" };
}

/** The toggle of the default mode: which it is, the next a click makes it, whether From and To are its sides. */
function modeToggle(state: ChangeState): NonNullable<ChangeVm["compare"]>["mode"] {
  const sides = { pushed: state.shown.pushed, local: state.local };
  const allowed = modesFor(sides);
  const next = allowed[(allowed.indexOf(state.mode) + 1) % allowed.length] ?? "base";
  const own = modeSides(state.mode, sides);
  const same = (a: From | Version, b: From | Version) => resolveSide(a, state.patchsets) === resolveSide(b, state.patchsets);
  const active = same(own.from, state.from) && same(own.to, state.version);
  const here = !allowed.includes(state.mode) ? " — not possible for this change" : active ? "" : " — From and To picked by hand for this change";
  return { mode: state.mode, icon: MODE_ICONS[state.mode], next, active, title: `Default comparison: ${MODES[state.mode]}${here}. Click for ${MODES[next]}.` };
}

/** What the files compared are called: by what From and To are, whether picked by hand or by the default mode. */
function deltaTitle(state: ChangeState): "Gerrit vs. local" | "Since your review" | "Compared" {
  const from = resolveSide(state.from, state.patchsets);
  if (state.version === "local" && (state.from === "current" || from === state.patchsets?.current)) {
    return "Gerrit vs. local";
  }
  return state.from === "reviewed" || from === state.patchsets?.reviewed ? "Since your review" : "Compared";
}

function files(state: ChangeState): NonNullable<ChangeVm["files"]> {
  const compared = state.from !== "base";
  const diff = compared ? state.delta : state.base;
  const since = diff?.since;
  const to = since?.to_patch_set ? `patchset ${since.to_patch_set}` : "local";
  let [title, note, tooltip] = ["Files", "", "What the change does: its files against the parent commit."];
  if (compared) {
    const kind = deltaTitle(state);
    title = kind;
    tooltip = since?.rebased
      ? "The two versions sit on different parents. Only files the change touches are listed; inside them, edits that came in from underneath show too."
      : kind === "Gerrit vs. local"
        ? "What your commit changes compared with the patchset Gerrit has: what a push would upload on top."
        : kind === "Since your review"
          ? "What changed after the patchset you last voted or commented on."
          : "What changed from the version under From to the one under To.";
    if (!diff) {
      note = state.loading?.delta ? LOADING : "could not be compared";
    } else if (since?.patch_set === null || since?.patch_set === undefined) {
      note = "you have not reviewed this change yet";
    } else if (since.identical && kind === "Gerrit vs. local") {
      note = `identical to patchset ${since.patch_set} — nothing to push`;
    } else if (since.identical && kind !== "Since your review") {
      note = `identical to patchset ${since.patch_set}`;
    } else if (since.up_to_date || since.identical) {
      note = `nothing new: you reviewed patchset ${since.patch_set}`;
    } else {
      title = `${title}: patchset ${since.patch_set} → ${to}${since.rebased ? " (rebased)" : ""}`;
    }
  } else if (!diff) {
    note = state.loading?.base ? LOADING : "the commit is not available here";
  }
  if (state.stopped && !compared && state.version === "local") {
    [title, tooltip] = [STOPPED_WORDS.files, STOPPED_WORDS.filesTooltip];
  }
  const rows = (diff?.files ?? []).map((file): FileRow => {
    const dir = path.posix.dirname(file.path);
    return {
      path: file.path,
      name: path.posix.basename(file.path),
      dir: dir === "." ? "" : dir,
      state: fileState(file.status),
      added: file.insertions,
      deleted: file.deletions,
      tooltip: file.old_path ? `${file.old_path} → ${file.path}` : file.path,
    };
  });
  const sum = (pick: (row: FileRow) => number | null) => rows.reduce((total, row) => total + (pick(row) ?? 0), 0);
  const [added, deleted] = [sum((row) => row.added), sum((row) => row.deleted)];
  const change = diff?.message_change;
  const message = change
    ? {
        path: COMMIT_MSG,
        name: MESSAGE_ROW.name,
        dir: "",
        state: fileState(change.status),
        added: change.insertions,
        deleted: change.deletions,
        tooltip: MESSAGE_ROW.modified,
      }
    : undefined;
  return { title, summary: note || plural(rows.length, "file"), added, deleted, note, tooltip, rows, ...(message ? { message } : {}) };
}

function thread(chain: CommentChain): ThreadRow {
  const first = chain.comments[0];
  const where = NOT_FILES.includes(chain.path) ? "whole change" : `${path.posix.basename(chain.path)}${chain.line ? `:${chain.line}` : ""}`;
  const replies = chain.comments.slice(1);
  const mine = isYours(chain) ? YOURS[first?.state ?? ""] : undefined;
  const answered = !chain.resolved && chain.resolved_after_publish;
  const held = chain.held && !chain.resolved;
  const own = ownComment(chain);
  const notes = [mine ?? "", held ? "kept for you" : "", answered ? "your draft resolves it" : "", where, mine ? "" : (first?.author ?? "")];
  const icon: Icon = mine
    ? { icon: first?.state === "note" ? "note" : "edit" }
    : chain.resolved
      ? { icon: "pass", tone: "dim" }
      : answered
        ? { icon: "edit", tone: "good" }
        : held
          ? { icon: "person", tone: "warn" }
          : { icon: "comment-unresolved", tone: "warn" };
  return {
    ...icon,
    id: chain.root_id,
    text: first?.message.split("\n")[0] ?? where,
    body: first?.text ?? "",
    author: first ? (first.author ?? "you") : "",
    file: !NOT_FILES.includes(chain.path),
    notes: notes.filter(Boolean),
    tooltip: chain.comments.map((c) => `${c.author ?? "you"}${c.state === "published" ? "" : ` (${c.state})`}:\n${c.text}`).join("\n\n"),
    // Your own unpublished chain: nobody to reply to, nothing for the agent to keep from.
    reply: !mine,
    open: !mine && !chain.resolved,
    held: Boolean(chain.held),
    resolved: chain.resolved,
    resolving: chain.resolved_after_publish,
    draft: Boolean(!mine && own),
    edit: Boolean(mine && own),
    discard: own ? (mine ? DISCARD[own.state] : "Delete Your Draft Reply…") : "",
    replies: replies.map((c) => ({ author: c.author ?? (c.state === "published" ? "?" : "you"), state: c.state === "published" ? "" : c.state, text: c.text })),
  };
}

function finding(item: CiFinding, introduced: boolean | null): FindingRow {
  const where = item.path ? `${item.path}${item.line ? `:${item.line}` : ""}` : "";
  const origin = introduced === null ? "" : introduced ? "introduced here" : "also fails on the parent";
  const icon: Icon = introduced === null ? { icon: "question" } : introduced ? { icon: "flame", tone: "bad" } : { icon: "circle-outline", tone: "dim" };
  return {
    ...icon,
    text: item.message,
    notes: [item.tool, item.severity === "warning" ? "warning" : "", where, origin].filter(Boolean),
    tooltip: [item.message, item.detail ?? "", origin].filter(Boolean).join("\n\n"),
    path: item.path,
    line: item.line,
  };
}

function ciLinks(ci: CiView): CiLinkRow[] {
  if (ci.state !== "loaded") {
    return [];
  }
  return ci.contents.map((content) => {
    const failed = content.provenance.error !== null;
    const rows = content.findings.map((item) => ({ item, introduced: ci.introduced ? ci.introduced.has(item.fingerprint) : null }));
    // What this change broke comes first; what it inherited from below follows. Errors before warnings.
    const rank = (row: (typeof rows)[number]) => (row.introduced ? 0 : 2) + (row.item.severity === "warning" ? 1 : 0);
    rows.sort((a, b) => rank(a) - rank(b));
    const collapsed = (row: (typeof rows)[number]) => Boolean(content.collapse_warnings) && row.item.severity === "warning";
    const leading = rows.filter((row) => !collapsed(row));
    const warnings = rows.filter(collapsed);
    const counted = [plural(leading.length, "finding"), warnings.length ? plural(warnings.length, "warning") : ""];
    return {
      icon: failed ? "warning" : "beaker",
      tone: failed ? "warn" : undefined,
      text: content.provenance.build ?? content.label,
      detail: failed ? `could not be read: ${content.provenance.error}` : counted.filter(Boolean).join(" · "),
      url: content.provenance.url,
      tooltip: `${content.provenance.url}${content.provenance.truncated ? "\nThe log was cut: findings may be incomplete." : ""}`,
      findings: leading.map(({ item, introduced }) => finding(item, introduced)),
      warnings: warnings.map(({ item, introduced }) => finding(item, introduced)),
    };
  });
}

export function changeVm(state: ChangeState): ChangeVm {
  const { shown: commit, chains } = state;
  // Stopped before this commit is applied, what a push of it would do is not known yet: "ahead of
  // Gerrit" and what its votes would do are not said. That Gerrit has a newer patchset still holds.
  const stopped = state.stopped;
  const status = commit.patchset_status;
  const why =
    status === "newer" && !stopped
      ? `${AHEAD_WORDS}: ${SYNC_WORDS[sync({ ...commit, diverged: false })]}`
      : status === "outdated"
        ? OUTDATED_WORDS
        : undefined;
  const since = state.delta?.since;
  const reviewed = !state.local && state.from === "base" && since && since.patch_set !== null;
  const open = chains.filter((chain) => !chain.resolved && !isYours(chain)).length;
  const fromGerrit = chains.filter((chain) => !isYours(chain)).length;
  const yours = chains.length - fromGerrit;
  const counts = [fromGerrit ? `${open} unresolved of ${fromGerrit}` : "", yours ? `${yours} of yours, not published` : ""];
  const hasCi = commit.ci_failures.length > 0 || commit.ci_links.length > 0 || commit.attention_reasons.includes("ci-failed");
  const loading = state.loading;
  const words = sentence(reasonWords(commit.attention_reasons));
  // Nothing calls for attention, and whether it is ready to submit is not known yet: no green check meanwhile.
  const unsure = !words && !commit.submittable && loading?.commit && !loading.ready;
  return {
    key: commit.change_id ?? commit.sha ?? "",
    loading: loading?.base && !state.base ? { message: true, readOnly: state.readOnly, plain: isPlain(state.readOnly) } : undefined,
    head: {
      ...(unsure ? { icon: "loading" } : headIcon(commit)),
      text: words || (commit.submittable ? "Ready to submit" : unsure ? "Loading…" : "Nothing to do"),
      // "Not pushed" says it already; with the Gerrit state unknown, whether it is on Gerrit is unknown too.
      detail: commit.pushed ? commitVotes(commit) : commit.attention_reasons.includes("not-pushed") || commit.patchset_status === "unknown" ? "" : "not on Gerrit",
      why,
      badges: commit.pushed ? badges(commit).filter((badge): badge is Badge => badge !== null) : [],
      ...(stopped ? stoppedHead(stopped) : {}),
    },
    conflicts: stopped?.unmerged.length ? { summary: plural(stopped.unmerged.length, "file"), rows: stopped.unmerged.map(conflictRow) } : undefined,
    message: state.base?.message
      ? {
          key: commit.change_id ?? commit.sha ?? "",
          // Core takes the Change-Id footer out (`/diff`'s `message_text`) and puts it back on Apply.
          text: state.base.message_text ?? state.base.message,
          changeId: state.base.change_id ?? "",
          author: state.base.author ?? "",
          authorEmail: state.base.author_email ?? "",
          readOnly: state.readOnly,
          plain: isPlain(state.readOnly),
        }
      : undefined,
    compare: { from: fromPicker(state), to: toPicker(state), mode: modeToggle(state) },
    hint: reviewed
      ? {
          text: since.up_to_date
            ? `Nothing new since your review of patchset ${since.patch_set}`
            : `Since your review: patchset ${since.patch_set} → ${since.current_patch_set} · ${plural(state.delta?.files.length ?? 0, "file")}${since.rebased ? " · rebased" : ""}`,
          show: !since.up_to_date,
        }
      : undefined,
    files: files(state),
    // No comment chains: no section, as no CI is none.
    comments: loading?.commit
      ? { summary: LOADING, open: false, threads: [] }
      : chains.length
        ? { summary: counts.filter(Boolean).join(" · "), open: open > 0 || yours > 0, threads: chains.map(thread) }
        : undefined,
    ci: hasCi
      ? {
          // The head already says "CI failed": the section names the failing builds, or nothing.
          summary: commit.ci_failures.join(", "),
          state: state.ci.state,
          error: state.ci.state === "error" ? state.ci.error : "",
          // The builds and logs are the last pushed patchset's, true while stopped too; why there is
          // no log to read is about this commit's build, which there is not yet.
          noLinks: stopped ? "" : NO_CI_LINK,
          links: ciLinks(state.ci),
        }
      : undefined,
  };
}

/** The view's title bar: `Change <number>`. The subject is not repeated there: the commit message says it. */
export function changeHeading(number: number | null | undefined): string {
  return number ? `Change ${number}` : "Change";
}

/** The view as text, one line per row: what the end-to-end transcript shows of it. */
export function changeLines(vm: ChangeVm): string[] {
  if (vm.waiting || vm.empty || vm.problem) {
    return [vm.waiting?.text ?? vm.problem ?? vm.empty ?? ""];
  }
  const lines: string[] = [];
  const add = (depth: number, text: string, detail = "") => lines.push(`${"  ".repeat(depth)}${text}${detail ? ` — ${detail}` : ""}`);
  if (vm.head) {
    const buttons = actionsText(vm.head.actions);
    add(0, vm.head.text, `${vm.head.detail}${buttons ? `  ${buttons}` : ""}`);
  }
  if (vm.message) {
    add(0, "Commit message", `${vm.message.text.split("\n")[0]}${vm.message.readOnly ? "  (read-only)" : "  (editable)"}`);
  } else if (vm.loading?.message) {
    add(0, "Commit message", LOADING);
  }
  if (vm.compare) {
    const label = (picker: { options: Option[]; selected: string }) => picker.options.find((option) => option.value === picker.selected)?.label ?? "";
    const { from, to, mode } = vm.compare;
    add(0, "Comparing", `${label(from)} → ${label(to)} · default: ${MODES[mode.mode]}${mode.active ? "" : " (picked by hand)"}`);
  }
  if (vm.hint) {
    add(0, vm.hint.text);
  }
  if (vm.conflicts) {
    add(0, "Conflicts", vm.conflicts.summary);
    vm.conflicts.rows.forEach((row) => add(1, `⚠ ${row.text}`, row.detail));
  }
  if (vm.files) {
    add(0, vm.files.title, vm.files.note || `${vm.files.rows.length} · +${vm.files.added} −${vm.files.deleted}`);
    for (const file of [...(vm.files.message ? [vm.files.message] : []), ...vm.files.rows]) {
      add(1, file.name, `${file.dir ? `${file.dir} · ` : ""}${file.state} ${file.added === null ? "binary" : `+${file.added} −${file.deleted}`}`);
    }
  }
  if (vm.comments) {
    add(0, "Comments", vm.comments.summary);
    for (const row of vm.comments.threads) {
      const state = row.resolved ? "resolved" : row.open ? (row.held ? "open, kept for you" : "open") : "yours";
      add(1, row.text, `${[...row.notes, row.replies.length ? plural(row.replies.length, "reply").replace("replys", "replies") : ""].filter(Boolean).join(" · ")}  [${state}]`);
      row.replies.forEach((reply) => add(2, reply.author, `${reply.state ? `[${reply.state}] ` : ""}${reply.text.split("\n")[0]}`));
    }
  }
  if (vm.ci) {
    add(0, "CI", vm.ci.state === "error" ? vm.ci.error : vm.ci.summary);
    if (vm.ci.state === "loaded" && !vm.ci.links.length && vm.ci.noLinks) {
      add(1, vm.ci.noLinks);
    }
    for (const link of vm.ci.links) {
      add(1, link.text, link.detail);
      link.findings.forEach((row) => add(2, row.text, row.notes.join(" · ")));
      if (link.warnings.length) {
        add(2, plural(link.warnings.length, "warning"), "collapsed");
      }
    }
  }
  return lines;
}
