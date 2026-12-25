"""Package diagnostic logging for ``--debug-log``: one stderr handler and the call trace."""

from __future__ import annotations

import logging
import sys

from gerrit_workflow_tools.core.call_trace import set_call_trace_enabled


_LOG = logging.getLogger("gerrit_workflow_tools")
_CONFIGURED = False


class _Formatter(logging.Formatter):
    """Diagnostics carry level and logger; a notice for the user (``extra={"notice": True}``) is one plain line."""

    def format(self, record: logging.LogRecord) -> str:
        if getattr(record, "notice", False):
            return f"warning: {record.getMessage()}"
        return super().format(record)


def configure_logging(enabled: bool) -> None:
    """Log the package's diagnostics to stderr at DEBUG when *enabled* (git subprocesses, outcomes,
    resolved refs/URLs, HTTP URLs/summaries, and the call trace with each response's size); else
    only warnings."""
    global _CONFIGURED
    set_call_trace_enabled(enabled)
    _LOG.setLevel(logging.DEBUG if enabled else logging.WARNING)
    if not _CONFIGURED:
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(_Formatter("%(levelname)s: %(name)s: %(message)s"))
        _LOG.addHandler(h)
        _LOG.propagate = False
        _CONFIGURED = True
