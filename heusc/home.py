"""Home Assistant integration for HEUSC.

Connects the HEUSC control plane to Home Assistant so the agent can control
lights, climate, locks, sensors and cameras, and report network/VPN status.

Setup:
    1. Run Home Assistant (OS, container, or HA Cloud).
    2. Create a long-lived access token:
       Profile -> Long-Lived Access Tokens -> Create Token.
    3. Write ~/.local/share/heusc/ha_config.json:

        {
            "base_url": "http://homeassistant.local:8123",
            "token": "your_long_lived_token",
            "entities": {
                "lights":   ["light.living_room"],
                "climate":  ["climate.main"],
                "locks":    ["lock.front_door"],
                "sensors":  ["sensor.temperature_outside"],
                "cameras":  ["camera.front_door"]
            }
        }

All functions are best-effort: when HA is unreachable they log and return
``False`` / ``None`` rather than raising, so the control plane never crashes
because a home device is offline.
"""
from __future__ import annotations

import base64
import json
import logging
import platform
import socket
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
CONFIG_DIR = Path.home() / ".local" / "share" / "heusc"
HA_CONFIG_FILE = CONFIG_DIR / "ha_config.json"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_HA_CONFIG: Dict[str, Any] = {
    "base_url": "http://homeassistant.local:8123",
    "token": "",
    "entities": {
        "lights": [],
        "climate": [],
        "locks": [],
        "sensors": [],
        "cameras": [],
    },
    "heartbeat_interval": 30,
}


def _default_ha_config() -> Dict[str, Any]:
    """Return a deep copy of the defaults (avoids shared mutable lists)."""
    return json.loads(json.dumps(DEFAULT_HA_CONFIG))


def _load_ha_config() -> Dict[str, Any]:
    """Load HA config from disk, filling any missing keys with defaults."""
    if HA_CONFIG_FILE.exists():
        try:
            with open(HA_CONFIG_FILE, "r", encoding="utf-8") as f:
                config = json.load(f)
            for key, default in _default_ha_config().items():
                config.setdefault(key, default)
            entities = config.setdefault("entities", {})
            for key in ("lights", "climate", "locks", "sensors", "cameras"):
                entities.setdefault(key, [])
            return config
        except (json.JSONDecodeError, OSError) as e:
            logger.error("Failed to read HA config: %s", e)
    return _default_ha_config()


