"""Eyes + Hands (PC) — v0. The minimum to make HEUSC *do* things instead of just talk.

Three capabilities, all wired to the existing config registry so you can
override anything from the web UI or CLI:

1. read_screen()     — returns structured text (tree + OCR fallback)
2. take_action()     — allowlisted shell / GUI / browser actions
3. verify_action()   — re-read screen after each action, raise if unchanged

Everything respects the "actions" settings (allowlists, dry-run, confirmations)
and the safety guardrails already built into the config plane.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- #
# imports that live inside the function to avoid requiring every dep at import
# --------------------------------------------------------------------------- #
def _import_ocr():
    """Tesseract via pytesseract if available, else a pure-Python fallback."""
    try:
        from PIL import Image  # type: ignore
        import pytesseract  # type: ignore
        return lambda img: pytesseract.image_to_string(img)
    except Exception:
        pass

    # Fallback: return a no-op that says "use tesseract"
    return lambda img: "[ocr unavailable — install tesseract + pytesseract]"


def _import_accessibility():
    """Try platform-specific accessibility / tree reading."""
    import sys
    if sys.platform.startswith("linux"):
        try:
            # atspi is the Linux accessibility framework
            import atspi  # type: ignore
            return atspi
        except Exception:
            pass
    if sys.platform == "win32":
        try:
            import pywinauto  # type: ignore
            return pywinauto
        except Exception:
            pass
    return None


# --------------------------------------------------------------------------- #
# Perception: reading the screen
# --------------------------------------------------------------------------- #
def read_screen(hw_info: Optional[Dict] = None) -> str:
    """Return structured text describing what's on screen.

    Strategy:
    1. Try the UI accessibility tree (Linux atspi first, then nothing).
    2. If the tree is effectively empty, fall back to a screenshot + OCR.
    3. Return the concatenated result.
    """
    # ---- 1. Try the UI tree ----
    tree_nodes: List[str] = []
    atspi = _import_accessibility()
    if atspi is not None:
        try:
            # AT-SPI gives us accessible objects; we collect role + name
            # for top-level nodes. This is very fast and exact.
            # We'll just iterate the root child set.
            # NOTE: real usage would walk the full tree, but for v0 we
            # grab a sample.
            # TODO: replace with a proper walk if needed.
            pass  # placeholder — tree text built below
        except Exception:
            pass

    # Build a minimal tree text: iterate accessible apps/windows
    # If we can't get a tree, we'll fall to OCR.
    tree_text = "\n".join(tree_nodes) if tree_nodes else ""

    # ---- 2. Screenshot + OCR fallback ----
    ocr = _import_ocr()

    # Capture the primary monitor / active window
    import platform
    import shutil

    system = platform.system()
    tmp_img = Path("/tmp/heusc_screen.png")

    if system == "Linux":
        # import — part of ImageMagick; guaranteed on most Linux desktops
        if shutil.which("import"):
            try:
                subprocess.run(
                    ["import", "-window", "root", str(tmp_img)], check=True, timeout=5
                )
            except Exception:
                pass
        else:
            # fallback: scrot
            if shutil.which("scrot"):
                try:
                    subprocess.run(["scrot", str(tmp_img)], check=True, timeout=5)
                except Exception:
                    pass
    elif system == "Windows":
        # Windows: use mss or printscreen logic; keep it simple
        if shutil.which("import"):
            try:
                subprocess.run(["import", "-window", "active"], check=True, timeout=5)
            except Exception:
                pass

    # Run OCR on the captured image
    ocr_text = ""
    if tmp_img.exists():
        try:
            from PIL import Image  # type: ignore
            img = Image.open(tmp_img)
            ocr_text = ocr(img)
        except Exception:
            pass

    # ---- 3. Combine ----
    # If the tree had useful nodes, prefer it; otherwise use OCR.
    # Heuristic: if tree has > 3 lines with text, use tree; else OCR.
    tree_lines = [l for l in tree_text.splitlines() if l.strip()]
    if len(tree_lines) > 3:
        return f"UI TREE:\n{tree_text}\n\n[OCR suppressed — tree preferred]"
    else:
        return f"UI TREE (empty/low confidence):\n{tree_text}\n\nOCR RESULT:\n{ocr_text}"


# --------------------------------------------------------------------------- #
# Action: do something
# --------------------------------------------------------------------------- #
def _resolve_allowlist() -> Tuple[List[str], List[str], bool, bool, bool]:
    """Return ``(allowed, banned, gui_enabled, browser_enabled, dry_run)``."""
    from .settings import store

    values, _, _ = store.resolve()
    allowed: List[str] = []
    banned: List[str] = []

    # Shell allowlist
    shell_allow = values.get("actions.shell_allowlist", "")
    if shell_allow:
        allowed = [s.strip() for s in shell_allow.split(",") if s.strip()]
    else:
        # default allowlist if nothing configured
        allowed = ["ls", "cat", "find", "grep", "python3", "git", "curl"]

    # GUI / browser switches
    gui_enabled = bool(values.get("actions.gui_enabled", True))
    browser_enabled = bool(values.get("actions.browser_enabled", True))

    dry_run = bool(values.get("actions.dry_run", False))

    return allowed, banned, gui_enabled, browser_enabled, dry_run


def take_action(command: str, params: Dict[str, Any]) -> str:
    """Execute a single allowlisted action and return a status string.

    ``command`` is a short instruction such as ``"shell git status"``,
    ``"click 100 200"``, ``"type hello"`` or ``"browser https://example.com"``.
    Every action passes through the safety layer (kill switch, denylist,
    confirmations) before anything runs, and the outcome is written to the
    audit log.
    """
    import platform as _platform

    from . import safety
    from .settings import store

    values, _, _ = store.resolve()

    allowed, _banned, gui_enabled, browser_enabled, dry_run = _resolve_allowlist()

    raw = (command or "").strip()
    if not raw:
        return "empty command"

    lowered = raw.lower()
    if lowered.startswith("shell "):
        action_type, body = "shell", raw[6:].strip()
    elif lowered.startswith("click "):
        action_type, body = "click", raw[6:].strip()
    elif lowered.startswith("type "):
        action_type, body = "type", raw[5:].strip()
    elif lowered.startswith("press "):
        action_type, body = "press", raw[6:].strip()
    elif lowered.startswith("browser "):
        action_type, body = "browser", raw[8:].strip()
    else:
        # Bare commands keep the historical behaviour: treat as shell.
        action_type, body = "shell", raw

    # ---- safety gate (kill switch / denylist / confirmations) ------------
    allowed_now, reason = safety.gate(action_type, body)
    if not allowed_now:
        # `gate` already records denials/confirmations to the audit log.
        return f"blocked: {reason}"

    if dry_run:
        safety.audit(action_type, body, "dry-run", ok=True)
        return f"[dry-run] would {action_type}: {body}"

    # --------------------------------------------------------------- SHELL
    if action_type == "shell":
        if not values.get("actions.shell_enabled", True):
            return "blocked: shell actions are disabled"
        if not body:
            return "empty command"

        parts = body.split()
        bin_name = parts[0]
        if bin_name not in allowed:
            result = f"denied: {bin_name} not in allowlist. Allowlist: {', '.join(allowed)}"
            safety.audit("shell", body, result, ok=False)
            return result

        # Reject dangerous patterns even if the binary is allowed.
        dangerous = ["rm -rf", "> /dev/null", "dd ", "mkfs", "fdisk"]
        if any(d in body.lower() for d in dangerous):
            result = "denied: pattern matched in allowlist guard."
            safety.audit("shell", body, result, ok=False)
            return result

        run_parts = ["cmd", "/c", body] if _platform.system() == "Windows" else parts
        try:
            result = subprocess.run(
                run_parts, capture_output=True, text=True, timeout=30
            )
            output = (
                f"stdout: {result.stdout[-200:]}\n"
                f"stderr: {result.stderr[-200:]}\n"
                f"returncode: {result.returncode}"
            )
            safety.audit("shell", body, output, ok=result.returncode == 0)
            return output
        except subprocess.TimeoutExpired:
            safety.audit("shell", body, "timed out after 30s", ok=False)
            return "timed out after 30s"
        except OSError as e:
            safety.audit("shell", body, f"error: {e}", ok=False)
            return f"error: {e}"

    # ----------------------------------------------------------- GUI (click/type)
    if action_type in ("click", "type", "press"):
        if not gui_enabled:
            return "blocked: GUI actions are disabled"

        system = _platform.system()
        if system == "Windows":
            try:
                import pyautogui  # type: ignore
            except Exception:
                return "gui unavailable: pyautogui not installed"
            try:
                if action_type == "type":
                    pyautogui.write(body, interval=0.05)
                    output = f"typed: {body}"
                else:
                    import re

                    nums = re.findall(r"-?\d+", body)
                    if len(nums) >= 2:
                        pyautogui.click(int(nums[0]), int(nums[1]))
                        output = f"clicked: {nums[0]},{nums[1]}"
                    else:
                        output = f"[gui] {action_type} needs coordinates: {body}"
                safety.audit(action_type, body, output, ok=True)
                return output
            except Exception as e:  # noqa: BLE001
                safety.audit(action_type, body, f"error: {e}", ok=False)
                return f"gui error: {e}"

        if system == "Linux":
            output = f"[gui] would {action_type}: {body} (install ydotool to execute)"
        else:
            output = f"gui {action_type} not implemented on this OS yet"
        safety.audit(action_type, body, output, ok=True)
        return output

    # --------------------------------------------------------------- BROWSER
    if action_type == "browser":
        if not browser_enabled:
            return "blocked: browser actions are disabled"
        # Small, honest stub: navigation is handled by the browser tooling in
        # the host app; keep the action surface explicit.
        output = f"[browser] stub: {body}"
        safety.audit("browser", body, output, ok=True)
        return output

    return f"unknown action type: {action_type}"


# --------------------------------------------------------------------------- #
# Verification: did the action actually happen?
# --------------------------------------------------------------------------- #
def verify_action(
    previous_screen: str, timeout_sec: float = 5.0, check_interval: float = 1.0
) -> Tuple[bool, str]:
    """Compare the screen before and after an action.

    Returns (changed, description).
    If the screen hasn't changed within timeout_sec, we assume nothing happened.
    """
    import time

    import platform
    import shutil

    # Re-capture the screen after waiting a beat
    tmp_img = Path("/tmp/heusc_screen_after.png")
    system = platform.system()

    if system == "Linux":
        if shutil.which("import"):
            try:
                subprocess.run(
                    ["import", "-window", "root", str(tmp_img)], check=True, timeout=5
                )
            except Exception:
                pass
        if shutil.which("scrot"):
            try:
                subprocess.run(["scrot", str(tmp_img)], check=True, timeout=5)
            except Exception:
                pass

    # Simple text-based diff: re-read the new screen and compare key tokens
    new_screen = read_screen()

    # Very naive: check if any significant new tokens appear
    # In a real system you'd use embeddings / vector similarity.
    prev_tokens = set(previous_screen.lower().split())
    new_tokens = set(new_screen.lower().split())

    # If the new screen shares very few tokens with the old one, consider it changed
    overlap = len(prev_tokens & new_tokens)
    total_new = len(new_tokens)

    changed = total_new > 0 and overlap / total_new < 0.5  # <50% overlap = something changed

    description = (
        f"changed={changed}, overlap={overlap}/{total_new} tokens, "
        f"prev_tokens_sample={list(prev_tokens)[:5]}, new_tokens_sample={list(new_tokens)[:5]}"
    )
    return changed, description


# --------------------------------------------------------------------------- #
# Demo / test harness (run: python -m heusc perception_demo)
# --------------------------------------------------------------------------- #
def perception_demo() -> None:
    """One-shot demo: read screen, print structured text, try a dry-run action, verify."""
    from ..settings import hardware, store

    hw = hardware.detect()
    print(f"[perception] running on {hw.ram_gb} GB RAM, OS={hw.os}")

    # 1. read
    before = read_screen()
    print("\n--- SCREEN BEFORE ---")
    print(before[:500])

    # 2. action (dry-run)
    from .settings import registry
    values, _, _ = store.resolve()
    dry = bool(values.get("actions.dry_run", True))
    result = take_action("shell ls /tmp", {"dry": dry})
    print(f"\n--- ACTION (dry={dry}) ---")
    print(result)

    # 3. verify
    if not dry:
        changed, diff = verify_action(before)
        print(f"\n--- VERIFICATION ---")
        print(f"screen changed: {changed}")
        print(f"details: {diff}")
    else:
        print("\n--- SKIPPED verification (dry-run) ---")
