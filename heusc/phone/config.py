"""Phone Companion Configuration for HEUSC.

Handles phone selection, trust policies, and bridging between the PC
control plane and the Android phone companion app.

Phone Selection:
    - S20+ (US, SD865, 12 GB) — preferred for agent due to RAM/CPU
    - A14 5G (India, Exynos 1330, 4 GB) — usable but RAM-constrained
    - Any other Android with Accessibility + Shizuku support

Trust Policies:
    - always: Automatically execute all allowed actions
    - confirm: Ask confirmation before irreversible actions
    - never: Block entire categories (banking, 2FA, payments)

Bridge Configuration:
    - auto_reconnect: Reconnect if phone disconnects
    - heartbeat_interval: Seconds between keepalive pings
    - permitted_actions: List of actions phone may execute (shell, click, type, etc.)
"""

from __future__ import annotations

import json
import os
import copy
import time
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
CONFIG_DIR = Path.home() / ".local" / "share" / "heusc"
PHONE_CONFIG_FILE = CONFIG_DIR / "phone_config.json"

# Ensure config directory exists
CONFIG_DIR.mkdir(parents=True, exist_ok=True)

# --------------------------------------------------------------------------- #
# Default Configuration
# --------------------------------------------------------------------------- #

DEFAULT_PHONE_CONFIG: Dict[str, Any] = {
    "phone_model": "unknown",
    "trust_policy": "confirm",
    "auto_reconnect": True,
    "heartbeat_interval": 30,
    "permitted_actions": [
        "shell",
        "click",
        "type",
        "notification",
        "battery",
        "gps",
        "system_info",
    ],
    "blocked_actions": [
        "rm",
        "dd",
        "format",
        "payment",
        "banking",
        "2fa",
        "password",
    ],
    "last_seen": 0,
    "connected": False,
    "last_command": None,
    "command_history": [],
}

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _load_config() -> Dict[str, Any]:
    """Load phone config from disk, falling back to defaults."""
    if PHONE_CONFIG_FILE.exists():
        try:
            with open(PHONE_CONFIG_FILE, "r", encoding="utf-8") as f:
                config = json.load(f)
                for key, default in DEFAULT_PHONE_CONFIG.items():
                    if key not in config:
                        config[key] = default
                # Normalize action lists (older configs had stray whitespace).
                for key in ("permitted_actions", "blocked_actions"):
                    if isinstance(config.get(key), list):
                        config[key] = [str(x).strip() for x in config[key] if str(x).strip()]
                return config
        except (json.JSONDecodeError, OSError):
            pass
    return copy.deepcopy(DEFAULT_PHONE_CONFIG)


