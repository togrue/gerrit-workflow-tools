# `ger serve` keeps its Settings snapshot while every file it came from is unchanged

`ger serve` opens a **run context** per request ([ADR-0014](0014-memos-live-on-the-run.md)), and
each began with a `git config --list --show-scope`: one process spawn per request just to learn
a configuration that almost never changes between two polls. On Windows a spawn is the
dearest thing the service does, and a profile of the editor's poll showed it as one of the
half-dozen git calls behind every `/overview` and `/stack`.

ADR-0014 rejected memos keyed by HEAD or the index mtime because their keys "still miss config
edits" and "is it still valid" stayed a guess. For the configuration itself it is not a guess:
git's configuration is files, and git says which. The system and global files
(`git var GIT_CONFIG_SYSTEM`, `GIT_CONFIG_GLOBAL`), the repository's `config` and
`config.worktree`, every file a value came from (`--show-origin`), every file an
`include.path` or `includeIf.*.path` names, taken or not, and `HEAD` when an
`includeIf "onbranch:…"` makes the branch matter. The environment (`GIT_CONFIG_*`, `-c`) is
fixed for the life of the process.

## Decision

`core/config/settings_reuse.py` (`SettingsReuse`, one per `GerApi`) serves the last **Settings**
snapshot again when a `stat` of each of those files, missing ones included, matches the one
taken *before* that snapshot was read. Otherwise it reads again. It also reads again when:

- a file was written within `RACY_SECONDS` of the read (a second write could keep the same
  timestamp: git's "racy" problem, FAT's two-second resolution);
- a value came from neither a file nor the command line, an include path is relative to git's
  install prefix, or git failed;
- git does not name its system or global file (a git older than 2.42 or so): the cache is off;
- the request says `refresh=1`.

A stamp is `(mtime, ctime, size, inode)`. Git writes config by renaming a lock file over it, so
its own writes, ger's included, always change the inode.

Command runs are unchanged: one snapshot per run, read at the entry point.

## Considered options

**Watch the files with a notification API.** Rejected for now: a stat of four to eight files
costs microseconds, needs no thread, and is exact at the moment a request starts; a watcher
adds a dependency per platform and still needs the stat to be sure.

**Read the files in-process instead of asking git.** Rejected: includes, conditions and
quoting are git's to interpret; asking git once per change keeps one parser.

## Consequences

- A poll costs one `git config` fewer; the first request after any config edit pays it.
- A legacy-key warning is logged once per snapshot, so once per service until the config changes.
- `ger serve --debug-log` shows whether a request read the configuration (`git config --list` in
  its calls).