def _save_ha_config(config: Dict[str, Any]) -> None:
    """Persist HA config to disk atomically."""
    tmp = HA_CONFIG_FILE.with_suffix(".json.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        tmp.replace(HA_CONFIG_FILE)
    except OSError as e:
        logger.error("Failed to save HA config: %s", e)


def get_ha_config() -> Dict[str, Any]:
    """Return the current HA configuration."""
    return _load_ha_config()


def set_ha_config(config: Dict[str, Any]) -> None:
    """Merge ``config`` over the defaults and persist it."""
    merged = _default_ha_config()
    merged.update(config)
    entities = merged.setdefault("entities", {})
    for key in ("lights", "climate", "locks", "sensors", "cameras"):
        entities.setdefault(key, [])
    _save_ha_config(merged)


def is_configured() -> bool:
    """True when a real base_url and token have been set."""
    config = get_ha_config()
    token = config.get("token", "")
    base = config.get("base_url", "")
    return bool(token) and "YOUR_" not in token and bool(base) and "HOMEASSISTANT_LOCAL" not in base


# --------------------------------------------------------------------------- #
# API plumbing
# --------------------------------------------------------------------------- #
def _ha_request(method: str, endpoint: str, **kwargs: Any) -> Optional[Any]:
    """Make a request to the Home Assistant REST API.

    Returns the decoded JSON body on success, otherwise ``None``. HA service
    calls commonly return an empty body; those are treated as success and
    reported as an empty list.
    """
    config = get_ha_config()
    base_url = str(config.get("base_url", "")).rstrip("/")
    token = str(config.get("token", ""))

    if not base_url or not token:
        logger.error("HA config incomplete: set base_url and token in %s", HA_CONFIG_FILE)
        return None

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    url = f"{base_url}{endpoint}"

    try:
        response = requests.request(method, url, headers=headers, timeout=10, **kwargs)
    except requests.RequestException as e:
        logger.error("HA request failed (%s %s): %s", method, endpoint, e)
        return None

    if response.status_code in (200, 201):
        if not response.content:
            return []
        try:
            return response.json()
        except ValueError:
            return []
    if response.status_code == 404:
        logger.warning("HA endpoint not found: %s", endpoint)
        return None

    logger.error("HA API error %s: %s", response.status_code, response.text[:200])
    return None


def _call_service(domain: str, service: str, payload: Dict[str, Any]) -> bool:
    """Invoke an HA service and return whether the call succeeded."""
    return _ha_request("POST", f"/api/services/{domain}/{service}", json=payload) is not None


# --------------------------------------------------------------------------- #
# Lights
# --------------------------------------------------------------------------- #
def turn_on_light(entity_id: str) -> bool:
    """Turn on a light (``light.*`` entity)."""
    return _call_service("light", "turn_on", {"entity_id": entity_id})


def turn_off_light(entity_id: str) -> bool:
    """Turn off a light (``light.*`` entity)."""
    return _call_service("light", "turn_off", {"entity_id": entity_id})


def set_brightness(entity_id: str, brightness: int) -> bool:
    """Set light brightness (0-255)."""
    brightness = max(0, min(255, int(brightness)))
    return _call_service("light", "turn_on", {"entity_id": entity_id, "brightness": brightness})


def set_color(entity_id: str, rgb_color: List[int]) -> bool:
    """Set light color as ``[R, G, B]`` (each 0-255)."""
    return _call_service("light", "turn_on", {"entity_id": entity_id, "rgb_color": rgb_color})


# --------------------------------------------------------------------------- #
# Climate
# --------------------------------------------------------------------------- #
def set_temperature(entity_id: str, temperature: float) -> bool:
    """Set target temperature for a ``climate.*`` entity."""
    return _call_service("climate", "set_temperature", {"entity_id": entity_id, "temperature": temperature})


def set_hvac_mode(entity_id: str, hvac_mode: str) -> bool:
    """Set HVAC mode (``heat``, ``cool``, ``off``, ``auto``, ...)."""
    return _call_service("climate", "set_hvac_mode", {"entity_id": entity_id, "hvac_mode": hvac_mode})


# --------------------------------------------------------------------------- #
# Locks
# --------------------------------------------------------------------------- #
def lock_door(entity_id: str) -> bool:
    """Lock a ``lock.*`` entity."""
    from . import safety

    ok = _call_service("lock", "lock", {"entity_id": entity_id})
    safety.audit("home_lock", entity_id, f"ok={ok}", ok=ok)
    return ok


def unlock_door(entity_id: str) -> bool:
    """Unlock a ``lock.*`` entity (guarded by the safety layer)."""
    from . import safety

    allowed, reason = safety.gate("home_unlock", entity_id)
    if not allowed:
        logger.warning("Unlock blocked for %s: %s", entity_id, reason)
        return False

    ok = _call_service("lock", "unlock", {"entity_id": entity_id})
    safety.audit("home_unlock", entity_id, f"ok={ok}", ok=ok)
    return ok


# --------------------------------------------------------------------------- #
# State
# --------------------------------------------------------------------------- #
def get_state(entity_id: str) -> Optional[Dict[str, Any]]:
    """Return the full state dict for an entity, or ``None`` on error."""
    return _ha_request("GET", f"/api/states/{entity_id}")


def get_camera_image(entity_id: str) -> Optional[bytes]:
    """Return a still image from a ``camera.*`` entity, or ``None``."""
    result = _ha_request("POST", "/api/services/camera/snapshot", json={"entity_id": entity_id})
    if isinstance(result, dict) and result.get("image"):
        try:
            return base64.b64decode(result["image"])
        except (ValueError, TypeError):
            return None
    return None


def get_home_status() -> Dict[str, Any]:
    """Summarise the configured home entities' current states."""
    entities = get_ha_config().get("entities", {})
    status: Dict[str, Any] = {"lights": {}, "climate": {}, "locks": {}, "sensors": {}, "cameras": {}}

    wanted = {
        "lights": ("brightness", "rgb_color", "brightness_pct", "effect"),
        "climate": ("temperature", "hvac_mode", "current_temperature", "away_temp"),
        "locks": ("code", "last_code", "authorized_users"),
        "sensors": ("unit_of_measurement", "friendly_name"),
    }
    for category, attrs in wanted.items():
        for entity_id in entities.get(category, []):
            state = get_state(entity_id)
            if not state:
                continue
            attributes = state.get("attributes", {}) or {}
            status[category][entity_id] = {
                "state": state.get("state"),
                "attributes": {k: v for k, v in attributes.items() if k in attrs},
            }

    cameras = entities.get("cameras", [])
    status["cameras"] = {"count": len(cameras), "entity_ids": cameras}
    return status


# --------------------------------------------------------------------------- #
# Network helpers (cross-platform, best-effort)
# --------------------------------------------------------------------------- #
def _local_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))  # no packets sent; just picks a route
            return sock.getsockname()[0]
        finally:
            sock.close()
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "unknown"


