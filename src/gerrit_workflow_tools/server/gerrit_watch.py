"""``ger serve``'s watch on a Gerrit that did not answer.

Its requests share one :class:`Reachability`: once Gerrit could not be reached, every request
fails at once with that reason, so local work (a reword, a reorder, the stack itself) is not kept
waiting for the connect timeout again and again. Meanwhile a thread asks Gerrit every
:data:`PROBE_SECONDS` (:func:`answers`); when it answers HTTP again the failure is forgotten and the
**activity sequence** goes up, so a client looks again and finds Gerrit back. A request with
``refresh=1`` (the user asked) forgets the failure too, and asks Gerrit itself.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from gerrit_workflow_tools.core.gerrit.reachability import Reachability, answers
from gerrit_workflow_tools.server.activity import Activity


PROBE_SECONDS = 15.0
"""Seconds between two questions to a Gerrit that is down; each waits at most ``CONNECT_TIMEOUT``."""


class GerritWatch:
    """The :class:`Reachability` ``ger serve``'s requests share, and the thread that sees Gerrit come back."""

    def __init__(
        self,
        activity: Activity,
        *,
        probe: Callable[[str], bool] = answers,
        interval: float = PROBE_SECONDS,
    ) -> None:
        self.reachability = Reachability(on_down=self._watch)
        self._activity = activity
        self._probe = probe
        self._interval = interval
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._web_base: str | None = None

    def _watch(self, web_base: str) -> None:
        # One thread, started the first time Gerrit is down and idle while it is not.
        with self._lock:
            self._web_base = web_base
            if self._thread is None and not self._stopped.is_set():
                self._thread = threading.Thread(target=self._run, name="ger-serve-gerrit-watch", daemon=True)
                self._thread.start()

    def _run(self) -> None:
        while not self._stopped.wait(self._interval):
            with self._lock:
                web_base = self._web_base
            down = web_base is not None and self.reachability.down(web_base) is not None
            # Answered by the probe, and not forgotten meanwhile by a refresh, whose answer is the news then.
            if down and self._probe(web_base or "") and self.reachability.answered():
                self._activity.bump()

    def retry(self) -> None:
        """The user asked for Gerrit's answer: ask it again rather than repeat the last failure."""
        self.reachability.answered()

    def stop(self) -> None:
        """The service stops: no more probes."""
        self._stopped.set()
