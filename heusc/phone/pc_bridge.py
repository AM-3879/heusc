"""PC Control Plane Bridge for HEUSC Phone Companion.

Receives commands from the Android phone via TCP, routes them to the
appropriate handler (shell, GUI, browser), and sends back verification.

Usage:
    python -m heusc.phone.pc_bridge
    # or from command line: python -m heusc phone start
"""

from __future__ import annotations

import json
import logging
import socket
import sys
import threading
import time
from typing import Any, Dict, Optional, Callable

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
PC_BIND_HOST = "0.0.0.0"
PC_BIND_PORT = 9999  # Phone control plane port (different from web UI port)

# --------------------------------------------------------------------------- #
# Command Handlers
# --------------------------------------------------------------------------- #

SHELL_HANDLER: Optional[Callable[[Dict], Dict]] = None
CLICK_HANDLER: Optional[Callable[[Dict], Dict]] = None
TYPE_HANDLER: Optional[Callable[[Dict], Dict]] = None
NOTIFICATION_HANDLER: Optional[Callable[[Dict], None]] = None

# Registry of available handlers
HANDLERS: Dict[str, Callable] = {}


def register_handler(action_type: str, handler: Callable) -> None:
    """Register a command handler for a specific action type."""
    HANDLERS[action_type] = handler