def _default_gateway() -> str:
    try:
        if platform.system() == "Windows":
            # `route print -4` lists the IPv4 default route as: 0.0.0.0 0.0.0.0 <gw>
            try:
                out = subprocess.run(["route", "print", "-4"], capture_output=True, text=True, timeout=5).stdout
                for line in out.splitlines():
                    parts = line.split()
                    if len(parts) >= 3 and parts[0] == "0.0.0.0" and parts[1] == "0.0.0.0":
                        return parts[2]
            except (OSError, subprocess.SubprocessError):
                pass
            # Fallback: parse ipconfig, including indented continuation lines.
            out = subprocess.run(["ipconfig"], capture_output=True, text=True, timeout=5).stdout
            candidates: List[str] = []
            capture = False
            for line in out.splitlines():
                if "default gateway" in line.lower():
                    capture = True
                    _, _, value = line.partition(":")
                    if value.strip():
                        candidates.append(value.strip())
                    continue
                if capture:
                    stripped = line.strip()
                    if stripped and ":" not in stripped:
                        candidates.append(stripped.split()[0])
                    else:
                        capture = False
            for cand in candidates:
                if "." in cand:
                    return cand
            return candidates[0] if candidates else "unknown"
        out = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True, timeout=5).stdout
        tokens = out.split()
        if "via" in tokens:
            return tokens[tokens.index("via") + 1]
        return "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _dns_servers() -> List[str]:
    try:
        if platform.system() == "Windows":
            out = subprocess.run(["ipconfig", "/all"], capture_output=True, text=True, timeout=5).stdout
            servers: List[str] = []
            capture = False
            for line in out.splitlines():
                stripped = line.strip()
                if "dns servers" in stripped.lower():
                    capture = True
                    _, _, value = stripped.partition(":")
                    if value.strip():
                        servers.append(value.strip())
                    continue
                if capture:
                    # continuation lines are indented and just an address
                    if stripped and ":" not in stripped and "." in stripped:
                        servers.append(stripped.split()[0])
                    else:
                        capture = False
            return servers
        text = (Path("/etc/resolv.conf")).read_text(encoding="utf-8", errors="ignore")
        return [
            parts[1]
            for parts in (line.split() for line in text.splitlines())
            if parts and parts[0] == "nameserver" and len(parts) > 1
        ]
    except (OSError, subprocess.SubprocessError):
        return []


def get_network_info() -> Dict[str, Any]:
    """Return local network information (IP, gateway, DNS, hostname)."""
    try:
        return {
            "ip": _local_ip(),
            "gateway": _default_gateway(),
            "dns": _dns_servers(),
            "hostname": socket.gethostname(),
        }
    except Exception as e:  # noqa: BLE001 - never let status reporting crash
        logger.error("Failed to get network info: %s", e)
        return {}


def vpn_status() -> Dict[str, Any]:
    """Best-effort WireGuard VPN status.

    Returns ``{"status": "connected"|"disconnected"|"unavailable"|"unknown"}``.
    """
    try:
        result = subprocess.run(["wg"], capture_output=True, text=True, timeout=5)
    except FileNotFoundError:
        return {"status": "unavailable", "reason": "wg (WireGuard) not installed"}
    except (OSError, subprocess.SubprocessError) as e:
        return {"status": "unknown", "reason": str(e)}

    if result.returncode == 0 and result.stdout.strip():
        peers = [
            line.split("peer:", 1)[1].strip()
            for line in result.stdout.splitlines()
            if "peer:" in line
        ]
        return {"status": "connected", "peers": peers}
    return {"status": "disconnected"}


