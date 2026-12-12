"""Ephemeral UI requests raised by the agent.

Some actions do not change the machine - they change what the intent surface
shows. The agent runs in the same process as the web UI, so it can leave a
small, one-shot request here and the next redirect picks it up.

Keep this module dependency-free: it sits below both :mod:`heusc.shell` and
:mod:`heusc.brain` and must never import either of them.
"""
from __future__ import annotations

import threading

_lock = threading.Lock()
_manual = False


def request_manual() -> None:
    """Ask the next web render to open the manual control panel."""
    global _manual
    with _lock:
        _manual = True


def consume_manual() -> bool:
    """Return and clear the pending manual-panel request (one-shot)."""
    global _manual
    with _lock:
        pending = _manual
        _manual = False
        return pending