def handle_command(action: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """Route a command to the appropriate handler.

    Args:
        action: The action type (shell, click, type, notification, etc.)
        params: The parameters for the action

    Returns:
        A result dict with success/status information
    """
    # Actuating commands pass through the same safety gate as the PC action
    # layer (kill switch, denylist, confirmations, audit). Event reports
    # (notifications, location) are allowed through so they can still update
    # state; any actions they trigger are gated separately.
    if action in ("shell", "click", "type"):
        from heusc import safety

        allowed, reason = safety.gate(f"phone:{action}", str(params))
        if not allowed:
            return {"success": False, "blocked": True, "reason": reason, "action": action}

    handler = HANDLERS.get(action)
    if handler:
        try:
            return handler(params)
        except Exception as e:
            return {"success": False, "error": str(e)}
    return {"success": False, "error": f"unknown action: {action}"}


# --------------------------------------------------------------------------- #
# Default Handlers (using existing HEUSC capabilities)
# --------------------------------------------------------------------------- #

def _shell_handler(params: Dict) -> Dict:
    """Handle shell commands forwarded from phone."""
    cmd = params.get("cmd", "")
    from heusc.perception import take_action
    result = take_action(f"shell {cmd}", {})
    return {
        "success": "denied" not in result.lower(),
        "output": result,
        "action": "shell",
        "cmd": cmd,
    }


def _click_handler(params: Dict) -> Dict:
    """Handle click commands forwarded from phone."""
    x = params.get("x", 0)
    y = params.get("y", 0)
    from heusc.perception import take_action
    result = take_action(f"click {x} {y}", {})
    return {
        "success": "denied" not in result.lower(),
        "result": result,
        "action": "click",
        "x": x,
        "y": y,
    }


def _type_handler(params: Dict) -> Dict:
    """Handle type commands forwarded from phone."""
    text = params.get("text", "")
    from heusc.perception import take_action
    result = take_action(f"type {text}", {})
    return {
        "success": "denied" not in result.lower(),
        "result": result,
        "action": "type",
        "text": text,
    }


def _notification_handler(params: Dict) -> Dict:
    """Handle a notification forwarded from the phone.

    Records it, then evaluates proactivity notification triggers and runs any
    matching actions.
    """
    title = params.get("title", "")
    body = params.get("body", "")
    package = params.get("package", "")

    from heusc.phone.android_service import forward_notification
    forward_notification({"title": title, "body": body, "package": package})

    from heusc.proactivity import handle_event
    event = params.get("event") or "notification"
    results = handle_event(event, {"title": title, "body": body, "package": package})
    return {"success": True, "action": "notification", "fired": results}


def _location_handler(params: Dict) -> Dict:
    """Handle a location report from the phone and evaluate geofence triggers."""
    from heusc.proactivity import handle_geofence
    results = handle_geofence(params)
    return {"success": True, "action": "location", "fired": results}


def _event_handler(params: Dict) -> Dict:
    """Handle a generic named event from the phone and evaluate triggers."""
    from heusc.proactivity import handle_event
    event = params.get("event", "")
    if not event:
        return {"success": False, "error": "missing 'event' in params"}
    results = handle_event(event, params.get("data", {}))
    return {"success": True, "action": "event", "fired": results}


# Register default handlers during module import
register_handler("shell", _shell_handler)
register_handler("click", _click_handler)
register_handler("type", _type_handler)
register_handler("notification", _notification_handler)
register_handler("location", _location_handler)
register_handler("geofence", _location_handler)
register_handler("event", _event_handler)


# --------------------------------------------------------------------------- #
# TCP Server
# --------------------------------------------------------------------------- #

class PhoneBridge:
    """TCP server that receives commands from the HEUSC Android app."""

    def __init__(self, host: str = PC_BIND_HOST, port: int = PC_BIND_PORT):
        self.host = host
        self.port = port
        self.server_socket: Optional[socket.socket] = None
        self.running = False
        self.client_connection: Optional[socket.socket] = None
        self.logger = logging.getLogger(__name__)

    def start(self) -> None:
        """Start the TCP server accepting phone connections."""
        try:
            self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.server_socket.bind((self.host, self.port))
            self.server_socket.listen(1)
            self.running = True
            self.logger.info(f"Phone bridge listening on {self.host}:{self.port}")

            accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
            accept_thread.start()
        except Exception as e:
            self.logger.error(f"Failed to start phone bridge: {e}")
            self.running = False

    def stop(self) -> None:
        """Stop the TCP server."""
        self.running = False
        if self.client_connection:
            try:
                self.client_connection.close()
            except Exception:
                pass
        if self.server_socket:
            try:
                self.server_socket.close()
            except Exception:
                pass
        self.client_connection = None
        self.logger.info("Phone bridge stopped")

    def _accept_loop(self) -> None:
        """Accept incoming phone connections and handle commands."""
        while self.running:
            try:
                self.client_connection, client_address = self.server_socket.accept()
                self.logger.info(f"Phone connected from {client_address}")

                handle_thread = threading.Thread(
                    target=self._handle_client, daemon=True
                )
                handle_thread.start()
            except Exception as e:
                if self.running:
                    self.logger.error(f"Accept error: {e}")
                time.sleep(0.1)

    def _handle_client(self) -> None:
        """Read and process commands from the connected phone."""
        buffer = ""
        try:
            while self.running and self.client_connection:
                data = self.client_connection.recv(4096)
                if not data:
                    break

                buffer += data.decode("utf-8", errors="replace")

                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    line = line.strip()
                    if not line:
                        continue

                    try:
                        command = json.loads(line)
                        self._process_command(command)
                    except json.JSONDecodeError:
                        pass
        except Exception as e:
            self.logger.error(f"Client handler error: {e}")
        finally:
            try:
                self.client_connection.close()
            except Exception:
                pass
            self.client_connection = None
            self.logger.info("Phone client disconnected")

    def _process_command(self, command: Dict[str, Any]) -> None:
        """Process a single JSON command from the phone."""
        action = command.get("action", "")
        params = command.get("params", {})

        self.logger.info(f"Received phone command: action={action}, params={params}")

        result = handle_command(action, params)

        response = {
            "action": action,
            "success": result.get("success", False),
            "result": result,
            "timestamp": time.time(),
        }

        try:
            response_json = json.dumps(response) + "\n"
            if self.client_connection:
                self.client_connection.sendall(response_json.encode("utf-8"))
        except Exception as e:
            self.logger.error(f"Failed to send response: {e}")

    def send_notification(self, title: str, body: str) -> None:
        """Send a notification to the phone (for testing)."""
        import logging
        logging.getLogger(__name__).info(f"Phone notification: {title} - {body}")


# --------------------------------------------------------------------------- #
# Managed singleton + CLI
# --------------------------------------------------------------------------- #
_BRIDGE: Optional[PhoneBridge] = None


def start_bridge(host: str = PC_BIND_HOST, port: int = PC_BIND_PORT) -> Optional[PhoneBridge]:
    """Start the shared bridge in a background thread (idempotent)."""
    global _BRIDGE
    if _BRIDGE is not None and _BRIDGE.running:
        return _BRIDGE
    bridge = PhoneBridge(host=host, port=port)
    bridge.start()
    if bridge.running:
        _BRIDGE = bridge
        return bridge
    return None


def stop_bridge() -> None:
    """Stop the shared bridge, if running."""
    global _BRIDGE
    if _BRIDGE is not None:
        _BRIDGE.stop()
    _BRIDGE = None


def bridge_running() -> bool:
    """True when the shared bridge is listening."""
    return _BRIDGE is not None and _BRIDGE.running


def pc_bridge_start() -> None:
    """Start the PC phone bridge server."""
    bridge = start_bridge()
    if bridge:
        print(f"PC Phone Bridge listening on {PC_BIND_HOST}:{PC_BIND_PORT}")
        print("  (this process must stay alive; run `heusc serve` for a persistent bridge)")
    else:
        print(f"Failed to start PC Phone Bridge on {PC_BIND_HOST}:{PC_BIND_PORT}")


def pc_bridge_stop() -> None:
    """Stop the PC phone bridge server."""
    stop_bridge()
    print("PC Phone Bridge stopped")


def pc_bridge_status() -> None:
    """Report the phone bridge status."""
    print(f"PC Phone Bridge: {'running' if bridge_running() else 'stopped'} (port {PC_BIND_PORT})")


# --------------------------------------------------------------------------- #
# When run directly
# --------------------------------------------------------------------------- #

if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python -m heusc.phone.pc_bridge {start|stop|status}")
        sys.exit(1)

    command = sys.argv[1].lower()
    if command == "start":
        pc_bridge_start()
    elif command == "stop":
        pc_bridge_stop()
    elif command == "status":
        pc_bridge_status()
    else:
        print(f"Unknown command: {command}")
        print("Usage: python -m heusc.phone.pc_bridge {start|stop|status}")
        sys.exit(1)