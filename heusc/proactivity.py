"""Proactivity layer for HEUSC - triggers and routines.

This is the layer that lets HEUSC act without being asked. It evaluates a set
of user-defined triggers and runs their actions when conditions are met:

- **cron**       time-based schedules (standard 5-field cron expressions)
- **threshold**  system metrics crossing a limit (disk usage, VPN state)
- **notification** event-driven rules, evaluated when a named event is seen
- **geofence**   location-driven rules, evaluated when a location is reported
- **anomaly**    reserved for pattern-based rules

The scheduler runs a background thread that ticks every
``check_interval_seconds`` and evaluates cron + threshold triggers. Notification
and geofence triggers are event-driven and are evaluated by whoever observes
the event (e.g. the phone companion or a webhook) via the ``evaluate_*``
helpers.

Cron semantics: all five fields must match. Fields support ``*``, ``*/step``,
``a-b``, ``a,b,c`` and ``a/step``. Day-of-week uses ``0`` = Sunday.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
CONFIG_DIR = Path.home() / ".local" / "share" / "heusc"
PROACTIVITY_CONFIG_FILE = CONFIG_DIR / "proactivity_config.json"
NOTIFICATIONS_LOG = CONFIG_DIR / "notifications.log"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_PROACTIVITY_CONFIG: Dict[str, Any] = {
    "cron_triggers": [],
    "notification_triggers": [],
    "geofence_triggers": [],
    "threshold_triggers": [],
    "anomaly_triggers": [],
    "global_enabled": True,
    "check_interval_seconds": 30,
}

# Runtime state (not persisted)
_last_fired: Dict[str, str] = {}        # cron dedup: key -> "YYYY-MM-DD HH:MM"
_last_threshold: Dict[str, float] = {}  # threshold cooldown: key -> epoch seconds
_thread: Optional[threading.Thread] = None
_stop_event = threading.Event()


def _default_config() -> Dict[str, Any]:
    """Deep copy of the defaults (avoids shared mutable trigger lists)."""
    return copy.deepcopy(DEFAULT_PROACTIVITY_CONFIG)


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #
def _load_proactivity_config() -> Dict[str, Any]:
    """Load config from disk, filling any missing keys with defaults."""
    if PROACTIVITY_CONFIG_FILE.exists():
        try:
            with open(PROACTIVITY_CONFIG_FILE, "r", encoding="utf-8") as f:
                config = json.load(f)
            defaults = _default_config()
            for key, default in defaults.items():
                config.setdefault(key, default)
            return config
        except (json.JSONDecodeError, OSError) as e:
            logger.error("Failed to read proactivity config: %s", e)
    return _default_config()


def _save_proactivity_config(config: Dict[str, Any]) -> None:
    """Persist config atomically."""
    tmp = PROACTIVITY_CONFIG_FILE.with_suffix(".json.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        os.replace(tmp, PROACTIVITY_CONFIG_FILE)
    except OSError as e:
        logger.error("Failed to save proactivity config: %s", e)


def get_proactivity_config() -> Dict[str, Any]:
    """Return the current proactivity configuration."""
    return _load_proactivity_config()


def set_proactivity_config(config: Dict[str, Any]) -> None:
    """Persist the given configuration (missing keys filled with defaults)."""
    merged = _default_config()
    merged.update(config)
    _save_proactivity_config(merged)


# --------------------------------------------------------------------------- #
# Cron matching
# --------------------------------------------------------------------------- #
def _cron_part_matches(part: str, value: int, lo: int, hi: int) -> bool:
    if not part:
        return False

    step = 1
    base = part
    if "/" in part:
        base, _, step_str = part.partition("/")
        try:
            step = int(step_str)
        except ValueError:
            return False
        if step <= 0:
            return False

    if base in ("", "*"):
        start, end = lo, hi
    elif "-" in base:
        a, _, b = base.partition("-")
        try:
            start, end = int(a), int(b)
        except ValueError:
            return False
    else:
        try:
            start = int(base)
        except ValueError:
            return False
        end = hi if step != 1 else start

    if value < start or value > end:
        return False
    return (value - start) % step == 0


def _cron_field_matches(field: str, value: int, lo: int, hi: int) -> bool:
    field = field.strip()
    if field in ("", "*"):
        return True
    return any(_cron_part_matches(p.strip(), value, lo, hi) for p in field.split(","))


def cron_matches(expression: str, when: Optional[datetime] = None) -> bool:
    """Return True if ``expression`` matches ``when`` (default: now)."""
    when = when or datetime.now()
    parts = expression.split()
    if len(parts) != 5:
        return False
    minute, hour, dom, month, dow = parts
    cron_dow = (when.weekday() + 1) % 7  # Python Monday=0 .. Sunday=6 -> cron Sunday=0
    return (
        _cron_field_matches(minute, when.minute, 0, 59)
        and _cron_field_matches(hour, when.hour, 0, 23)
        and _cron_field_matches(dom, when.day, 1, 31)
        and _cron_field_matches(month, when.month, 1, 12)
        and _cron_field_matches(dow, cron_dow, 0, 6)
    )


def _trigger_key(trigger: Dict[str, Any], index: int, kind: str) -> str:
    tid = trigger.get("id")
    if tid:
        return f"{kind}:{tid}"
    return f"{kind}:{index}:{json.dumps(trigger, sort_keys=True, default=str)}"


# --------------------------------------------------------------------------- #
# Trigger evaluation
# --------------------------------------------------------------------------- #
def evaluate_cron_triggers(config: Dict[str, Any], when: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Return cron triggers that match ``when`` and haven't fired this minute."""
    when = when or datetime.now()
    stamp = when.strftime("%Y-%m-%d %H:%M")
    fired: List[Dict[str, Any]] = []

    for index, trigger in enumerate(config.get("cron_triggers", [])):
        expression = trigger.get("expression", "")
        if not expression or not cron_matches(expression, when):
            continue
        key = _trigger_key(trigger, index, "cron")
        if _last_fired.get(key) == stamp:
            continue  # already fired this minute (ticks can be faster than 1 min)
        _last_fired[key] = stamp
        fired.append(trigger)

    return fired


