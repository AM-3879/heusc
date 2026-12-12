"""Safety layer for HEUSC - kill switch, confirmations, denylist, audit log.

This is the guardrail every action passes through before it is allowed to touch
the machine, the network, or the home. It is intentionally independent of any
one capability so that the shell, the GUI, the phone bridge, and proactivity all
share the same rules.

Four brakes:

1. **Kill switch** - a persisted flag (``kill_switch.flag``). While engaged, no
   action is allowed until it is released. The configured hotkey is reported but
   the flag works even when no hotkey listener is running.
2. **Denylist** - apps the agent may never address (banking, password managers).
3. **Confirmations** - destructive / financial / always-on gates, with a safe
   default: when confirmation is required and there is no interactive terminal,
   the action is *denied* rather than silently approved.
4. **Audit log** - one JSON line per action with a UTC timestamp.

Usage::

    python -m heusc safety status
    python -m heusc safety kill "manual"
    python -m heusc safety resume
    python -m heusc safety audit 20
    python -m heusc safety classify "rm -rf build"
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DATA_DIR = Path.home() / ".local" / "share" / "heusc"
DEFAULT_AUDIT_FILE = DATA_DIR / "audit.log"
DEFAULT_KILL_FILE = DATA_DIR / "kill_switch.flag"

_LOCK = threading.RLock()


# --------------------------------------------------------------------------- #
# Config helpers
# --------------------------------------------------------------------------- #
def _values() -> Dict[str, Any]:
    """Effective settings, never raising (safety must stay usable)."""
    try:
        from .settings import store

        values, _, _ = store.resolve()
        return values
    except Exception:  # noqa: BLE001
        return {}


def audit_enabled() -> bool:
    return bool(_values().get("safety.audit_log", True))


def audit_path() -> Path:
    override = os.environ.get("HEUSC_AUDIT_PATH")
    if override:
        return Path(override).expanduser()
    configured = str(_values().get("safety.audit_path", "") or "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_AUDIT_FILE


def kill_switch_file() -> Path:
    override = os.environ.get("HEUSC_KILL_SWITCH_FILE")
    if override:
        return Path(override).expanduser()
    return DEFAULT_KILL_FILE


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Audit log
# --------------------------------------------------------------------------- #
def record(action: str, detail: str = "", result: str = "", ok: bool = True,
           extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Append one action to the audit log (best effort).

    Returns the entry even when logging is disabled or the write fails, so
    callers can still surface it.
    """
    entry: Dict[str, Any] = {
        "ts": _now(),
        "action": action,
        "detail": detail,
        "result": result,
        "ok": bool(ok),
    }
    if extra:
        entry["extra"] = extra

    if not audit_enabled():
        return entry

    try:
        path = audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:  # never let auditing break the action itself
        logger.error("Could not write audit log: %s", e)

    return entry


def audit(action: str, detail: str = "", result: str = "", ok: bool = True) -> Dict[str, Any]:
    """Alias for :func:`record`."""
    return record(action, detail, result, ok)


def read_audit(limit: int = 20) -> List[Dict[str, Any]]:
    """Return the last ``limit`` audit entries, oldest first."""
    path = audit_path()
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries: List[Dict[str, Any]] = []
    for line in lines[-max(0, int(limit)):]:
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            entries.append({"ts": "", "action": "unparsed", "detail": line})
    return entries


# --------------------------------------------------------------------------- #
# Kill switch
# --------------------------------------------------------------------------- #
def _kill_info() -> Dict[str, Any]:
    path = kill_switch_file()
    if not path.exists():
        return {"engaged": False}
    info: Dict[str, Any] = {"engaged": True, "since": None, "reason": "manual"}
    try:
        raw = path.read_text(encoding="utf-8").strip()
        if raw.startswith("{"):
            data = json.loads(raw)
            info["since"] = data.get("since")
            info["reason"] = data.get("reason", "manual")
        elif raw:
            info["reason"] = raw
    except (OSError, json.JSONDecodeError):
        pass
    return info


def is_engaged() -> bool:
    """True when the kill switch flag is set."""
    return kill_switch_file().exists()


def engage(reason: str = "manual") -> Path:
    """Set the kill switch flag. Idempotent."""
    path = kill_switch_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"since": _now(), "reason": reason}, ensure_ascii=False),
            encoding="utf-8",
        )
        record("kill_switch", reason, "engaged", ok=True)
        logger.warning("Kill switch engaged: %s", reason)
    except OSError as e:
        logger.error("Could not engage kill switch: %s", e)
    return path


