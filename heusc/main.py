"""CLI entry point for HEUSC.

Usage:
    python -m heusc show                  # specs + effective config
    python -m heusc recommend             # recommended values
    python -m heusc get <key>             # read one setting
    python -m heusc set <key> <value>     # pin one setting
    python -m heusc reset [key|all]       # clear overrides
    python -m heusc path                  # config file path
    python -m heusc hands_demo            # v0: read screen + allowlisted action + verify
    python -m heusc serve                 # start the web UI

    python -m heusc memory dump           # recent episodic entries
    python -m heusc memory search "q"     # semantic search
    python -m heusc memory forget 30      # forget entries older than 30 days
    python -m heusc memory reset          # clear all memory

    python -m heusc phone start           # start phone companion
    python -m heusc phone stop            # stop phone companion
    python -m heusc phone status          # report phone status
    python -m heusc phone set-model S20+  # choose which phone is the agent
    python -m heusc phone test shell "ls" # send a test action

    python -m heusc home status           # report home status
    python -m heusc home lights [entity]  # turn on lights
    python -m heusc home lights_off [entity]
    python -m heusc home lock [entity]    # lock a door
    python -m heusc home unlock [entity]  # unlock a door
    python -m heusc home network          # network status
    python -m heusc home vpn              # VPN status/toggle intent

    python -m heusc proactivity status            # trigger summary
    python -m heusc proactivity add-trigger '<json>'
    python -m heusc proactivity run-once          # evaluate triggers once
    python -m heusc proactivity start             # start scheduler
    python -m heusc proactivity stop              # stop scheduler

    python -m heusc voice status                  # available STT/TTS backends
    python -m heusc voice ask "what time is it"   # text-mode voice turn
    python -m heusc voice say "hello"             # speak text aloud
    python -m heusc voice listen                  # capture one utterance
    python -m heusc voice run                     # one microphone turn
    python -m heusc voice wake                    # always-on wake phrase loop

    python -m heusc safety status                 # guardrails + kill switch state
    python -m heusc safety kill [reason]          # halt all actions
    python -m heusc safety resume                 # allow actions again
    python -m heusc safety audit [n]              # recent audit entries
    python -m heusc safety classify "rm -rf x"    # why an action would be gated

    python -m heusc brain status                  # router + backend availability
    python -m heusc brain ask "what is cron?"     # one model turn
    python -m heusc brain plan "lock the door"    # plan only (no execution)
    python -m heusc brain run "turn on the lights"  # plan + execute
"""
from __future__ import annotations

import argparse
import json
import sys

from .hands import cmd_hands
from .home import (
    cmd_home_lights_off,
    cmd_home_lights_on,
    cmd_home_lock_door,
    cmd_home_status,
    cmd_home_unlock_door,
    cmd_network_status,
    cmd_vpn_toggle,
)
from .memory import main as _memory_main
from .phone.config import (
    phone_set_model,
    phone_start,
    phone_status,
    phone_stop,
    phone_test_command,
)
from .proactivity import (
    _trigger_type_of,
    cmd_proactivity_add_trigger,
    cmd_proactivity_run_once,
    cmd_proactivity_status,
    proactivity_start,
    proactivity_stop,
)
from .settings import hardware, registry, store


def _print_hw(hw: hardware.Hardware) -> None:
    print(f"CPU      : {hw.cpu}")
    print(f"Cores    : {hw.physical_cores} physical / {hw.logical_cores} logical")
    print(f"RAM      : {hw.ram_gb} GB")
    print(f"GPU      : {hw.gpu}" + (f" ({hw.vram_gb} GB VRAM)" if hw.vram_gb else ""))
    print(f"Disk     : {hw.disk}")
    print(f"OS       : {hw.os}")


# --------------------------------------------------------------------------- #
# Settings commands
# --------------------------------------------------------------------------- #
def cmd_show(_: argparse.Namespace) -> int:
    hw = hardware.detect()
    values, _, sources = store.resolve()
    _print_hw(hw)
    print()
    current = None
    for setting in registry.SETTINGS:
        if setting.category != current:
            current = setting.category
            print(f"[{registry.CATEGORIES[current][0]}]")
        print(f"  {setting.key:32} = {values[setting.key]!r:>14}  ({sources[setting.key]})")
    return 0


