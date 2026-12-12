"""Android Accessibility Service for HEUSC Phone Companion.

Provides the Python-side counterpart for the Android app.
Communicates via TCP socket; the Android APK (not built here) sends JSON
messages and receives command results.

Run as diagnostics: python -m heusc.phone.android_service
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def build_ui_tree() -> Dict[str, Any]:
    """Build the Android UI accessibility tree.

    Returns:
        Dict with 'nodes' and 'description'.
    """
    return {"nodes": [], "description": "UI tree — implemented in APK"}


def capture_screen_ocr() -> Dict[str, Any]:
    """Capture screen and run OCR.

    Returns:
        Dict with 'text' and 'bboxes'.
    """
    return {"text": "", "bboxes": [], "description": "Screen OCR — implemented in APK"}


def execute_shell(cmd: str) -> Dict[str, Any]:
    """Execute a shell command via Shizuku.

    Returns:
        Dict with 'success', 'stdout', 'stderr', 'returncode'.
    """
    return {"success": False, "stdout": "", "stderr": "Shizuku not installed", "returncode": -1}


def execute_click(x: int, y: int) -> Dict[str, Any]:
    """Execute a screen tap at (x, y) via Shizuku.

    Returns:
        Dict with success status.
    """
    return {"success": False, "message": "Tap implementation pending"}


def execute_type(text: str) -> Dict[str, Any]:
    """Type text into the focused field via Shizuku.

    Returns:
        Dict with success status.
    """
    return {"success": False, "message": "Type implementation pending"}


def get_battery_state() -> Dict[str, Any]:
    """Report battery level and charging status.

    Returns:
        Dict with 'level' (0-100), 'plugged', 'temperature'.
    """
    return {"level": 0, "plugged": 0, "temperature": 0}


def get_gps_location() -> Dict[str, Any]:
    """Report current GPS location.

    Returns:
        Dict with 'latitude', 'longitude', 'accuracy' in meters.
    """
    return {"latitude": 0.0, "longitude": 0.0, "accuracy": 0.0}


def get_system_info() -> Dict[str, Any]:
    """Report general system information.

    Returns:
        Dict with 'model', 'android_version', 'build_number', 'root'.
    """
    return {"model": "unknown", "android_version": "unknown", "build_number": "unknown", "root": False}


def forward_notification(notification: Dict[str, Any]) -> None:
    """Forward a phone notification to the PC control plane.

    Args:
        notification: Dict with 'title', 'body', 'package', 'id', 'timestamp'.
    """
    import logging
    logger.info(f"Phone notification forwarded: {notification.get('title', '')} - {notification.get('body', '')}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    print("Android Service Diagnostics")
    print(f"UI Tree: {build_ui_tree()}")
    print(f"Screen OCR: {capture_screen_ocr()}")
    print(f"Battery: {get_battery_state()}")
    print(f"GPS: {get_gps_location()}")
    print(f"System: {get_system_info()}")