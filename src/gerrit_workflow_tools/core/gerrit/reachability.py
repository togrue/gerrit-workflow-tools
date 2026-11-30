"""Whether Gerrit answered when it was last asked: the clients that share a :class:`Reachability` do
not each wait for a host that just did not answer.

A CLI run has one client and one reachability for its length: after one failure the rest of the
run fails at once (``HttpGerritRest``). ``ger serve`` shares one across its requests, so a Gerrit
that is down costs the connect timeout once, not once per request, and asks the host in the
background, over HTTP as every request goes, until it answers again (``server/gerrit_watch.py``).
It remembers a failure, never an answer: nothing Gerrit said is served from it.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from urllib.error import HTTPError
from urllib.parse import urlsplit

from gerrit_workflow_tools.core.gerrit.rest import GerritUnavailableError
from gerrit_workflow_tools.core.http_connect import CONNECT_TIMEOUT, urlopen


class Reachability:
    """The last failure to reach a Gerrit, until it answers again; thread-safe.

    Kept for one web base: a failure of another host (the configuration changed) replaces it,
    and a host it is not about is not down. *on_down* runs (outside the lock) with the web base
    when a reachable Gerrit becomes one that did not answer.
    """

    def __init__(self, on_down: Callable[[str], None] = lambda _web_base: None) -> None:
        self._lock = threading.Lock()
        self._down: tuple[str, GerritUnavailableError] | None = None
        self._on_down = on_down

    def down(self, web_base: str) -> GerritUnavailableError | None:
        """Why the Gerrit at *web_base* could not be reached, while it has not answered since; else ``None``."""
        with self._lock:
            return self._down[1] if self._down is not None and self._down[0] == web_base else None

    def failed(self, web_base: str, error: GerritUnavailableError) -> None:
        """The Gerrit at *web_base* could not be reached: *error* says why. A request now fails at once with it."""
        with self._lock:
            was_up = self._down is None or self._down[0] != web_base
            self._down = (web_base, error)
        if was_up:
            self._on_down(web_base)

    def answered(self) -> bool:
        """Gerrit answered (or is to be asked again): forget the failure. Whether there was one."""
        with self._lock:
            was_down, self._down = self._down is not None, None
        return was_down


PROBE_PATH = "config/server/version"
"""What the probe asks for: Gerrit's version, which needs no account (no ``/a/``, no credentials)."""


def answers(web_base: str, *, timeout: float = CONNECT_TIMEOUT) -> bool:
    """Whether the Gerrit at *web_base* answers HTTP again, asked the way every REST request is.

    Through the same opener (:func:`urlopen`), so a proxy the requests go through is the one the
    probe goes through too. Any HTTP answer counts, an error status as well: Gerrit is there to
    say it. Nothing is sent but the path, credentials least of all.
    """
    if not urlsplit(web_base).hostname:
        return False
    try:
        with urlopen(f"{web_base.rstrip('/')}/{PROBE_PATH}", timeout=timeout):
            return True
    except HTTPError:
        return True
    except (OSError, ValueError):  # URLError is an OSError: refused, unknown host, no answer
        return False