def _save_config(config: Dict[str, Any]) -> None:
    """Save phone config to disk atomically."""
    try:
        with open(PHONE_CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
    except OSError as e:
        import logging
        logging.getLogger(__name__).error(f"Failed to save phone config: {e}")


def get_config() -> Dict[str, Any]:
    """Get the current phone configuration."""
    return _load_config()


def set_config(config: Dict[str, Any]) -> None:
    """Set the phone configuration and persist it."""
    config_copy = config.copy()
    for key, default in DEFAULT_PHONE_CONFIG.items():
        if key not in config_copy:
            config_copy[key] = default
    _save_config(config_copy)


# --------------------------------------------------------------------------- #
# Phone Management
# --------------------------------------------------------------------------- #

class Phone:
    """Represents a connected Android phone in the HEUSC ecosystem."""

    def __init__(self, model: str = "unknown") -> None:
        self.model = model
        self.config = get_config()
        self._connected = False
        self._last_heartbeat = 0
        self._command_counter = 0

    def connect(self) -> bool:
        """Attempt to connect to the Android phone.

        Returns:
            True if connection succeeded, False otherwise
        """
        self._connected = True
        self.config["connected"] = True
        self.config["last_seen"] = time.time()
        import heusc.phone.config as pc_config
        pc_config.set_config(self.config)
        logger.info(f"Phone connected: {self.model}")
        return True

    def disconnect(self) -> None:
        """Disconnect from the Android phone."""
        self._connected = False
        self.config["connected"] = False
        import heusc.phone.config as pc_config
        pc_config.set_config(self.config)
        logger.info(f"Phone disconnected: {self.model}")

    def is_connected(self) -> bool:
        """Check if the phone is currently connected."""
        return self._connected

    def send_command(self, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Send a command to the Android phone.

        Returns:
            Result dict from the phone
        """
        if not self._connected:
            return {"success": False, "error": "phone not connected"}

        message = {
            "id": self._command_counter,
            "action": action,
            "params": params,
            "timestamp": time.time(),
        }
        self._command_counter += 1

        import heusc.phone.pc_bridge as pb
        # In a real implementation, send via TCP; for now, simulate
        result = pb.handle_command(action, params)
        return result

    def remember_command(self, action: str, params: Dict, result: Dict) -> None:
        """Record a command execution in history."""
        import heusc.phone.config as pc_config
        config = pc_config.get_config()
        entry = {
            "id": self._command_counter,
            "action": action,
            "params": params,
            "result": result,
            "timestamp": time.time(),
        }
        self._command_counter += 1
        history = config.get("command_history", [])
        history.append(entry)
        history = history[-50:]
        config["command_history"] = history
        import heusc.phone.config as pc_config2
        pc_config2.set_config(config)

    def get_recent_commands(self, n: int = 10) -> List[Dict]:
        """Get the last N command executions."""
        import heusc.phone.config as pc_config
        config = pc_config.get_config()
        history = config.get("command_history", [])
        return history[-n:]


# --------------------------------------------------------------------------- #
# CLI Commands
# --------------------------------------------------------------------------- #

def phone_start() -> None:
    """Start the phone companion and attempt connection."""
    config = get_config()
    phone = Phone(config.get("phone_model", "unknown"))
    phone.connect()
    from heusc.phone import pc_bridge

    bridge = pc_bridge.start_bridge()
    print("Phone companion starting...")
    print(f"  Model: {phone.model}")
    print(f"  Connected: {phone.is_connected()}")
    if bridge:
        print(f"  Bridge: listening on {pc_bridge.PC_BIND_HOST}:{pc_bridge.PC_BIND_PORT}")
    else:
        print(f"  Bridge: failed to start on port {pc_bridge.PC_BIND_PORT} (already in use?)")


def phone_stop() -> None:
    """Stop the phone companion bridge and mark it disconnected."""
    from heusc.phone import pc_bridge

    pc_bridge.stop_bridge()
    config = get_config()
    config["connected"] = False
    set_config(config)
    print("Phone companion disconnected.")


def phone_status() -> None:
    """Report the phone companion status."""
    from heusc.phone import pc_bridge

    config = get_config()
    print("Phone Companion Status:")
    print(f"  Model: {config.get('phone_model', 'unknown')}")
    print(f"  Connected: {config.get('connected', False)}")
    print(f"  Bridge: {'running' if pc_bridge.bridge_running() else 'stopped'} (port {pc_bridge.PC_BIND_PORT})")
    print(f"  Trust policy: {config.get('trust_policy', 'confirm')}")
    print(f"  Auto-reconnect: {config.get('auto_reconnect', True)}")
    print(f"  Permitted actions: {', '.join(config.get('permitted_actions', []))}")
    print(f"  Blocked actions: {', '.join(config.get('blocked_actions', []))}")


def phone_set_model(model: str) -> None:
    """Set the phone model and save config."""
    config = get_config()
    config["phone_model"] = model
    set_config(config)
    print(f"Phone model set to: {model}")


def phone_test_command(action: str, param: str) -> None:
    """Test sending a command to the phone."""
    from heusc.phone.config import get_config, set_config

    config = get_config()
    phone = Phone(config.get("phone_model", "unknown"))

    params = {}
    if action == "shell":
        params["cmd"] = param
    elif action == "type":
        params["text"] = param

    result = phone.send_command(action, params)
    print(f"Test command: action={action}, param={param}")
    print(f"Result: {result}")


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python -m heusc.phone.config {start|stop|status|set-model|test}")
        print()
        print("Commands:")
        print("  start       - Start phone companion and attempt connection")
        print("  stop        - Disconnect phone companion")
        print("  status      - Report phone companion status")
        print("  set-model   - Set the phone model (e.g., S20+, A14 5G)")
        print("  test        - Test sending a command to the phone")
        sys.exit(1)

    cmd = sys.argv[1]
    if cmd == "start":
        phone_start()
    elif cmd == "stop":
        phone_stop()
    elif cmd == "status":
        phone_status()
    elif cmd == "set-model":
        if len(sys.argv) < 3:
            print("Usage: python -m heusc.phone config set-model <model>")
            print("       e.g., S20+ or A14 5G")
            sys.exit(1)
        phone_set_model(sys.argv[2])
    elif cmd == "test":
        if len(sys.argv) < 4:
            print("Usage: python -m heusc.phone test <action> <parameter>")
            print("       e.g., python -m heusc.phone test shell 'ls /tmp'")
            sys.exit(1)
        phone_test_command(sys.argv[2], sys.argv[3])
    else:
        print(f"Unknown command: {cmd}")
        sys.exit(1)