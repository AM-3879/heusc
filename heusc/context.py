"""Working context - what the user is looking at and what was just asked.

The pane is the *visible* document. The context is the stack behind it: the
active target, a short MRU list of what was opened before, and the last goal.
That is what makes "summarize it", "and section 7?", or "what does it say about
pets" resolve without the user naming anything twice.

Persisted to ``context.json`` so the thread survives a restart. Callers push to
it through :func:`set_active` (the apps layer does this on every open) and read
it through :func:`active`, :func:`describe`, or :func:`resolve_target`.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_RECENT = 8
TEXT_LIMIT = 400

# Words that point at whatever is already open rather than naming a new target.
_REFERENCE_RE = re.compile(
    r"^(?:"
    r"it|that|this|them|those|these"
    r"|the (?:document|doc|file|page|thing|article|pdf|text)"
    r"|(?:this|that|the above) (?:document|doc|file|page|article)"
    r")(?:'s)?$",
    re.IGNORECASE,
)


def context_path() -> Path:
    override = os.environ.get("HEUSC_CONTEXT_PATH")
    if override:
        return Path(override).expanduser()
    try:
        from .safety import DATA_DIR

        return DATA_DIR / "context.json"
    except Exception:  # noqa: BLE001
        return Path.home() / ".local" / "share" / "heusc" / "context.json"


def _empty() -> Dict[str, Any]:
    return {"active": None, "recent": [], "last_goal": "", "updated": 0.0}


def load() -> Dict[str, Any]:
    path = context_path()
    if not path.exists():
        return _empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    out = _empty()
    out.update({k: v for k, v in data.items() if k in out})
    if not isinstance(out["recent"], list):
        out["recent"] = []
    return out


def _save(state: Dict[str, Any]) -> None:
    state["updated"] = time.time()
    path = context_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        logger.warning("Could not persist context: %s", e)


def _summary(pane: Dict[str, Any], source: str = "") -> Dict[str, Any]:
    return {
        "app": pane.get("app", ""),
        "title": pane.get("title", ""),
        "source": source or pane.get("source", ""),
        "meta": pane.get("meta", ""),
        "ts": time.strftime("%H:%M"),
    }


def set_active(pane: Dict[str, Any], source: str = "") -> Dict[str, Any]:
    """Make ``pane`` the active target and push it onto the MRU list."""
    state = load()
    entry = _summary(pane, source)
    if not entry["source"]:
        entry["source"] = entry["title"]
    recent = [r for r in state.get("recent", []) if r.get("source") != entry["source"]]
    recent.insert(0, entry)
    state["active"] = entry
    state["recent"] = recent[:MAX_RECENT]
    _save(state)
    return entry


def clear_active() -> None:
    """The pane closed: nothing is active, but the MRU list stays."""
    state = load()
    state["active"] = None
    _save(state)


def active() -> Optional[Dict[str, Any]]:
    return load().get("active") or None


def current() -> Optional[Dict[str, Any]]:
    """The active target, or the most recent one if the pane is closed."""
    state = load()
    return state.get("active") or (state.get("recent") or [None])[0]


def recent() -> List[Dict[str, Any]]:
    return list(load().get("recent") or [])


def note_goal(goal: str) -> None:
    goal = (goal or "").strip()
    if not goal:
        return
    state = load()
    state["last_goal"] = goal[:TEXT_LIMIT]
    _save(state)


def is_reference(target: str) -> bool:
    """True when ``target`` means "the thing that is already open"."""
    t = (target or "").strip().strip("\"'").strip()
    return bool(t) and bool(_REFERENCE_RE.match(t))


def resolve_target(target: str) -> Optional[str]:
    """Map a reference to the active (or last) source."""
    if not is_reference(target):
        return None
    entry = current()
    return entry.get("source") if entry else None


def describe(max_recent: int = 3) -> str:
    """Compact context block for a model prompt (never raises)."""
    state = load()
    if not state.get("active") and not state.get("recent") and not state.get("last_goal"):
        return ""
    lines: List[str] = []
    current = state.get("active")
    if current:
        meta = f" ({current['meta']})" if current.get("meta") else ""
        lines.append(f"Active pane: {current.get('app')} - {current.get('title')}{meta}")
        if current.get("source"):
            lines.append(f"Source: {current['source']}")
    elif state.get("recent"):
        last = state["recent"][0]
        lines.append(
            f"Active pane: none (last opened: {last.get('title')} - {last.get('source')})"
        )
    else:
        lines.append("Active pane: none")

    others = [r for r in state.get("recent", []) if not current or r.get("source") != current.get("source")]
    if others:
        lines.append(
            "Recently opened: "
            + "; ".join(f"{r.get('title')} ({r.get('app')})" for r in others[:max_recent])
        )
    if state.get("last_goal"):
        lines.append(f"Last request: {state['last_goal']}")
    return "\n".join(lines)