def cmd_recommend(_: argparse.Namespace) -> int:
    hw = hardware.detect()
    _print_hw(hw)
    print()
    print("Recommended for this machine:")
    for key, value in hardware.recommend(hw).items():
        print(f"  {key:32} = {value!r}")
    return 0


def cmd_get(args: argparse.Namespace) -> int:
    values, _, _ = store.resolve()
    if args.key not in values:
        print(f"unknown key: {args.key}", file=sys.stderr)
        return 1
    print(values[args.key])
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    setting = registry.BY_KEY.get(args.key)
    if setting is None:
        print(f"unknown key: {args.key}", file=sys.stderr)
        return 1
    overrides = store.load_overrides()
    raw: object = args.value
    if setting.type == "bool":
        raw = args.value.lower() in ("1", "true", "yes", "on")
    overrides[setting.key] = store.coerce(setting, raw)
    store.save_overrides(overrides)
    print(f"{setting.key} = {overrides[setting.key]!r}  (pinned)")
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    if args.key in (None, "all"):
        store.reset_all()
        print("all overrides cleared — following hardware again")
    else:
        store.reset_key(args.key)
        print(f"{args.key} reset to auto")
    return 0


def cmd_path(_: argparse.Namespace) -> int:
    print(store.CONFIG_FILE)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    values, _, _ = store.resolve()
    host = args.host or values.get("ui.bind", "127.0.0.1")
    port = args.port or int(values.get("ui.port", 8420))
    print(f"HEUSC control plane -> http://{host}:{port}")
    # Run the proactivity scheduler and phone bridge alongside the control
    # plane so triggers fire and phone events are received while it's up.
    from . import safety
    from .phone import pc_bridge

    proactivity_start()
    bridge = pc_bridge.start_bridge()
    hotkey_ok = safety.start_hotkey_listener()
    print("Proactivity scheduler: running")
    print(f"Phone bridge: {'listening on ' + pc_bridge.PC_BIND_HOST + ':' + str(pc_bridge.PC_BIND_PORT) if bridge else 'failed to start'}")
    print(f"Kill switch hotkey: {'registered' if hotkey_ok else 'not registered (pip install keyboard, or set safety.kill_switch)'}")
    try:
        uvicorn.run("heusc.web.app:app", host=host, port=port, log_level="info")
    finally:
        proactivity_stop()
        pc_bridge.stop_bridge()
        safety.stop_hotkey_listener()
    return 0


# --------------------------------------------------------------------------- #
# Sub-command dispatch
# --------------------------------------------------------------------------- #
def _handle_phone_command(subcmd: str, extra: list[str]) -> int:
    """Handle the ``phone`` subcommand."""
    if subcmd == "start":
        phone_start()
    elif subcmd == "stop":
        phone_stop()
    elif subcmd == "status":
        phone_status()
    elif subcmd == "set-model":
        phone_set_model(extra[0] if extra else "")
    elif subcmd == "test":
        if len(extra) < 2:
            print("Usage: python -m heusc phone test <action> <parameter>")
            return 0
        phone_test_command(extra[0], extra[1])
    else:
        print(f"Unknown phone subcommand: {subcmd}")
        print("Usage: python -m heusc phone {start|stop|status|set-model|test}")
    return 0


