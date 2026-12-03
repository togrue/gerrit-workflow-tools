// Takes everything that comes from the repository or from Gerrit out of what the views show, for a
// report that may leave a secret project (src/report.ts). Default-deny: SHAPES says for every field
// of the view models what happens to it, and a field it does not name is replaced and its key
// renamed, so a field added next month is safe before anyone decides about it here.
//
// Kept: booleans, counts, and strings that are ours: one of a fixed set (icons, tones, states), or a
// sentence made of our words and counts only. Replaced: all other text, by filler words with the
// same length and line breaks (not a transformation of the original: nothing can be guessed back
// from it); paths, by made-up segments, as many and roughly as long; people, SHAs, Change-Ids,
// change numbers, line numbers, URLs and ids, by unrelated ones of the same shape. Within one report
// the same original gets the same replacement, from a table that lives only as long as the call.
//
// Pure: no `vscode` import, unit-tested (test/anonymize.test.ts).

import { randomInt } from "node:crypto";

import { AHEAD_WORDS, COMMIT_MSG, DISCARD, LOADING, MESSAGE_ROW, MODES, MODE_ICONS, SIDE_WORDS, NOTHING_SHOWN, NOT_FILES, NO_CI_LINK, OUTDATED_WORDS, READ_ONLY, STOPPED_WORDS, YOURS } from "./changeRows";
import { Names, Random } from "./fakes";
import { ATTENTION_ICONS, FILE_STATES, PROGRESS_ORDER, PROGRESS_WORDS, REASON_WORDS } from "./format";
import { SECTION_TITLES, TREE_WORDS } from "./chainRows";
import { MARKER_WORDS, MERGE_WORDS, REBASE_ACTIONS, REBASE_WORDS, SYNC_ICONS, SYNC_WORDS } from "./stackRows";
import { WELCOMED, welcome } from "./state";

type Json = Record<string, unknown>;
const isObject = (value: unknown): value is Json => typeof value === "object" && value !== null && !Array.isArray(value);

// --- What happens to a field -----------------------------------------------------------

/** What becomes of one value; `parent` is the object it is in (for an item of a list, the object the list is in). */
type Leaf = (value: unknown, names: Names, parent: Json) => unknown;
/** A field's treatment: a leaf, an object's fields by name, or a list of one shape. */
type Shape = Leaf | { readonly [key: string]: Shape } | readonly [Shape];

/** A value nothing was decided about (or of a type its field should not have): nothing of it is kept but its outline. */
function deny(value: unknown, names: Names): unknown {
  if (typeof value === "string") {
    return names.text(value);
  }
  if (typeof value === "number") {
    return Number.isInteger(value) && value >= 0 ? Number(names.number(String(value))) : 0;
  }
  if (typeof value === "boolean") {
    return false;
  }
  if (Array.isArray(value)) {
    return value.map((item) => deny(item, names));
  }
  if (isObject(value)) {
    // A key may be data too (a map by path): the keys go as well.
    return Object.fromEntries(Object.values(value).map((item, index) => [`unclassified${index + 1}`, deny(item, names)]));
  }
  return null;
}

/** A leaf for strings; any other type under it is denied. */
function string(replace: (text: string, names: Names, parent: Json) => string): Leaf {
  return (value, names, parent) => (typeof value === "string" ? replace(value, names, parent) : deny(value, names));
}

/** Kept as it is: a boolean, or a number that counts (comments, lines added, rows that can move). Never a string. */
const KEEP: Leaf = (value, names) => (typeof value === "boolean" || typeof value === "number" ? value : deny(value, names));
const TEXT = string((text, names) => names.text(text));
const PERSON = string((text, names) => names.person(text));
const SHA = string((text, names) => names.hex(text));
const CHANGE_ID = string((text, names) => names.changeId(text));
const KEY = string((text, names) => names.key(text));
/** The Change-Id beside the commit message: none stays none. */
const FOOTER_CHANGE_ID = string((text, names) => (text ? names.changeId(text) : ""));
const URL = string((text, names) => names.url(text));
const ID = string((text, names) => names.id(text));
const PATH = string((text, names) => (NOT_FILES.includes(text) ? text : names.path(text)));
/** A line in a file: where something is, not how many. */
const LINE: Leaf = (value, names) => (typeof value === "number" && Number.isInteger(value) && value > 0 ? Number(names.number(String(value))) : deny(value, names));

type Ours = string | RegExp | ((text: string) => boolean);

