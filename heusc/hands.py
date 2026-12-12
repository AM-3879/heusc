"""Hands (PC) — action layer entry points, wired to the config registry.

Run with:  python -m heusc hands_demo
or import from another module.
"""

from __future__ import annotations

import sys
from pathlib import Path

from .settings import hardware, registry, store
from . import perception


def hands_demo() -> None:
    """One-shot demo: read screen, try a dry-run action, show verification logic.

    This is the v0 "Eyes + Hands" minimum — no planner, no memory,
    just: perceive → act (dry) → verify.
    """
    hw = hardware.detect()
    print(f"[hands] running on {hw.ram_gb} GB RAM, OS={hw.os}")

    # 1. read the current screen
    before = perception.read_screen()
    print("\n--- SCREEN BEFORE ---")
    print(before[:600])

    # 2. try a dry-run action
    from .settings import store as sstore
    values, _, _ = sstore.resolve()
    dry = bool(values.get("actions.dry_run", True))
    print(f"\n--- ACTION (dry-run={dry}) ---")

    # Pick an allowlisted action based on what's configured
    allowed = values.get("actions.shell_allowlist", "ls,cat,find,grep,python3,git,curl")
    allowed = [a.strip() for a in allowed.split(",") if a.strip()]

    # Choose an action from the allowlist — try it and report whatever happens.
    # On Windows some binaries (e.g. `ls`) won't exist; we simply surface the error.
    action_cmd = "ls /tmp"
    cmd_str = f"shell {action_cmd}"
    result = perception.take_action(cmd_str, {})

    print(result)

    # 3. verify (only if not dry-run)
    if not dry:
        changed, diff = perception.verify_action(before)
        print(f"\n--- VERIFICATION ---")
        print(f"screen changed: {changed}")
        print(f"details: {diff}")
    else:
        print("\n--- SKIPPED verification (dry-run) ---")

    # 4. show the effective config
    print(f"\n--- ALLOWED COMMANDS (from config) ---")
    print(f"  {', '.join(allowed)}")
    print(f"  gui_enabled: {values.get('actions.gui_enabled')}")
    print(f"  browser_enabled: {values.get('actions.browser_enabled')}")
    print(f"  max_steps: {values.get('actions.max_steps')}")


def cmd_hands(_: list[str]) -> int:
    """CLI entry: python -m heusc hands_demo"""
    hands_demo()
    return 0


# ------------------------------------------------------------------------- #
# Quick smoke test when run directly
# ------------------------------------------------------------------------- #
if __name__ == "__main__":
    sys.exit(cmd_hands(sys.argv[1:]))