# --------------------------------------------------------------------------- #
# CLI commands (called by heusc.main)
# --------------------------------------------------------------------------- #
def _require_configured() -> bool:
    """Print a hint and return False when HA isn't configured."""
    if is_configured():
        return True
    print("Home Assistant is not configured.")
    print(f"  Edit {HA_CONFIG_FILE} with your base_url and long-lived token.")
    return False


def cmd_home_status() -> None:
    """Print a human-readable home status summary."""
    config = get_ha_config()
    print("=== Home Status ===")
    if not is_configured():
        print("  Home Assistant is not configured.")
        print(f"  Edit {HA_CONFIG_FILE} with your base_url and long-lived token.")
        return

    status = get_home_status()
    print(f"Lights : {len(status['lights'])} configured")
    for eid, info in list(status["lights"].items())[:5]:
        print(f"  {eid}: {info['state']}")
    print(f"Climate: {len(status['climate'])} configured")
    for eid, info in list(status["climate"].items())[:3]:
        print(f"  {eid}: {info['state']} {info['attributes']}")
    print(f"Locks  : {len(status['locks'])} configured")
    for eid, info in status["locks"].items():
        print(f"  {eid}: {info['state']}")
    print(f"Sensors: {len(status['sensors'])} configured")
    print(f"Cameras: {status['cameras']['count']} configured")


def cmd_home_lights_on(entity_id: str = "") -> None:
    """Turn on one light, or all configured lights."""
    if not _require_configured():
        return
    entities = get_ha_config().get("entities", {}).get("lights", [])
    targets = [entity_id] if entity_id else entities
    if not targets:
        print("No light entities configured. Add them to ha_config.json")
        return
    ok = 0
    for eid in targets:
        if turn_on_light(eid):
            ok += 1
            print(f"Turned on: {eid}")
        else:
            print(f"Failed to turn on: {eid}")
    print(f"Turned on {ok}/{len(targets)} light(s)")


def cmd_home_lights_off(entity_id: str = "") -> None:
    """Turn off one light, or all configured lights."""
    if not _require_configured():
        return
    entities = get_ha_config().get("entities", {}).get("lights", [])
    targets = [entity_id] if entity_id else entities
    if not targets:
        print("No light entities configured. Add them to ha_config.json")
        return
    ok = 0
    for eid in targets:
        if turn_off_light(eid):
            ok += 1
            print(f"Turned off: {eid}")
        else:
            print(f"Failed to turn off: {eid}")
    print(f"Turned off {ok}/{len(targets)} light(s)")


def cmd_home_lock_door(entity_id: str = "") -> None:
    """Lock one door, or the first configured lock."""
    if not _require_configured():
        return
    entities = get_ha_config().get("entities", {}).get("locks", [])
    target = entity_id or (entities[0] if entities else "")
    if not target:
        print("No lock entities configured. Add them to ha_config.json")
        return
    if lock_door(target):
        print(f"Locked: {target}")
    else:
        print(f"Failed to lock: {target}")


def cmd_home_unlock_door(entity_id: str = "") -> None:
    """Unlock one door, or the first configured lock."""
    if not _require_configured():
        return
    entities = get_ha_config().get("entities", {}).get("locks", [])
    target = entity_id or (entities[0] if entities else "")
    if not target:
        print("No lock entities configured. Add them to ha_config.json")
        return
    if unlock_door(target):
        print(f"Unlocked: {target}")
    else:
        print(f"Failed to unlock: {target}")


def cmd_network_status() -> None:
    """Print network status."""
    info = get_network_info()
    print("=== Network Status ===")
    print(f"Hostname: {info.get('hostname', 'unknown')}")
    print(f"IP      : {info.get('ip', 'unknown')}")
    print(f"Gateway : {info.get('gateway', 'unknown')}")
    dns = info.get("dns") or []
    print(f"DNS     : {', '.join(dns) if dns else 'unknown'}")


def cmd_vpn_toggle() -> None:
    """Report VPN status and toggle intent.

    Real connect/disconnect depends on the platform's WireGuard tooling and is
    intentionally left as an explicit, logged intent rather than guessing at
    privileged commands.
    """
    status = vpn_status()
    state = status.get("status", "unknown")
    if state == "connected":
        print("VPN is currently connected")
        print("VPN toggle: would disconnect (not yet automated)")
    elif state == "disconnected":
        print("VPN is currently disconnected")
        print("VPN toggle: would connect (not yet automated)")
    else:
        print(f"VPN status: {state} ({status.get('reason', 'n/a')})")