/**
 * A string of ours is kept: one of the fixed `known` strings, or one a pattern of our own words
 * and counts matches from start to end. Whatever else stands there goes to `otherwise`.
 */
function ours(known: readonly Ours[], otherwise: Leaf = TEXT): Leaf {
  const tests = known.map((one) => {
    if (typeof one === "string") {
      return (text: string) => text === one;
    }
    if (typeof one === "function") {
      return one;
    }
    const whole = new RegExp(`^(?:${one.source})$`, one.flags);
    return (text: string) => whole.test(text);
  });
  return (value, names, parent) => (typeof value === "string" && tests.some((test) => test(value)) ? value : otherwise(value, names, parent));
}

/** `leaf` for each part of a string that `separator` divides: lines, or what stands between ` · `. */
function each(separator: string, leaf: Leaf): Leaf {
  return (value, names, parent) =>
    typeof value === "string"
      ? value
          .split(separator)
          .map((part) => String(leaf(part, names, parent)))
          .join(separator)
      : deny(value, names);
}

/** Our words around something of theirs: `pattern` (start to end) catches theirs, `rebuild` writes the string anew around what it became. */
function around(pattern: RegExp, rebuild: (names: Names, ...theirs: string[]) => string, otherwise: Leaf = TEXT): Leaf {
  const whole = new RegExp(`^(?:${pattern.source})$`, pattern.flags);
  return (value, names, parent) => {
    const match = typeof value === "string" ? whole.exec(value) : null;
    return match ? rebuild(names, ...match.slice(1)) : otherwise(value, names, parent);
  };
}

// --- Our own words ---------------------------------------------------------------------

/** Every codicon a view model names. */
export const ICONS = [
  ...Object.values(SYNC_ICONS),
  ...ATTENTION_ICONS,
  ...["beaker", "cloud-download", "debug-continue", "edit", "eye", "flame", "git-branch", "history", "link-external", "list-selection", "loading", "note", "person", "person-add", "target", "thumbsdown", "thumbsup"],
  ...Object.values(MODE_ICONS),
];
const ICON = ours(ICONS);
const TONE = ours(["good", "bad", "warn", "plain", "dim"]);

const COUNT = "\\d{1,6}";
const AGE = "\\d{1,5}[mhd]";
const PATCHSET = "\\d{1,4}";
const NOTE = "( on the last pushed patchset; Gerrit may not keep it for this code)?";
/** `V+1 CR-2 💬3`, `last pushed V+1`, `no votes` (format.ts, votes and commitVotes). */
const VOTES = new RegExp(`(last pushed )?(no votes|(V|CR)[+-]?\\d|💬${COUNT})( ((V|CR)[+-]?\\d|💬${COUNT}))*`, "u");

/** `CI failed, unresolved comments`: attention reasons in our words (format.ts, reasonWords), as a sentence or not. */
const reasons = (text: string) => text.split(", ").every((word) => REASON_WORDS.some((known) => known.toLowerCase() === word.toLowerCase()));

/** What a view says in place of its content (state.ts, waitingFor). */
const WAITING: Shape = {
  text: ours(["Starting ger serve…", /(Your local stack|A change) shows here once ger runs\. Review chains says what is missing and what to do next\./]),
  link: { label: ours(["Show Review Chains"]), command: ours(["ger.overview.focus"]) },
};

const READ_ONLY_WORDS = ours(["", ...Object.values(READ_ONLY)]);
const ORIGIN = ["introduced here", "also fails on the parent"];

/** One line of a tooltip: kept where it is a sentence of ours, filler where it has their words in it. */
const TOOLTIP_LINE = ours([
  ...Object.values(SYNC_WORDS),
  ...Object.values(MARKER_WORDS),
  MERGE_WORDS,
  ...ORIGIN,
  reasons,
  "no open issues",
  "Still to be replayed by the rebase.",
  "Held back by the ready boundary: ger push will not send it.",
  "It stays where it is: git rebase cannot replay a merge, so the newest merge and what is below it are not moved, folded or dropped.",
  REBASE_WORDS.tooltip,
  REBASE_WORDS.resolve,
  "The log was cut: findings may be incomplete.",
  new RegExp(`${COUNT} unresolved comments?`),
  "No reviewers assigned: nobody is asked to review it",
  new RegExp(`(Code-Review|Verified) [+-]\\d${NOTE}`),
  new RegExp(`CI failed${NOTE}`),
]);
const TOOLTIP = each("\n", TOOLTIP_LINE);

