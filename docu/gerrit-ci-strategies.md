# Gerrit CI strategies

`ger log` and `ger show` surface **CI links** when Verified is negative: clickable URLs to
failed build consoles (often Jenkins). Links come from the Gerrit Checks plugin
and/or **change messages** posted by CI bots.

## Built-in behaviour

When no `.ger/ci/registry.py` (or global `~/.config/ger/<host>/ci/registry.py`) matches
`ger.project`, **ger** uses a built-in strategy that:

1. Reads failed **Checks** rows and rewrites their `url` fields to `…/console`.
2. If Checks produce no links, scans change messages for Jenkins **Build Failed**
   and **Build Unstable** lines and emits one console link from the newest of them on the current patch set.
   The link's `verdict` (`CiVerdict`) says which: `failed` or `unstable`. An unstable
   build is a failure like a failed one: its log is fetched and parsed by `ger ci`, and
   as a message-derived pipeline (`ger log -vv`) it has state `FAILED` with verdict
   `unstable`. A custom strategy's `CiLink` without a verdict is `failed`.

Common Jenkins message shapes:

| Pattern | Example (anonymised) |
|---------|----------------------|
| Build failed | `Patch Set 2: Verified-1\n\nBuild Failed \n\nhttps://ci.example.org/…/55/ : FAILURE` |
| Build unstable | `Patch Set 2: Verified-1\n\nBuild Unstable \n\nhttps://ci.example.org/…/56/ : UNSTABLE` |
| Build started | `Patch Set 1:\n\nBuild Started https://ci.example.org/job/Widget/12/` |
| No builds | `Patch Set 4:\n\nNo Builds Executed` |

**Checks win over messages.** When any link has `source: "checks"`, message-derived
links are dropped. This applies to built-in and custom strategies alike.

**Lazy messages.** Change messages are fetched from Gerrit only when a strategy
actually reads the `messages` argument. The built-in strategy checks `checks`
first; if they already yield a link, `get_messages` is never called. Custom
strategies that follow the same shape get this for free. Do not call
`list(messages)` speculatively before checking whether `checks` already answered.

---

## When you need a registry

| Situation | What to do |
|-----------|------------|
| Standard Jenkins + Gerrit Checks | **Nothing** |
| Custom URL shape or non-Jenkins CI | Add `.ger/ci/registry.py` (see below) |

Registry paths and tier resolution: [Configuration.md](Configuration.md#extension-scripts-ger-and-configger).
Use `STRATEGIES` keyed by exact `ger.project`. For prefix matching across many
repos, `get_strategy(project)` is also supported (one factory, same signature).

Copy [`example/hooks/ci/`](../example/hooks/ci/) only when you need customization —
the example rewrites console URLs to test reports and registers a sample
**CI content provider**.

---

## Extension template

```python
from gerrit_workflow_tools.core.ci.links import CiLink
from gerrit_workflow_tools.core.ci.strategy import default_extract_ci_links

def extract_ci_links(*, project, checks, messages):
    links = default_extract_ci_links(project=project, checks=checks, messages=messages)
    # optional: rewrite URLs, add project-specific fallbacks, etc.
    return links

STRATEGIES = {"mygroup/myrepo": extract_ci_links}
```

**Contract:**

- Implement `extract_ci_links(*, project, checks, messages) -> list[CiLink]`.
- Set `source` to `"checks"` or `"message"` on each row.
- Return all candidates; **ger** keeps checks-sourced links when any exist.
- Start from `default_extract_ci_links` unless you fully replace parsing.

---

## Advanced: non-Jenkins or custom parsers

For bots that do not match the built-in Jenkins patterns, implement
`extract_ci_links` directly. Change messages are dicts from Gerrit's
`changes/…/messages` API (`message`, `tag`, `date`, `_revision_number`, …).

Parsing helpers in `gerrit_workflow_tools.core.ci.build_messages`:

- `parse_change_message(msg)` — classify a message (`build_failed`, `build_unstable`, `build_started`, `no_builds`, …) and extract `build_url`.
- `jenkins_job_url_to_console(url)` — idempotent Jenkins console rewrite.
- `ci_links_from_failed_checks(checks)` / `ci_links_from_build_failed_messages(messages)` — composable pieces used by `default_extract_ci_links`. A custom strategy is called without the current patch set number, so `default_extract_ci_links` there takes the newest Build Failed / Build Unstable message of any patch set.

Match your bot's format with regex or structured `tag` values, then map to the
pipeline URL your team uses. The registry runs only for matching
`ger.project` keys.

---

## CI content providers

**CI links** stop at the URL. [`ger ci`](spec/commands/ci.md) and `ger show --ci` go one hop
further: a **CI content provider** fetches what the link points at and extracts **CI findings**
(design: [spec/ci-content.md](spec/ci-content.md)). Providers are matched by URL host/pattern,
not by `ger.project`, so they live beside link strategies in the same `registry.py`:

```python
from gerrit_workflow_tools.core.ci.content import CiFetched
from gerrit_workflow_tools.core.ci.findings import find_ci_findings

class BuildsProvider:
    id = "builds"

    def matches(self, url):
        return url.startswith("https://builds.example.org/")

    def cache_key(self, url):
        return url.split("?")[0]

    def fetch(self, link, ctx):
        # ctx.credential is ger.ciCredential.<host>; build your own auth header from it.
        log = ctx.http.get_text(link.url + "/log.txt")
        return CiFetched(
            url=link.url,
            findings=find_ci_findings(log.text),  # the built-in ordered finders
            body=log.text,
            cache_verdict="body",  # only when the content can never change
            truncated=log.truncated,
        )

CONTENT_PROVIDERS = [BuildsProvider()]
```

**Contract:**

- `matches(url)` decides; the first matching provider wins. Registry providers (local tier,
  then global) come before the built-in Jenkins provider.
- `cache_verdict` is `"none"` (do not reuse), `"findings"`, or `"body"`. Say `"none"` for
  anything still running or for a floating URL ("latest build"); **ger** decides how much of an
  allowed result it can afford to keep.
- Raise on failure; **ger** records the message on that link (`ger ci` exits non-zero,
  `ger show --ci` keeps going).

Jenkins needs nothing: the built-in provider handles any `…/job/<name>/<n>/…` URL. Set
`ger.ciCredential.<host>` to `user:apitoken` when the console needs a login.

A full copyable registry (link rewrite + this provider shape) lives in
[`example/hooks/ci/`](../example/hooks/ci/).

---

## See also

- [Configuration.md](Configuration.md) — registry paths and resolution order
- [`example/hooks/ci/`](../example/hooks/ci/) — copyable CI strategy + content provider
- [spec/commands/log.md](spec/commands/log.md) — `ci_links` JSON field
- [spec/ci-content.md](spec/ci-content.md) — fetch/parse behind CI links
