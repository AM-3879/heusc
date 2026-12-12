"""Pane layout - one or two panes, and which one has focus.

The shell used to have a single pane. An AI-first layout needs at least two:
a document and a page side by side, the plan next to the source. This module
owns that state (and the migration from the old single-pane file), so the apps
layer can stay about *what* to show and this about *where*.

State file: ``~/.local/share/heusc/pane.json`` (``HEUSC_PANE_PATH`` overrides).

    {"focus": 1, "panes": [ {...}, {...} ]}

``focus`` is a 0-based index. Opening without ``beside`` replaces the focused
pane; opening beside adds one (or replaces the other when full), and focuses it.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_PANES = 2


def path() -> Path:
    override = os.environ.get("HEUSC_PANE_PATH")
    if override:
        return Path(override).expanduser()
    try:
        from .safety import DATA_DIR

        return DATA_DIR / "pane.json"
    except Exception:  # noqa: BLE001
        return Path.home() / ".local" / "share" / "heusc" / "pane.json"


def _empty() -> Dict[str, Any]:
    return {"panes": [], "focus": 0}


def load() -> Dict[str, Any]:
    file = path()
    if not file.exists():
        return _empty()
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()

    # Legacy single-pane file: {app,title,source,text,...}
    if "panes" not in data:
        if data.get("title"):
            return {"panes": [data], "focus": 0}
        return _empty()

    panes = data.get("panes")
    if not isinstance(panes, list):
        return _empty()
    clean = [p for p in panes if isinstance(p, dict) and p.get("title")][:MAX_PANES]
    focus = data.get("focus", 0)
    try:
        focus = int(focus)
    except (TypeError, ValueError):
        focus = 0
    if not 0 <= focus < len(clean):
        focus = 0
    return {"panes": clean, "focus": focus}


def save(state: Dict[str, Any]) -> None:
    file = path()
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        logger.warning("Could not persist panes: %s", e)


def all_panes() -> List[Dict[str, Any]]:
    return load()["panes"]


def focused() -> Optional[Dict[str, Any]]:
    state = load()
    panes = state["panes"]
    if not panes:
        return None
    return panes[state["focus"]]


def count() -> int:
    return len(load()["panes"])


def open_pane(pane: Dict[str, Any], beside: bool = False) -> Dict[str, Any]:
    """Show ``pane``, replacing the focused slot or opening beside it."""
    state = load()
    panes = state["panes"]
    focus = state["focus"]

    if beside and panes:
        if len(panes) < MAX_PANES:
            # Insert next to the focused pane so the new one is on the right.
            insert_at = min(focus + 1, len(panes))
            panes.insert(insert_at, pane)
            focus = insert_at
        else:
            other = 1 - focus if len(panes) == 2 else 0
            panes[other] = pane
            focus = other
    elif panes:
        panes[focus] = pane
    else:
        panes = [pane]
        focus = 0

    state["panes"] = panes[:MAX_PANES]
    state["focus"] = max(0, min(focus, len(state["panes"]) - 1))
    save(state)
    return pane


def focus(index: int) -> Optional[Dict[str, Any]]:
    """Focus the ``index``-th pane (1-based). Returns it, or ``None``."""
    state = load()
    panes = state["panes"]
    if not 1 <= index <= len(panes):
        return None
    state["focus"] = index - 1
    save(state)
    return panes[index - 1]


def close(index: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Close one pane (1-based) or the focused one. Returns the new focus."""
    state = load()
    panes = state["panes"]
    if not panes:
        clear()
        return None
    position = (index - 1) if index else state["focus"]
    if not 0 <= position < len(panes):
        position = state["focus"]
    panes.pop(position)
    if not panes:
        clear()
        return None
    state["focus"] = max(0, min(position, len(panes) - 1))
    save(state)
    return panes[state["focus"]]


def clear() -> None:
    try:
        path().unlink()
    except FileNotFoundError:
        pass
    except OSError as e:
        logger.warning("Could not clear panes: %s", e)