def _handle_home_command(subcmd: str, extra: list[str]) -> int:
    """Handle the ``home`` subcommand."""
    entity_id = extra[0] if extra else ""
    if subcmd == "status":
        cmd_home_status()
    elif subcmd == "lights":
        # Support `home lights on|off` as shorthand for all lights, and
        # `home lights <entity_id>` to target a single light.
        if entity_id.lower() in ("on", "off"):
            cmd_home_lights_on("") if entity_id.lower() == "on" else cmd_home_lights_off("")
        else:
            cmd_home_lights_on(entity_id)
    elif subcmd == "lights_off":
        cmd_home_lights_off(entity_id)
    elif subcmd == "lock":
        cmd_home_lock_door(entity_id)
    elif subcmd == "unlock":
        cmd_home_unlock_door(entity_id)
    elif subcmd == "network":
        cmd_network_status()
    elif subcmd == "vpn":
        cmd_vpn_toggle()
    else:
        print(f"Unknown home subcommand: {subcmd}")
        print("Usage: python -m heusc home {status|lights|lights_off|lock|unlock|network|vpn}")
    return 0


def _handle_proactivity_command(subcmd: str, config_json: str = "") -> int:
    """Handle the ``proactivity`` subcommand."""
    if subcmd == "status":
        cmd_proactivity_status()
    elif subcmd == "run-once":
        cmd_proactivity_run_once()
    elif subcmd == "start":
        proactivity_start()
        print("Proactivity scheduler started")
    elif subcmd == "stop":
        proactivity_stop()
        print("Proactivity scheduler stopped")
    elif subcmd == "add-trigger":
        if not config_json:
            print("Usage: python -m heusc proactivity add-trigger '<json>'")
            return 1
        try:
            data = json.loads(config_json)
        except json.JSONDecodeError as e:
            print(f"Invalid JSON: {e}")
            return 1
        cmd_proactivity_add_trigger(_trigger_type_of(data), data)
    else:
        print(f"Unknown proactivity subcommand: {subcmd}")
        print("Usage: python -m heusc proactivity {status|add-trigger|run-once|start|stop}")
        return 1
    return 0


def _handle_voice_command(subcmd: str, extra: list[str]) -> int:
    """Handle the ``voice`` subcommand."""
    from . import voice

    text = " ".join(extra).strip()
    if subcmd == "status":
        voice.cmd_voice_status()
    elif subcmd == "say":
        voice.cmd_voice_say(text)
    elif subcmd == "listen":
        voice.cmd_voice_listen()
    elif subcmd in ("ask", "text"):
        voice.cmd_voice_ask(text)
    elif subcmd == "run":
        voice.cmd_voice_run()
    elif subcmd == "wake":
        voice.cmd_voice_wake()
    else:
        print(f"Unknown voice subcommand: {subcmd}")
        print("Usage: python -m heusc voice {status|say|listen|ask|run|wake}")
        return 1
    return 0


def _handle_safety_command(subcmd: str, extra: list[str]) -> int:
    """Handle the ``safety`` subcommand."""
    from . import safety

    text = " ".join(extra).strip()
    if subcmd == "status":
        safety.cmd_safety_status()
    elif subcmd == "kill":
        safety.cmd_safety_kill(text or "manual")
    elif subcmd in ("resume", "release"):
        safety.cmd_safety_resume()
    elif subcmd == "audit":
        try:
            limit = int(text) if text else 20
        except ValueError:
            print("Usage: python -m heusc safety audit [entries]")
            return 1
        safety.cmd_safety_audit(limit)
    elif subcmd in ("classify", "check"):
        if not text:
            print("Usage: python -m heusc safety classify <text>")
            return 1
        safety.cmd_safety_classify(text)
    else:
        print(f"Unknown safety subcommand: {subcmd}")
        print("Usage: python -m heusc safety {status|kill|resume|audit|classify}")
        return 1
    return 0


def _handle_brain_command(subcmd: str, extra: list[str]) -> int:
    """Handle the ``brain`` subcommand."""
    from . import brain

    text_args = [a for a in extra if a != "--dry-run"]
    text = " ".join(text_args).strip()
    dry_run = "--dry-run" in extra

    if subcmd == "status":
        brain.cmd_brain_status()
    elif subcmd in ("ask", "chat"):
        brain.cmd_brain_ask(text)
    elif subcmd == "plan":
        brain.cmd_brain_plan(text)
    elif subcmd in ("run", "do"):
        brain.cmd_brain_run(text, dry_run=dry_run)
    else:
        print(f"Unknown brain subcommand: {subcmd}")
        print("Usage: python -m heusc brain {status|ask|plan|run}")
        return 1
    return 0


