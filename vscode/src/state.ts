// What the Gerrit views can show, as the `ger.state` context key the menus follow, and what each
// view says while it cannot show its content: Review chains says what is missing and what to do
// (`welcome`), the other two point to it (`waitingFor`). No `vscode` import: unit-tested.

import { GerApiError } from "./api";
import { IncompatibleServe } from "./compat";
import { ExecutableNotFound, ServeFailed } from "./server";

export type GerState =
  /** `ger serve` is starting, or answering its first request. */
  | "starting"
  | "ready"
  /** Restricted Mode: ger runs git and the program the settings name, so nothing starts until you trust the folder. */
  | "untrusted"
  /** No workspace folder is in a git checkout. */
  | "no-repo"
  /** The program `ger.executable` names is not there. */
  | "no-executable"
  /** The checkout lacks Gerrit settings (`ger.webUrl`, credentials): `ger setup` fixes it. */
  | "setup"
  /** `ger serve` speaks an API version this extension cannot use: ger or the extension needs updating. */
  | "incompatible"
  /** Anything else: `ger serve` crashed, or answered with a bug. Retry, or read the log. */
  | "failed";

/** Which state a failure to load leaves. Gerrit and git conditions come classified from the server, by code. */
export function failureState(error: unknown): GerState {
  if (error instanceof ExecutableNotFound) {
    return "no-executable";
  }
  if (error instanceof IncompatibleServe) {
    return "incompatible";
  }
  const code = error instanceof GerApiError || error instanceof ServeFailed ? error.code : undefined;
  if (code === "CONFIG") {
    return "setup";
  }
  // Before serving, GIT is the only reason it gives: this is not a git checkout.
  return error instanceof ServeFailed && code === "GIT" ? "no-repo" : "failed";
}

/** Why a refresh that failed left the last overview in place: what the served error code says, else its message. */
export function staleReason(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error);
  return error instanceof GerApiError && error.code === "GERRIT" ? `Gerrit unreachable: ${message}` : message;
}

/** A button that runs a command. */
export interface Link {
  label: string;
  command: string;
  args?: unknown[];
}

/** What a webview view shows in place of its content while ger is not running. */
export interface Waiting {
  text: string;
  /** A button under the text. */
  link?: Link;
}

/**
 * One paragraph of what Review chains says while ger is not running, and the buttons under it.
 * `**bold**` and `` `code` `` in `text` are drawn so.
 */
export interface WelcomeLine {
  text: string;
  links: Link[];
}

const RETRY: Link = { label: "Retry", command: "ger.refresh" };
const SHOW_LOG: Link = { label: "Show Log", command: "ger.showLog" };
const OPEN_FOLDER: Link = { label: "Open Folder", command: "workbench.action.files.openFolder" };
const line = (text: string, ...links: Link[]): WelcomeLine => ({ text, links });

/**
 * What Review chains says in `state` instead of its rows: why ger is not running, and the next
 * step. Undefined when ger runs. `emptyWorkspace`: no folder is open at all (`no-repo` says so
 * then); `incompatible`: the refusal, said first, which names the versions.
 */
export function welcome(state: GerState, options: { emptyWorkspace?: boolean; incompatible?: IncompatibleServe } = {}): WelcomeLine[] | undefined {
  switch (state) {
    case "ready":
      return undefined;
    case "no-repo":
      return options.emptyWorkspace
        ? [line("Open a folder with a Gerrit checkout to see your review chains and your local stack.", OPEN_FOLDER)]
        : [line("None of the folders in this window is in a git checkout. Open the folder of a Gerrit checkout.", OPEN_FOLDER)];
    case "untrusted":
      return [
        line(
          "ger starts once you trust this folder: it runs git and the program in **ger.executable** here, which a repository you do not trust could make run its own code.",
          { label: "Manage Workspace Trust", command: "workbench.trust.manage" },
        ),
      ];
    case "starting":
      return [line("Starting `ger serve`…", SHOW_LOG)];
    case "no-executable":
      return [
        line("The program that runs ger was not found. Install it (in a terminal, with uv or pipx), then press Retry.", { label: "Install ger", command: "ger.installCli" }, RETRY),
        line("Already installed? Set **ger.executable** to how to run it (for example `uv run ger`, or the full path of the program).", {
          label: "Open Settings",
          command: "workbench.action.openSettings",
          args: ["ger.executable"],
        }),
      ];
    case "setup":
      return [
        line(
          "This repository is not set up for Gerrit yet: ger needs its web address (`ger.webUrl`) and your credentials, and `ger setup` asks for them.",
          { label: "Run ger setup", command: "ger.setup" },
          RETRY,
        ),
      ];
    case "incompatible":
      return [
        ...(options.incompatible ? [line(options.incompatible.message)] : []),
        line(
          "ger and this extension do not speak the same version of the `ger serve` API, so nothing can be shown. The line above says which one to update.",
          { label: "Install the Matching ger", command: "ger.installCli" },
          RETRY,
          SHOW_LOG,
        ),
      ];
    case "failed":
      return [line("`ger serve` stopped or failed. The log says why.", RETRY, SHOW_LOG)];
  }
}

/** Every state Review chains has a welcome for: all but `ready`. */
export const WELCOMED: readonly GerState[] = ["no-repo", "untrusted", "starting", "no-executable", "setup", "incompatible", "failed"];

/**
 * Why `what` (a view's content, as a noun phrase) is not shown in `state`; undefined when it is.
 * `incompatible`: the refusal, when that is the state; the view then says it and offers the fix.
 */
export function waitingFor(state: GerState, what: string, incompatible?: IncompatibleServe): Waiting | undefined {
  if (state === "ready") {
    return undefined;
  }
  if (state === "starting") {
    return { text: "Starting ger serve…" };
  }
  if (state === "incompatible" && incompatible) {
    return { text: incompatible.message, link: { label: incompatible.gerOlder ? "Update ger" : "Install Matching ger", command: "ger.installCli" } };
  }
  return {
    text: `${what} shows here once ger runs. Review chains says what is missing and what to do next.`,
    link: { label: "Show Review Chains", command: "ger.overview.focus" },
  };
}

/** States only you can end (install or update ger, run `ger setup`, trust the folder, open a repository): polling them again would only restart `ger serve` to fail again. */
export function waitsForYou(state: GerState): boolean {
  return state === "no-executable" || state === "setup" || state === "untrusted" || state === "no-repo" || state === "incompatible";
}