const BADGE: Shape = {
  kind: ours(["comments", "review", "ci"]),
  icon: ICON,
  tone: TONE,
  /** A count of comments, or a vote. */
  text: ours([new RegExp(`([+-]?${COUNT})?`)]),
  title: TOOLTIP,
  stale: KEEP,
};

/** A row's key is its Change-Id or its commit: it becomes what that field becomes. */
const ROW_KEY = string((text, names, row) => (text === row.changeId ? names.changeId(text) : names.key(text)));

/** A banner's words, or a line about the upstream ("<branch> has no upstream…", "Track <branch>", an error of git's: filler). */
const INFO_TEXT = ours([REBASE_WORDS.conflict, REBASE_WORDS.resolved, REBASE_WORDS.split, REBASE_WORDS.progress, "No local commits", "Choose another upstream branch…", "Choose an upstream branch…"]);

/** A rebase's buttons: Continue, Abort, Skip. */
const ACTIONS: Shape = [
  {
    label: ours(Object.values(REBASE_ACTIONS).map((action) => action.label)),
    title: ours(Object.values(REBASE_ACTIONS).map((action) => action.title)),
    command: { id: ours(Object.values(REBASE_ACTIONS).map((action) => action.command)), args: [TEXT] },
    primary: KEEP,
  },
];

/** A conflicted file's row (`conflictRow`), under Local stack's banner and in the Change view's Conflicts. */
const CONFLICT_ROW = {
  // It says its path: it becomes what its `conflict` becomes.
  text: string((text, names, info) => String((text === info.conflict ? PATH : INFO_TEXT)(text, names, info))),
  detail: ours([REBASE_WORDS.ready, REBASE_WORDS.onTop, REBASE_WORDS.asBefore, REBASE_WORDS.conflicted]),
  icon: ICON,
  tone: TONE,
  tooltip: TOOLTIP,
  conflict: PATH,
};

const STACK: Shape = {
  waiting: WAITING,
  info: [
    {
      ...CONFLICT_ROW,
      command: { id: ours(["ger.setUpstream"]), args: [TEXT] },
      actions: ACTIONS,
    },
  ],
  rows: [
    {
      key: ROW_KEY,
      sha: SHA,
      shortSha: SHA,
      summary: TEXT,
      changeId: CHANGE_ID,
      url: URL,
      sync: ours(Object.keys(SYNC_ICONS)),
      syncIcon: ICON,
      syncTitle: ours(Object.values(SYNC_WORDS)),
      marker: ours(["rebase", "conflict"]),
      dim: KEEP,
      merge: KEEP,
      pinned: KEEP,
      /** Our words, and the short commit id. */
      notes: [ours(["HEAD", "merge", "code changed", "held back", "abandoned"], SHA)],
      badges: [BADGE],
      tooltip: TOOLTIP,
      squash: KEEP,
    },
  ],
  frozen: ours(["A rebase is in progress: finish it (git rebase --continue) or abort it (git rebase --abort) before you move commits."]),
  /** How many rows can move. */
  movable: KEEP,
};

/** `Local 1a2b3c4`, `PS 3 · current`, `Base`: a side From or To names. A patchset's number says how many there were, as a count does. */
const SIDE_LABEL = around(/Local ([0-9a-f]+)/, (names, sha) => `Local ${names.hex(sha)}`, ours([new RegExp(`PS ${PATCHSET}( · (current|you reviewed|current, you reviewed))?`), ...Object.values(SIDE_WORDS).filter((words) => typeof words === "string")]));
const SIDE = ours([new RegExp(`base|local|current|reviewed|${PATCHSET}`)]);
const PICKER: Shape = { options: [{ value: SIDE, label: SIDE_LABEL, disabled: KEEP }], selected: SIDE };
const MODE = ours(Object.keys(MODES));
const MODE_WORDS = `(${Object.values(MODES).join("|")})`;

/** A file's name and folder as its row shows them: those of what its path became. */
const FILE_NAME = string((text, names, row) => (typeof row.path === "string" && row.path.split("/").at(-1) === text ? (names.path(row.path).split("/").at(-1) ?? "") : names.fileName(text)));
const FILE_DIR = string((text, names, row) => (typeof row.path === "string" && row.path.split("/").slice(0, -1).join("/") === text ? names.path(row.path).split("/").slice(0, -1).join("/") : names.path(text)));