# --------------------------------------------------------------------------- #
# Parser (for --help and the settings/serve commands)
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="heusc", description="HEUSC control plane")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("show", help="print specs and effective config").set_defaults(func=cmd_show)
    sub.add_parser("recommend", help="print recommended values").set_defaults(func=cmd_recommend)
    sub.add_parser("hands_demo", help="v0: read screen + allowlisted action + verify").set_defaults(func=cmd_hands)
    sub.add_parser("path", help="print config file path").set_defaults(func=cmd_path)

    p_get = sub.add_parser("get", help="read one setting")
    p_get.add_argument("key")
    p_get.set_defaults(func=cmd_get)

    p_set = sub.add_parser("set", help="pin one setting")
    p_set.add_argument("key")
    p_set.add_argument("value")
    p_set.set_defaults(func=cmd_set)

    p_reset = sub.add_parser("reset", help="clear overrides")
    p_reset.add_argument("key", nargs="?", default="all")
    p_reset.set_defaults(func=cmd_reset)

    p_serve = sub.add_parser("serve", help="start the web UI")
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)
    p_serve.set_defaults(func=cmd_serve)

    # These are dispatched before argparse, but registering them makes
    # `python -m heusc --help` list them.
    sub.add_parser("phone", help="phone companion (start|stop|status|set-model|test)")
    sub.add_parser("home", help="home control (status|lights|lights_off|lock|unlock|network|vpn)")
    sub.add_parser("memory", help="memory (dump|search|forget|reset)")
    sub.add_parser("proactivity", help="proactivity (status|add-trigger|run-once|start|stop)")
    sub.add_parser("voice", help="voice (status|say|listen|ask|run|wake)")
    sub.add_parser("safety", help="safety (status|kill|resume|audit|classify)")
    sub.add_parser("brain", help="brain (status|ask|plan|run)")

    return parser


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv

    # Windows consoles default to cp1252; the CLI prints UTF-8 text (arrows,
    # dashes, bullets in status lines). Never let an encoding error kill a run.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - not all streams are reconfigurable
            pass

    args_list = list(argv[1:])  # drop the program name
    if not args_list:
        build_parser().print_help()
        return 0

    command = args_list[0].lower()
    rest = args_list[1:]

    # Variable-arity subcommands are handled before argparse, using argv (not
    # the process-wide sys.argv) so programmatic calls work too.
    if command == "phone":
        if not rest:
            print("Usage: python -m heusc phone {start|stop|status|set-model|test}")
            return 0
        return _handle_phone_command(rest[0].lower(), rest[1:])

    if command == "home":
        if not rest:
            print("Usage: python -m heusc home {status|lights|lights_off|lock|unlock|network|vpn}")
            return 0
        return _handle_home_command(rest[0].lower(), rest[1:])

    if command == "proactivity":
        if not rest:
            print("Usage: python -m heusc proactivity {status|add-trigger|run-once|start|stop}")
            return 0
        return _handle_proactivity_command(rest[0].lower(), rest[1] if len(rest) > 1 else "")

    if command == "voice":
        if not rest:
            print("Usage: python -m heusc voice {status|say|listen|ask|run|wake}")
            return 0
        return _handle_voice_command(rest[0].lower(), rest[1:])

    if command == "safety":
        if not rest:
            print("Usage: python -m heusc safety {status|kill|resume|audit|classify}")
            return 0
        return _handle_safety_command(rest[0].lower(), rest[1:])

    if command == "brain":
        if not rest:
            print("Usage: python -m heusc brain {status|ask|plan|run}")
            return 0
        return _handle_brain_command(rest[0].lower(), rest[1:])

    if command == "memory":
        return _memory_main(rest)

    parser = build_parser()
    args = parser.parse_args(args_list)
    if getattr(args, "func", None) is not None:
        return args.func(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
