# Smaller view fixes

| | |
|--|--|
| **Status** | Partial, see each section |
| **Today** | [vscode/README.md](../../../vscode/README.md) |

## Reviewers at a glance (130)

Today the review vote's tooltip names the reviewers, and a pushed change with nobody to review
it shows a *person +* icon where the review vote goes. Reviewers should be visible per change
in *Local stack* and the Change view without a hover, and "no reviewers" stand out. How it looks
(names, initials, a count) is open; rows already carry too much (70,
[views-one-model.md](views-one-model.md)).

## Collapsed views remembered (129)

Sections and chains inside *Review chains* stay as you left them. The views themselves (their
headers in the Gerrit container) do not: find out why VS Code does not keep it (the extension
revealing or focusing views on activation or refresh is the likely cause), and stop expanding
views it did not expand before.

## CI: manual reload and parsed logs (136)

Unstable builds count as failures and their logs are read (`CiVerdict` in `core/ci/links.py`).
Left:

- **Manual reload** of the CI results in the Change view, past any cache, not only through the
  general refresh.
- **The parsed logs shown or linked**, so what the parser found and what is missing is one click
  away and the layout stays the same.

Needs from core: a refresh of CI content that bypasses its cache, served.

## The bell rings only for others (owner, 2026-12-12)

The status bar's activity bell (`vscode/src/statusBar.ts`) counts a chain as new after the
user's own push. The user's own actions (push, reply, vote) never ring it; only someone else's
activity does.

Needs from core: whether an update to a change came from the user, served with the activity.