/** A file's name, with the line when there is one: where a comment is. */
const WHERE = around(/(.*?)(?::(\d+))?/, (names, file, line) => `${names.fileName(file)}${line ? `:${names.number(line)}` : ""}`);
/** Under a comment: our words, then where it is, then who wrote it. */
const THREAD_NOTE = ours([...Object.values(YOURS), "kept for you", "your draft resolves it", "whole change"], (value, names, row) => (value === row.author ? PERSON(value, names, row) : WHERE(value, names, row)));
const WHO = ours(["you", "?", ""], PERSON);

/** Under a CI finding: the tool that found it (theirs), our words, and the file and line it stands in. */
const FINDING_NOTE = ours(["warning", ...ORIGIN], (value, names, row) => {
  if (typeof value === "string" && typeof row.path === "string" && (value === row.path || value === `${row.path}:${String(row.line)}`)) {
    return `${names.path(row.path)}${value === row.path ? "" : `:${names.number(String(row.line))}`}`;
  }
  return TEXT(value, names, row);
});
const FINDING: Shape = { icon: ICON, tone: TONE, text: TEXT, notes: [FINDING_NOTE], tooltip: TOOLTIP, path: PATH, line: LINE };

const CHANGE: Shape = {
  waiting: WAITING,
  /** `Loading <subject>…` has the subject in it: filler. */
  empty: ours([NOTHING_SHOWN]),
  /** An error as git or Gerrit worded it. */
  problem: TEXT,
  key: KEY,
  loading: { message: KEEP, readOnly: READ_ONLY_WORDS, plain: KEEP },
  head: {
    icon: ICON,
    tone: TONE,
    text: ours(
      [reasons, "Ready to submit", "Loading…", "Nothing to do", STOPPED_WORDS.resolved, new RegExp(STOPPED_WORDS.conflicts(0).replace("0", COUNT))],
      around(/Conflict in (.+) — resolve it, then Continue/, (names, file) => STOPPED_WORDS.conflict(names.path(file))),
    ),
    detail: ours([VOTES, "not on Gerrit"]),
    why: ours([OUTDATED_WORDS, ...Object.values(SYNC_WORDS).map((words) => `${AHEAD_WORDS}: ${words}`)]),
    badges: [BADGE],
    actions: ACTIONS,
  },
  conflicts: { summary: ours([new RegExp(`${COUNT} files?`)]), rows: [CONFLICT_ROW] },
  message: { key: KEY, text: TEXT, changeId: FOOTER_CHANGE_ID, author: PERSON, authorEmail: PERSON, readOnly: READ_ONLY_WORDS, plain: KEEP },
  compare: {
    from: PICKER,
    to: PICKER,
    mode: {
      mode: MODE,
      icon: ICON,
      next: MODE,
      active: KEEP,
      title: ours([new RegExp(`Default comparison: ${MODE_WORDS}( — (not possible for this change|From and To picked by hand for this change))?\\. Click for ${MODE_WORDS}\\.`)]),
    },
  },
  hint: {
    text: ours([new RegExp(`Nothing new since your review of patchset ${PATCHSET}`), new RegExp(`Since your review: patchset ${PATCHSET} → ${PATCHSET} · ${COUNT} files?( · rebased)?`)]),
    show: KEEP,
  },
  files: {
    title: ours(["Files", STOPPED_WORDS.files, "Gerrit vs. local", "Since your review", "Compared", new RegExp(`(Gerrit vs\\. local|Since your review|Compared): patchset ${PATCHSET} → (patchset ${PATCHSET}|local)( \\(rebased\\))?`)]),
    summary: ours([
      new RegExp(`${COUNT} files?`),
      LOADING,
      "could not be compared",
      "you have not reviewed this change yet",
      "the commit is not available here",
      new RegExp(`nothing new: you reviewed patchset ${PATCHSET}`),
      new RegExp(`identical to patchset ${PATCHSET}( — nothing to push)?`),
    ]),
    /** Lines added and removed, in all. */
    added: KEEP,
    deleted: KEEP,
    note: ours([
      "",
      LOADING,
      "could not be compared",
      "you have not reviewed this change yet",
      "the commit is not available here",
      new RegExp(`nothing new: you reviewed patchset ${PATCHSET}`),
      new RegExp(`identical to patchset ${PATCHSET}( — nothing to push)?`),
    ]),
    tooltip: ours([
      "What the change does: its files against the parent commit.",
      STOPPED_WORDS.filesTooltip,
      "The two versions sit on different parents. Only files the change touches are listed; inside them, edits that came in from underneath show too.",
      "What your commit changes compared with the patchset Gerrit has: what a push would upload on top.",
      "What changed after the patchset you last voted or commented on.",
      "What changed from the version under From to the one under To.",
    ]),
    /** The commit message's row: all ours but its counts. */
    message: {
      path: ours([COMMIT_MSG]),
      name: ours([MESSAGE_ROW.name]),
      dir: ours([""]),
      state: ours(Object.values(FILE_STATES)),
      added: KEEP,
      deleted: KEEP,
      tooltip: ours([MESSAGE_ROW.added, MESSAGE_ROW.modified]),
    },
    rows: [
      {
        path: PATH,
        name: FILE_NAME,
        dir: FILE_DIR,
        /** Git's status in a word; a letter this does not know is passed on as it came. */
        state: ours(Object.values(FILE_STATES)),
        /** Lines added and removed in this file. */
        added: KEEP,
        deleted: KEEP,
        /** The path, or `old → new` for a rename. */
        tooltip: each(" → ", PATH),
      },
    ],
  },
  comments: {
    summary: each(" · ", ours([LOADING, "none", new RegExp(`${COUNT} unresolved of ${COUNT}`), new RegExp(`${COUNT} of yours, not published`)])),
    open: KEEP,
    threads: [
      {
        icon: ICON,
        tone: TONE,
        id: ID,
        text: TEXT,
        body: TEXT,
        author: WHO,
        file: KEEP,
        notes: [THREAD_NOTE],
        /** Who wrote what, comment by comment. */
        tooltip: TEXT,
        reply: KEEP,
        open: KEEP,
        held: KEEP,
        resolved: KEEP,
        resolving: KEEP,
        draft: KEEP,
        edit: KEEP,
        discard: ours(["", "Delete Your Draft Reply…", ...Object.values(DISCARD)]),
        replies: [{ author: WHO, state: ours(["", "draft", "local-draft", "note"]), text: TEXT }],
      },
    ],
  },
  ci: {
    /** The names of the builds that failed. */
    summary: TEXT,
    state: ours(["closed", "loading", "error", "loaded"]),
    error: TEXT,
    noLinks: ours(["", NO_CI_LINK]),
    links: [
      {
        icon: ICON,
        tone: TONE,
        /** The build's name. */
        text: TEXT,
        /** `could not be read: <why>` has the CI server's words in it: filler. */
        detail: ours([new RegExp(`${COUNT} findings?( · ${COUNT} warnings?)?`)]),
        url: URL,
        /** The build's URL, and whether its log was cut. */
        tooltip: each("\n", ours(["The log was cut: findings may be incomplete."], URL)),
        findings: [FINDING],
        warnings: [FINDING],
      },
    ],
  },
};