def release() -> bool:
    """Clear the kill switch flag. Returns True if it was engaged."""
    path = kill_switch_file()
    existed = path.exists()
    if existed:
        try:
            path.unlink()
            record("kill_switch", "manual", "released", ok=True)
            logger.warning("Kill switch released")
        except OSError as e:
            logger.error("Could not release kill switch: %s", e)
            return False
    return existed


# --------------------------------------------------------------------------- #
# Optional global hotkey (requires the ``keyboard`` package)
# --------------------------------------------------------------------------- #
_hotkey_active = False


def hotkey_available() -> bool:
    """True when the optional ``keyboard`` package is importable."""
    try:
        import keyboard  # type: ignore  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def _hotkey_toggle() -> None:
    engage("hotkey")


def start_hotkey_listener() -> bool:
    """Register the configured kill-switch hotkey, if ``keyboard`` is present."""
    global _hotkey_active
    if _hotkey_active:
        return True
    try:
        import keyboard  # type: ignore
    except Exception:  # noqa: BLE001
        return False

    combo = str(_values().get("safety.kill_switch", "") or "").strip()
    if not combo:
        return False
    try:
        keyboard.add_hotkey(combo, _hotkey_toggle)
        _hotkey_active = True
        logger.info("Kill switch hotkey registered: %s", combo)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not register kill switch hotkey %r: %s", combo, e)
        return False


def stop_hotkey_listener() -> None:
    """Remove the registered hotkey, if any."""
    global _hotkey_active
    try:
        import keyboard  # type: ignore

        for attr in ("remove_all_hotkeys", "unhook_all_hotkeys"):
            fn = getattr(keyboard, attr, None)
            if fn:
                fn()
                break
    except Exception:  # noqa: BLE001
        pass
    _hotkey_active = False


def hotkey_registered() -> bool:
    return _hotkey_active


# --------------------------------------------------------------------------- #
# Risk classification
# --------------------------------------------------------------------------- #
_DESTRUCTIVE = re.compile(
    r"\b(rm|rmdir|del|erase|format|mkfs|fdisk|diskpart|shutdown|reboot|"
    r"uninstall|remove-item|git\s+clean|git\s+reset\s+--hard|chmod\s+-r|"
    r"truncate|overwrite|unlock)\b|>\s*/dev/null|>>",
    re.IGNORECASE,
)
_FINANCIAL = re.compile(
    r"\b(pay|payment|transfer|purchase|buy|checkout|invoice|bank|banking|"
    r"credit\s*card|debit\s*card|crypto|wallet|wire\s+transfer)\b",
    re.IGNORECASE,
)


def denylisted_apps() -> List[str]:
    raw = str(_values().get("safety.app_denylist", "") or "")
    parts = re.split(r"[,;\n]", raw)
    return [p.strip().lower() for p in parts if p.strip()]


def denylist_match(text: str) -> str:
    """Return the denylist term contained in ``text`` (or ``""``)."""
    low = (text or "").lower()
    for term in denylisted_apps():
        if term and term in low:
            return term
    return ""


def classify(text: str) -> List[str]:
    """Return the risk kinds present in ``text`` (denylisted/destructive/financial)."""
    kinds: List[str] = []
    if denylist_match(text):
        kinds.append("denylisted")
    if _DESTRUCTIVE.search(text or ""):
        kinds.append("destructive")
    if _FINANCIAL.search(text or ""):
        kinds.append("financial")
    return kinds


def needs_confirmation(kinds: List[str]) -> bool:
    """Whether the configured gates require a human to approve these kinds."""
    values = _values()
    if not values.get("safety.enabled", True):
        return False
    if values.get("safety.confirm_always", False):
        return True
    if "destructive" in kinds and values.get("safety.confirm_destructive", True):
        return True
    if "financial" in kinds and values.get("safety.confirm_financial", True):
        return True
    return False


def confirm(kinds: List[str], prompt: str, interactive: Optional[bool] = None) -> Tuple[bool, str]:
    """Ask for confirmation. Denies safely when there is no terminal."""
    if interactive is None:
        interactive = bool(getattr(sys.stdin, "isatty", lambda: False)()) and bool(
            getattr(sys.stdout, "isatty", lambda: False)()
        )
    if not interactive:
        return False, f"needs confirmation ({', '.join(kinds)}); run interactively to approve"
    try:
        answer = input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer in ("y", "yes"):
        return True, "confirmed"
    return False, "confirmation declined"