def _disk_usage_pct() -> Optional[float]:
    """Used-disk percentage for the home filesystem (cross-platform)."""
    try:
        anchor = Path.home().anchor or os.sep
        usage = shutil.disk_usage(anchor)
        if usage.total <= 0:
            return None
        return usage.used / usage.total * 100.0
    except OSError as e:
        logger.debug("disk usage check failed: %s", e)
        return None


def _vpn_state() -> str:
    try:
        from .home import vpn_status

        status = vpn_status()
        if isinstance(status, dict):
            return str(status.get("status", "unknown"))
    except Exception as e:  # noqa: BLE001
        logger.debug("vpn status check failed: %s", e)
    return "unknown"


def _threshold_allowed(trigger: Dict[str, Any], index: int) -> bool:
    """Enforce a per-trigger cooldown so thresholds don't fire every tick."""
    key = _trigger_key(trigger, index, "threshold")
    cooldown = float(trigger.get("cooldown_seconds", 3600))
    now = time.time()
    if now - _last_threshold.get(key, 0.0) < cooldown:
        return False
    _last_threshold[key] = now
    return True


def evaluate_threshold_triggers(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return threshold triggers whose metric currently exceeds its limit."""
    fired: List[Dict[str, Any]] = []

    for index, trigger in enumerate(config.get("threshold_triggers", [])):
        metric = trigger.get("metric")
        matched = False

        if metric == "disk_usage":
            pct = _disk_usage_pct()
            matched = pct is not None and pct >= float(trigger.get("limit", 90))
        elif metric == "vpn_status":
            matched = _vpn_state() == str(trigger.get("status", "connected"))

        if matched and _threshold_allowed(trigger, index):
            fired.append(trigger)

    return fired


def evaluate_notification_triggers(
    config: Dict[str, Any], event: str, event_data: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """Return notification triggers matching ``event`` (and any conditions)."""
    event_data = event_data or {}
    blob = str(event_data)
    fired: List[Dict[str, Any]] = []

    for trigger in config.get("notification_triggers", []):
        if trigger.get("event") != event:
            continue
        conditions = trigger.get("conditions", [])
        if not conditions or any(str(c).lower() in blob.lower() for c in conditions):
            fired.append(trigger)

    return fired


def evaluate_geofence_triggers(config: Dict[str, Any], location: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return geofence triggers matching the reported ``location``.

    ``location`` is expected to carry a ``zone`` name (e.g. ``"home"``). If it
    only carries coordinates, ``zone`` is absent and nothing matches - the
    caller is responsible for resolving coordinates to zones.
    """
    zone = (location or {}).get("zone")
    if not zone:
        return []
    return [t for t in config.get("geofence_triggers", []) if t.get("location_zone") == zone]


# --------------------------------------------------------------------------- #
# Action execution
# --------------------------------------------------------------------------- #
def _notify(message: str, title: Optional[str] = None) -> bool:
    """Record a proactive notification (log + append to notifications.log)."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} | {title + ': ' if title else ''}{message}"
    try:
        with open(NOTIFICATIONS_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as e:
        logger.error("Failed to write notification log: %s", e)
    logger.info("Proactive notification: %s", line)
    return True


def execute_action(action: Dict[str, Any]) -> bool:
    """Execute a single action dict. Returns True on success."""
    action_type = action.get("type", "")

    from . import safety

    if safety.is_engaged():
        safety.audit("proactivity", action_type, "blocked: kill switch engaged", ok=False)
        logger.warning("Proactive action %r skipped: kill switch engaged", action_type)
        return False

    if action_type in ("notify", "notification"):
        return _notify(action.get("message", "HEUSC alert"), action.get("title"))

    if action_type in ("home_lights_on", "home_lights_off"):
        from . import home

        entity_id = action.get("entity_id", "")
        turn = home.turn_on_light if action_type == "home_lights_on" else home.turn_off_light
        if entity_id:
            return turn(entity_id)
        lights = home.get_ha_config().get("entities", {}).get("lights", [])
        results = [turn(eid) for eid in lights]
        return bool(results) and all(results)

    if action_type in ("home_lock_door", "home_unlock_door"):
        from . import home

        entity_id = action.get("entity_id", "")
        if not entity_id:
            locks = home.get_ha_config().get("entities", {}).get("locks", [])
            entity_id = locks[0] if locks else ""
        if not entity_id:
            return False
        fn = home.lock_door if action_type == "home_lock_door" else home.unlock_door
        return fn(entity_id)

    if action_type == "network_vpn_toggle":
        from .home import cmd_vpn_toggle

        cmd_vpn_toggle()
        return True

    if action_type == "exec_shell":
        command = action.get("command", "")
        if not command:
            return False
        # Route through the perception action layer so the shell allowlist,
        # safety gate and audit log all apply here too.
        from .perception import take_action

        output = take_action(f"shell {command}", {})
        return "returncode: 0" in output and "denied" not in output.lower()

    logger.warning("Unknown action type: %r", action_type)
    return False


# --------------------------------------------------------------------------- #
# Main loop + scheduler
# --------------------------------------------------------------------------- #
def _run_triggers(fired: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Execute the actions of every fired trigger and describe the results."""
    results: List[Dict[str, Any]] = []
    for trigger in fired:
        label = (
            trigger.get("id")
            or trigger.get("expression")
            or trigger.get("event")
            or trigger.get("location_zone")
            or trigger.get("metric")
        )
        for action in trigger.get("actions", []):
            ok = execute_action(action)
            results.append({"trigger": label, "action": action, "ok": ok})
            logger.info("Proactive action %s: %s", "ok" if ok else "FAILED", action)
    return results


def handle_event(event: str, event_data: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Evaluate notification triggers for ``event`` and run their actions.

    Event sources (e.g. the phone companion) call this when a named event
    arrives. Respects the global enable switch.
    """
    config = get_proactivity_config()
    if not config.get("global_enabled", True):
        return []
    fired = evaluate_notification_triggers(config, event, event_data or {})
    return _run_triggers(fired)


def handle_geofence(location: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Evaluate geofence triggers for a reported location and run actions."""
    config = get_proactivity_config()
    if not config.get("global_enabled", True):
        return []
    fired = evaluate_geofence_triggers(config, location or {})
    return _run_triggers(fired)


def proactivity_loop(when: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Evaluate all periodic triggers once and run their actions.

    Returns a list of ``{"trigger", "action", "ok"}`` records describing each
    action attempted (useful for tests and ``run-once``).
    """
    config = get_proactivity_config()
    if not config.get("global_enabled", True):
        return []

    fired = evaluate_cron_triggers(config, when) + evaluate_threshold_triggers(config)
    return _run_triggers(fired)


def proactivity_start() -> None:
    """Start the background scheduler thread (idempotent)."""
    global _thread
    if _thread is not None and _thread.is_alive():
        logger.info("Proactivity scheduler already running")
        return

    _stop_event.clear()
    interval = max(5, int(get_proactivity_config().get("check_interval_seconds", 30)))

    def _run() -> None:
        logger.info("Proactivity scheduler started (interval %ss)", interval)
        while not _stop_event.is_set():
            try:
                proactivity_loop()
            except Exception as e:  # noqa: BLE001 - keep the scheduler alive
                logger.error("Proactivity loop error: %s", e)
            if _stop_event.wait(interval):
                break
        logger.info("Proactivity scheduler stopped")

    _thread = threading.Thread(target=_run, daemon=True, name="heusc-proactivity")
    _thread.start()


def proactivity_stop() -> None:
    """Stop the scheduler thread and wait for it to exit."""
    global _thread
    _stop_event.set()
    if _thread is not None and _thread.is_alive():
        _thread.join(timeout=5)
    _thread = None


# --------------------------------------------------------------------------- #
# CLI commands (called by heusc.main)
# --------------------------------------------------------------------------- #
def _trigger_type_of(data: Dict[str, Any]) -> str:
    if "expression" in data:
        return "cron"
    if "event" in data:
        return "notification"
    if "location_zone" in data:
        return "geofence"
    if "metric" in data:
        return "threshold"
    if "pattern" in data:
        return "anomaly"
    return "cron"


def add_trigger(trigger_type: str, trigger_data: Dict[str, Any]) -> bool:
    """Append a trigger of the given type and persist it."""
    valid = {
        "cron": "cron_triggers",
        "notification": "notification_triggers",
        "geofence": "geofence_triggers",
        "threshold": "threshold_triggers",
        "anomaly": "anomaly_triggers",
    }
    if trigger_type not in valid:
        print(f"Unknown trigger type: {trigger_type} (expected one of {', '.join(valid)})")
        return False
    config = get_proactivity_config()
    config[valid[trigger_type]].append(trigger_data)
    set_proactivity_config(config)
    return True


def cmd_proactivity_status() -> None:
    """Print proactivity configuration summary."""
    config = get_proactivity_config()
    print("=== Proactivity Status ===")
    print(f"  Global enabled      : {config.get('global_enabled', True)}")
    print(f"  Check interval      : {config.get('check_interval_seconds', 30)}s")
    print(f"  Scheduler running   : {bool(_thread and _thread.is_alive())}")
    print(f"  Cron triggers       : {len(config.get('cron_triggers', []))}")
    print(f"  Notification triggers: {len(config.get('notification_triggers', []))}")
    print(f"  Geofence triggers   : {len(config.get('geofence_triggers', []))}")
    print(f"  Threshold triggers  : {len(config.get('threshold_triggers', []))}")
    print(f"  Anomaly triggers    : {len(config.get('anomaly_triggers', []))}")

    for category in ("cron", "notification", "geofence", "threshold", "anomaly"):
        triggers = config.get(f"{category}_triggers", [])
        for i, t in enumerate(triggers):
            print(f"    [{category}#{i}] {t}")


def cmd_proactivity_add_trigger(trigger_type: str, trigger_data: Dict[str, Any]) -> None:
    """Add a trigger and report the result."""
    if add_trigger(trigger_type, trigger_data):
        print(f"Trigger added ({trigger_type}): {trigger_data}")


def cmd_proactivity_run_once() -> None:
    """Evaluate all periodic triggers once and print what ran."""
    results = proactivity_loop()
    if not results:
        print("No triggers fired.")
        return
    for r in results:
        status = "ok" if r["ok"] else "FAILED"
        print(f"  {status:6} trigger={r['trigger']} action={r['action']}")
