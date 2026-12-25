// Scratch runner (not for commit): a real VS Code on a copy of the playground repo, real ger, real Gerrit.
// WALK_REPO: the repository; WALK_OUT: where pictures and the log go; WALK_PHASE: which part of walkSuite.ts.
import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

const extensionDir = path.resolve(__dirname, "..", "..", "..");
const projectDir = path.resolve(extensionDir, "..");
const code = path.join(os.homedir(), ".cache", "ger-vscode-test", "VSCode-linux-x64", "code");
const repo = process.env.WALK_REPO!;
const out = path.resolve(process.env.WALK_OUT!);
const work = path.join(out, "work");
fs.mkdirSync(work, { recursive: true });
const profile = path.join(work, "profile");
fs.rmSync(profile, { recursive: true, force: true });
fs.mkdirSync(path.join(profile, "User"), { recursive: true });
const gitconfig = path.join(work, "gitconfig");
fs.writeFileSync(gitconfig, "[user]\n\tname = You (playground)\n\temail = pg-you@example.com\n");
const executable = `uv run --project ${projectDir} ger`;
fs.writeFileSync(
  path.join(profile, "User", "settings.json"),
  JSON.stringify({
    "ger.executable": executable,
    "ger.pollSeconds": 3600,
    "ger.notify": true,
    "security.workspace.trust.enabled": false,
    "workbench.startupEditor": "none",
    "chat.disableAIFeatures": true,
    "workbench.tips.enabled": false,
    "terminal.integrated.shellIntegration.enabled": true,
    "terminal.integrated.defaultProfile.linux": "bash",
    "terminal.integrated.fontSize": 13,
    "terminal.integrated.env.linux": { HOME: path.join(work, "home") },
    "window.commandCenter": false,
    "git.openRepositoryInParentFolders": "always",
    "extensions.ignoreRecommendations": true,
    "update.mode": "none",
    "telemetry.telemetryLevel": "off",
  }),
);
fs.mkdirSync(out, { recursive: true });
fs.mkdirSync(path.join(work, "home"), { recursive: true });
fs.writeFileSync(path.join(work, "home", ".bashrc"), `PS1="\\[\\e[32m\\]you@laptop\\[\\e[0m\\]:\\[\\e[34m\\]\\W\\[\\e[0m\\]$ "\nexport PAGER=cat GIT_PAGER=cat\nalias ger=\"${projectDir}/.venv/bin/ger\"\n`);
const env: NodeJS.ProcessEnv = {
  ...process.env,
  GIT_CONFIG_GLOBAL: gitconfig,
  GIT_CONFIG_NOSYSTEM: "1",
  XDG_CACHE_HOME: path.join(work, "cache"),
  XDG_CONFIG_HOME: path.join(work, "config"),
  WALK_DEVTOOLS: path.join(profile, "DevToolsActivePort"),
  WALK_PROJECT: projectDir,
  PAGER: "cat",
  GIT_PAGER: "cat",
};
delete env.ELECTRON_RUN_AS_NODE;
const ran = spawnSync(
  code,
  [
    repo,
    `--extensionDevelopmentPath=${extensionDir}`,
    `--extensionTestsPath=${path.join(__dirname, "reviewSuite.js")}`,
    `--user-data-dir=${profile}`,
    `--extensions-dir=${path.join(work, "extensions")}`,
    "--disable-workspace-trust",
    "--skip-welcome",
    "--skip-release-notes",
    "--disable-updates",
    "--ozone-platform=headless",
    "--remote-debugging-port=0",
  ],
  { env, stdio: "inherit", timeout: Number(process.env.WALK_TIMEOUT ?? 2400) * 1000 },
);
console.log(`walk: exit ${ran.status ?? ran.signal}; log ${path.join(out, "log.md")}`);