/** One part of a Review chains row's detail: ours, else a change number or the owner's name. */
const CHAIN_NOTE = ours(
  [
    "in your stack",
    "newest first",
    "oldest first",
    new RegExp(`${COUNT} (changes?|chains?|needs? you|unresolved comments?)`),
    new RegExp(`${COUNT}/${COUNT} submittable`),
    reasons,
    // How long it waits: a duration, as the row shows it.
    new RegExp(`waiting ${AGE}|idle ${AGE}`),
  ],
  string((text, names) => (/^\d+$/.test(text) ? names.number(text) : names.person(text))),
);

/** A change number: it becomes what the same number in a row's detail becomes. */
const NUMBER: Leaf = (value, names) => (typeof value === "number" && Number.isInteger(value) && value > 0 ? Number(names.number(String(value))) : deny(value, names));

/** A row's key: ours for a section, the headline and a line of ours; else it names a chain, which becomes a made-up key. */
const CHAIN_ROW_KEY = ours([/headline|section:(to-review|outgoing)|info:(to-review|outgoing|error|nothing)/], KEY);

/** A link of the welcome (state.ts, `welcome`), or a row's button. */
const LINKS = (welcomes: ReturnType<typeof welcome>[]) => {
  const links = welcomes.flatMap((lines) => (lines ?? []).flatMap((line) => line.links));
  return [{ label: ours(links.map((link) => link.label)), command: ours(links.map((link) => link.command)), args: [ours(links.flatMap((link) => (link.args ?? []).map(String)))] }] as Shape;
};
const WELCOMES = WELCOMED.flatMap((state) => [welcome(state), welcome(state, { emptyWorkspace: true })]);

const PROGRESS = ours(PROGRESS_ORDER);
/** A chain's or change's progress in our words (format.ts, `progressWords`, `PROGRESS_WORDS`). */
const PROGRESS_LINE = new RegExp(`(${COUNT} (with )?)?(${Object.values(PROGRESS_WORDS).join("|").replace(/\+/g, "\\+")})`);

