# `ger serve` remembers a Gerrit that did not answer, until it answers again

A run that finds Gerrit unreachable fails every later request of the run at once: one wait for
the connect timeout, not one per request. `ger serve` opens a run per request, so it paid that
wait on every request, and requests are serialised: with Gerrit down, a reword queued behind one
refresh waited 40 s for an answer that needs only git, and the extension looked stuck.

## Decision

`ger serve`'s requests share one `Reachability` (`core/gerrit/reachability.py`), held by
`GerritWatch` (`server/gerrit_watch.py`). Once a request could not reach Gerrit (refused, unknown
host, no answer), every later request fails at once with that reason, and answers what it can
without Gerrit, as it would have after the wait. A background thread asks Gerrit for its version
(`/config/server/version`, no credentials) every 15 s, through the same opener as every REST
request, so through the same proxy; when any HTTP answer comes back the failure is forgotten and the activity sequence goes
up, so clients look again. `refresh=1` (the user asked) forgets it too. Rejected credentials are
not remembered.

This is the kind of memo [ADR-0014](0014-memos-live-on-the-run.md) allows: it is checked and
renewed by the probe, it says when it is stale (as soon as Gerrit answers HTTP again), and it
holds a failure, never an answer, so it is no trust window either
([ADR-0001](0001-offline-is-a-trust-window-not-a-gerritrest.md)): nothing Gerrit said is served
from it, and nothing is served as current that is not.

## Consequences

The first request after Gerrit went away still waits for the connect timeout; only the ones after
it are spared. A Gerrit that came back is noticed within the probe interval, not at the next poll.
A probe that went straight to the host (a TCP connection) was the first design; it was dropped
because behind an HTTP proxy the host may not be reachable directly at all, and Gerrit would have
stayed "unreachable" until a manual refresh.