# --------------------------------------------------------------------------- #
# The gate every action goes through
# --------------------------------------------------------------------------- #
def gate(action: str, text: str = "", interactive: Optional[bool] = None) -> Tuple[bool, str]:
    """Decide whether ``action`` is allowed right now.

    Returns ``(allowed, reason)``. Denials are written to the audit log; plain
    approvals are not (the caller records the outcome after it runs).
    """
    values = _values()
    if not values.get("safety.enabled", True):
        return True, "safety disabled"

    if is_engaged():
        info = _kill_info()
        reason = f"kill switch engaged ({info.get('reason', 'manual')})"
        record(action, text, reason, ok=False)
        return False, reason

    term = denylist_match(text)
    if term:
        reason = f"'{term}' is on the denylist"
        record(action, text, reason, ok=False)
        return False, reason

    kinds = classify(text)
    if needs_confirmation(kinds):
        allowed, reason = confirm(kinds, f"Confirm {action} ({', '.join(kinds)}): {text[:120]} [y/N] ",
                                  interactive=interactive)
        record(action, text, reason, ok=allowed)
        return allowed, reason

    return True, "allowed"


# --------------------------------------------------------------------------- #
# CLI commands
# --------------------------------------------------------------------------- #
def status() -> Dict[str, Any]:
    """Return the current safety state as a dict."""
    values = _values()
    info = _kill_info()
    return {
        "enabled": bool(values.get("safety.enabled", True)),
        "engaged": info.get("engaged", False),
        "since": info.get("since"),
        "reason": info.get("reason"),
        "hotkey": values.get("safety.kill_switch", ""),
        "hotkey_available": hotkey_available(),
        "hotkey_registered": hotkey_registered(),
        "audit_log": audit_enabled(),
        "audit_path": str(audit_path()),
        "confirm_destructive": bool(values.get("safety.confirm_destructive", True)),
        "confirm_financial": bool(values.get("safety.confirm_financial", True)),
        "confirm_always": bool(values.get("safety.confirm_always", False)),
        "denylist": denylisted_apps(),
    }


def cmd_safety_status() -> None:
    s = status()
    print("=== Safety Status ===")
    print(f"  Enabled            : {s['enabled']}")
    print(f"  Kill switch        : {'ENGAGED' if s['engaged'] else 'released'}")
    if s["engaged"]:
        print(f"    since            : {s['since']}")
        print(f"    reason           : {s['reason']}")
    print(f"  Hotkey             : {s['hotkey'] or '(none)'}")
    print(f"    listener         : {'registered' if s['hotkey_registered'] else ('available, not started' if s['hotkey_available'] else 'unavailable (pip install keyboard)')}")
    print(f"  Confirm destructive: {s['confirm_destructive']}")
    print(f"  Confirm financial  : {s['confirm_financial']}")
    print(f"  Confirm always     : {s['confirm_always']}")
    print(f"  Denylist           : {', '.join(s['denylist']) or '(empty)'}")
    print(f"  Audit log          : {'on' if s['audit_log'] else 'off'} -> {s['audit_path']}")


def cmd_safety_kill(reason: str = "manual") -> None:
    path = engage(reason or "manual")
    print(f"Kill switch ENGAGED ({reason or 'manual'}).")
    print(f"  flag: {path}")
    print("  All actions are now denied. Release with: python -m heusc safety resume")


def cmd_safety_resume() -> None:
    if release():
        print("Kill switch released. Actions are allowed again.")
    else:
        print("Kill switch was not engaged.")


def cmd_safety_audit(limit: int = 20) -> None:
    entries = read_audit(limit)
    if not entries:
        print(f"(no audit entries at {audit_path()})")
        return
    print(f"Last {len(entries)} audit entries ({audit_path()}):")
    for e in entries:
        mark = "ok " if e.get("ok", True) else "DENY"
        print(f"  {e.get('ts', '?')} | {mark} | {e.get('action', '?')} | "
              f"{str(e.get('detail', ''))[:70]} | {str(e.get('result', ''))[:60]}")


def cmd_safety_classify(text: str) -> None:
    kinds = classify(text)
    print(f"Text: {text!r}")
    print(f"  kinds  : {', '.join(kinds) if kinds else 'none'}")
    print(f"  confirm: {needs_confirmation(kinds)}")
    print(f"  allowed now: {gate('classify', text, interactive=False)[0]}")