/** A row of Review chains (chainRows.ts): its label is a subject, a chain's top change number, or the headline with a subject in it. */
const CHAIN_ROW: { [key: string]: Shape } = {
  key: CHAIN_ROW_KEY,
  kind: ours(["headline", "info", "section", "chain", "change"]),
  label: ours([...Object.values(SECTION_TITLES), ...Object.values(TREE_WORDS)], string((text, names) => (/^\d+$/.test(text) ? names.number(text) : names.text(text)))),
  detail: each(" · ", CHAIN_NOTE),
  icon: ICON,
  tone: TONE,
  sync: ours(Object.keys(SYNC_ICONS)),
  syncIcon: ICON,
  syncTitle: ours(Object.values(SYNC_WORDS)),
  /** Reasons in our words; the project, branch and owner of a chain, and the query of a section, are filler. */
  tooltip: each(
    "\n",
    each(" · ", ours([
      reasons,
      PROGRESS_LINE,
      VOTES,
      "no open issues",
      "The most important thing right now. Click to open it.",
      "New activity since you last looked.",
      "Commits of this chain are in your local stack.",
      "Part of this chain sits on an older patchset of its parent.",
    ])),
  ),
  badges: [BADGE],
  progress: [{ state: PROGRESS, count: KEEP, cells: KEEP }],
  mark: PROGRESS,
  active: KEEP,
  open: KEEP,
  target: { chain: KEY, number: NUMBER },
  context: { webviewSection: ours(["chain", "change"]), gerUrl: KEEP, gerLocal: KEEP },
  actions: [
    {
      command: ours(["ger.stack.edit", "ger.review", "ger.checkout", "ger.openInGerrit"]),
      icon: ICON,
      title: ours(["Edit Commit Here", "Review Change", "Check Out to Work On", "Open in Gerrit"]),
    },
  ],
  command: ours(["ger.openHeadline"]),
};
CHAIN_ROW.children = [CHAIN_ROW];

const CHAINS: Shape = {
  /** Our sentences; the refusal of an API version it cannot use names versions only, and is filler like any other. */
  welcome: [{ text: ours(WELCOMES.flatMap((lines) => (lines ?? []).map((line) => line.text))), links: LINKS(WELCOMES) }],
  rows: [CHAIN_ROW],
};

const SHAPES = { chains: CHAINS, stack: STACK, change: CHANGE };

// --- The walk --------------------------------------------------------------------------

/** What the views showed, with nothing of the repository or of Gerrit left in it. */
export interface Anonymized {
  chains: unknown;
  stack: unknown;
  change: unknown;
  /**
   * Fields SHAPES does not name, as `change.files.rows[].mode`: they were replaced. For the test
   * that makes a new field a decision; not for a report, as a key may be data.
   */
  unclassified: string[];
}

/**
 * `views` (the view models of Review chains, Local stack and Change; null for one that is not
 * there) as a report may carry them. One call is one report: the same original becomes the
 * same replacement within it, and something else in the next.
 */
export function anonymize(views: { chains: unknown; stack: unknown; change: unknown }, random: Random = randomInt): Anonymized {
  const names = new Names(random);
  const unclassified = new Set<string>();
  const walk = (value: unknown, shape: Shape, path: string, parent: Json): unknown => {
    if (value === null || value === undefined) {
      return value ?? null;
    }
    if (typeof shape === "function") {
      return shape(value, names, parent);
    }
    if (Array.isArray(shape)) {
      return Array.isArray(value) ? value.map((item) => walk(item, shape[0], `${path}[]`, parent)) : deny(value, names);
    }
    if (!isObject(value)) {
      return deny(value, names);
    }
    const fields = shape as { readonly [key: string]: Shape };
    const out: Json = {};
    let unknown = 0;
    for (const [key, item] of Object.entries(value)) {
      if (item === undefined) {
        continue; // JSON has no undefined: the key would not be in the file either
      }
      if (Object.hasOwn(fields, key)) {
        out[key] = walk(item, fields[key], `${path}.${key}`, value);
      } else {
        unclassified.add(`${path}.${key}`);
        out[`unclassified${++unknown}`] = deny(item, names);
      }
    }
    return out;
  };
  return {
    chains: walk(views.chains, SHAPES.chains, "chains", {}),
    stack: walk(views.stack, SHAPES.stack, "stack", {}),
    change: walk(views.change, SHAPES.change, "change", {}),
    unclassified: [...unclassified].sort(),
  };
}
