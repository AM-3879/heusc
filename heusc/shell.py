"""The intent surface - HEUSC's shell.

This is the chat-first view of the control plane: one input and one transcript.
It is deliberately thin. Every turn resolves to one of four things:

* a **command** (``/plan``, ``/run``, ``/ask``, ``/config``, ``/kill`` ...),
* an **answer** (informational goal, no action needed),
* a **plan** that auto-runs because every step is non-destructive,
* a **plan** that waits for explicit confirmation because a step is risky.

Nothing here talks to the OS directly: planning goes through
:mod:`heusc.brain`, execution through :func:`heusc.brain.run_plan`, and every
step passes :mod:`heusc.safety` on the way out. The shell only decides *what to
show* and *whether it may run unattended*.

The transcript is persisted as JSONL so the shell survives a restart, and can be
cleared with ``/clear`` or the ``Clear`` button.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

MAX_TRANSCRIPT = 200

HELP_TEXT = """\
Say what you want ("turn on the lights", "git status", "what's my IP").
Apps: /open [--beside] <file|URL>  /split <file|URL>  /term <cmd>
      /summarize <file|URL> [section N]  /apps  /pane <n>  /close [n]
      /context  /focus <n>
Follow-ups: "summarize it section 4"  "what does it say about pets"
            "section 7"  "close it"  "open <target> beside it"
Commands: /plan <goal>  /run <goal>  /ask <question>  /config  /audit
          /memory [query]  /kill [reason]  /resume  /clear  /manual"""

# Follow-up phrasing: these refer to whatever pane is open.
_DOC_REF = r"(?:it|that|this|the (?:document|doc|file|page|article|pdf))"
_SAY_RE = re.compile(rf"^what does {_DOC_REF} say(?: about (.+?))?\??$", re.IGNORECASE)
_FIND_RE = re.compile(
    rf"^(?:find|search(?: for)?|look for) (.+?) (?:in|inside) {_DOC_REF}\??$",
    re.IGNORECASE,
)
_BARE_FOCUS_RE = re.compile(
    r"^(?:and\s+|what about\s+)?(?:section|chapter|part|page)\s+([A-Za-z0-9.\-]+)\??$",
    re.IGNORECASE,
)
_CLOSE_REF_RE = re.compile(rf"^close {_DOC_REF}\??$", re.IGNORECASE)
_BESIDE_RE = re.compile(
    rf"^(?:open|show|view|read)\s+(.+?)\s+"
    rf"(?:beside|next to|alongside|side by side with)\s+{_DOC_REF}\??$",
    re.IGNORECASE,
)
# "open the manual control panel", "show system controls", "manual control".
_MANUAL_RE = re.compile(
    r"^(?:"
    r"(?:please\s+)?(?:open|show|bring up|display|pull up|give me)\s+"
    r"(?:me\s+)?(?:the\s+)?(?:manual|system)(?:\s+(?:controls?|panel)){0,2}"
    r"|(?:the\s+)?(?:manual|system)(?:\s+(?:controls?|panel)){1,2}"
    r")(?:\s*,?\s*please)?\??$",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #
def transcript_path() -> Path:
    override = os.environ.get("HEUSC_TRANSCRIPT_PATH")
    if override:
        return Path(override).expanduser()
    try:
        from .safety import DATA_DIR

        return DATA_DIR / "transcript.jsonl"
    except Exception:  # noqa: BLE001
        return Path.home() / ".local" / "share" / "heusc" / "transcript.jsonl"


def load_transcript(limit: int = MAX_TRANSCRIPT) -> List[Dict[str, Any]]:
    path = transcript_path()
    if not path.exists():
        return []
    entries: List[Dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return entries[-limit:]


def _append(entry: Dict[str, Any]) -> Dict[str, Any]:
    entry.setdefault("ts", time.strftime("%H:%M"))
    path = transcript_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:  # transparency must never break a turn
        logger.warning("Could not write transcript: %s", e)
    return entry


def clear_transcript() -> None:
    path = transcript_path()
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as e:
        logger.warning("Could not clear transcript: %s", e)


# --------------------------------------------------------------------------- #
# Turn logic
# --------------------------------------------------------------------------- #
def _entry(kind: str, text: str, **extra: Any) -> Dict[str, Any]:
    return _append({"kind": kind, "text": text, **extra})


def _app_turn(action: str, args: str, beside: bool = False) -> List[Dict[str, Any]]:
    """One app-capability turn: open, summarize, or run in the terminal."""
    from . import apps

    if action == "open":
        result = apps.open_target(args, beside=beside)
        if not result.get("ok"):
            return [_entry("note", result.get("error", "could not open that"))]
        pane = result["pane"]
        meta = f" ({pane['meta']})" if pane.get("meta") else ""
        where = " beside it" if beside else ""
        return [_entry("note", f"Opened {pane['title']} in the pane{where}{meta}.")]

    if action == "summarize":
        parsed = apps.parse_goal(f"summarize {args}") or {}
        target = parsed.get("target", args)
        focus = parsed.get("focus", "")
        result = apps.summarize(target, focus)
        if not result.get("ok"):
            return [_entry("note", result.get("error", "could not summarize that"))]
        return [
            _entry("note", f"Opened {result['pane']['title']} in the pane."),
            _answer(str(result["summary"]), result.get("backend", "?"), focus=focus),
        ]

    if action == "term":
        result = apps.run_terminal(args)
        if not result.get("ok") and result.get("error"):
            return [_entry("note", result["error"])]
        return [
            _entry(
                "note",
                f"Ran {args!r} — output is in the terminal pane"
                + ("" if result.get("ok") else " (non-zero exit)"),
            )
        ]

    return [_entry("note", f"Unknown app action: {action}")]


def _fmt_step(step: Dict[str, Any]) -> str:
    detail = (
        step.get("command")
        or step.get("text")
        or step.get("target")
        or step.get("url")
        or step.get("why")
        or ""
    )
    return f"{step.get('action', '?')}: {detail}" if detail else str(step.get("action", "?"))


def _risky(steps: List[Dict[str, Any]], goal: str = "") -> List[str]:
    """Risk kinds found across a plan's steps (empty = safe to auto-run)."""
    from . import safety

    kinds: List[str] = []
    blobs = [goal] if goal else []
    for step in steps:
        blob = " ".join(
            str(step.get(k, "")) for k in ("action", "command", "text", "target", "url", "why")
        ).replace("_", " ")
        blobs.append(blob)
    for blob in blobs:
        for kind in safety.classify(blob):
            if kind not in kinds:
                kinds.append(kind)
    return kinds


def _answer(text: str, backend: str, model: str | None = None, **extra: Any) -> Dict[str, Any]:
    return _entry("answer", text, backend=backend, model=model, **extra)


HISTORY_TURNS = 8
HISTORY_CHARS = 240


def _recall(goal: str, limit: int = 3) -> str:
    """Relevant past actions as prompt lines (empty when memory is quiet)."""
    try:
        from .memory import Memory

        hits = Memory().recall(goal, limit)
    except Exception as e:  # noqa: BLE001 - memory is optional
        logger.debug("Memory recall failed: %s", e)
        return ""
    lines: List[str] = []
    for hit in hits:
        ts = hit.get("ts") or 0
        day = time.strftime("%Y-%m-%d", time.localtime(ts))
        mark = "ok" if hit.get("success") else "failed"
        lines.append(
            f"{day} [{mark}] {hit.get('action', '?')} -> {str(hit.get('result', ''))[:120]}"
        )
    return "\n".join(lines)


def _remember_turn(goal: str, status: str, detail: str = "") -> None:
    """Record an executed plan so later turns can recall it."""
    if status not in ("ok", "failed"):
        return
    try:
        from .memory import Memory

        Memory().remember(goal, detail[:400], success=status == "ok", tag="shell")
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not record memory: %s", e)


def _history(limit: int = HISTORY_TURNS) -> str:
    """Recent turns as compact lines for a model prompt (never raises)."""
    entries = load_transcript()[-limit:]
    lines: List[str] = []
    for entry in entries:
        text = " ".join(str(entry.get("text", "")).split())
        if not text:
            continue
        kind = entry.get("kind")
        if kind == "user":
            lines.append(f"user: {text}")
        elif kind == "answer":
            lines.append(f"assistant: {text}")
        elif kind == "plan":
            status = entry.get("status", "planned")
            lines.append(f"assistant plan ({status}): {text}")
    return "\n".join(line[:HISTORY_CHARS] for line in lines)


def _pane_answer(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Render the result of a pane question/summary as an answer bubble."""
    if not result.get("ok"):
        return [_entry("note", result.get("error", "could not read that"))]
    text = result.get("summary") or result.get("answer") or ""
    return [_answer(str(text), result.get("backend", "?"))]


def _turn(goal: str, mode: str, echo_user: bool = True) -> List[Dict[str, Any]]:
    """Run one non-command turn and return the new transcript entries."""
    from . import brain, context

    history = _history()
    ctx = context.describe()
    memory = _recall(goal)

    if echo_user:
        _entry("user", goal)
    context.note_goal(goal)

    if mode == "ask":
        result = brain.chat(goal, context=ctx, history=history, memory=memory)
        return [_answer(str(result.get("reply", "")), result.get("backend", "?"), result.get("model"))]

    made = brain.plan(goal, context=ctx, history=history, memory=memory)
    steps = made.get("steps", [])
    backend = made.get("backend", "?")

    if len(steps) == 1 and steps[0].get("action") == "answer":
        return [_answer(str(steps[0].get("text", "")), backend)]

    entry = {
        "kind": "plan",
        "text": goal,
        "goal": goal,
        "backend": backend,
        "steps": steps,
        "results": [],
        "status": "planned",
    }

    if mode == "plan":
        return [_append(entry)]

    # /run or an automatic turn: execute only when nothing looks risky.
    if mode == "auto":
        kinds = _risky(steps, goal)
        if kinds:
            entry["status"] = "needs-confirmation"
            entry["risk"] = kinds
            return [_append(entry)]

    result = brain.run_plan(steps)
    entry["results"] = result.get("results", [])
    entry["status"] = "ok" if result.get("ok") else "failed"
    if result.get("error"):
        entry["error"] = str(result["error"])
    _remember_turn(
        goal,
        entry["status"],
        ", ".join(str(s.get("action", "?")) for s in steps),
    )
    return [_append(entry)]


def _classify_free_text(text: str) -> str:
    """Pick the turn mode for plain input.

    Always ``auto`` for now: the plan itself decides (an ``answer`` step is
    shown as a reply, safe steps run, risky steps wait for confirmation).
    """
    return "auto"


def run_confirmed(goal: str) -> List[Dict[str, Any]]:
    """Run a plan the user explicitly confirmed (no second user bubble)."""
    return _turn((goal or "").strip(), "run", echo_user=False)


def handle(text: str) -> List[Dict[str, Any]]:
    """Resolve one shell turn. Returns the entries appended to the transcript."""
    text = (text or "").strip()
    if not text:
        return []

    if text.startswith("/"):
        parts = text[1:].split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("help", "?"):
            return [_entry("note", HELP_TEXT)]
        if cmd == "clear":
            clear_transcript()
            return [_entry("note", "Transcript cleared.")]
        if cmd == "config":
            return [_entry("note", "Open /config to change preferences.", link="/config")]
        if cmd in ("manual", "controls"):
            from . import ui

            ui.request_manual()
            return [_entry("note", "Opening manual control.")]
        if cmd == "audit":
            from . import safety

            entries = safety.read_audit(int(arg) if arg.isdigit() else 10)
            if not entries:
                return [_entry("note", "No audited actions yet.")]
            lines = [
                f"{e.get('ts', '?')}  {'ok' if e.get('ok') else 'DENY'}  "
                f"{e.get('action', '?')}  {str(e.get('detail', ''))[:60]}"
                for e in entries[-10:]
            ]
            return [_entry("note", "\n".join(lines))]
        if cmd == "kill":
            from . import safety

            safety.engage(arg or "shell")
            return [_entry("note", f"Kill switch engaged{f' ({arg})' if arg else ''}. All actions blocked.")]
        if cmd == "resume":
            from . import safety

            was = safety.release()
            return [_entry("note", "Kill switch released." if was else "Kill switch was already released.")]
        if cmd in ("plan", "run", "ask"):
            if not arg:
                return [_entry("note", f"Usage: /{cmd} <text>")]
            if arg in ("lights on", "on"):
                arg = "turn on the lights"
            return _turn(arg, cmd)

        if cmd in ("open", "show", "view"):
            if not arg:
                return [_entry("note", "Usage: /open [--beside] <file or http(s) URL>")]
            beside = False
            for prefix in ("--beside ", "beside "):
                if arg.lower().startswith(prefix):
                    beside = True
                    arg = arg[len(prefix):].strip()
                    break
            if not arg:
                return [_entry("note", "Usage: /open [--beside] <file or http(s) URL>")]
            return _app_turn("open", arg, beside=beside)
        if cmd == "split":
            if not arg:
                return [_entry("note", "Usage: /split <file or http(s) URL>")]
            return _app_turn("open", arg, beside=True)
        if cmd in ("pane", "panes"):
            from . import apps

            layout = apps.layout()
            if not arg:
                if not layout["panes"]:
                    return [_entry("note", "No panes open.")]
                lines = [
                    f"{'*' if i == layout['focus'] else ' '}{i + 1}. "
                    f"{p['app']} · {p['title']}"
                    for i, p in enumerate(layout["panes"])
                ]
                return [_entry("note", "Panes\n" + "\n".join(lines))]
            if not arg.isdigit():
                return [_entry("note", "Usage: /pane <n>  (/pane lists them)")]
            result = apps.focus_pane(int(arg))
            if not result.get("ok"):
                return [_entry("note", result.get("error", "no such pane"))]
            return [_entry("note", f"Focused pane {int(arg)}: {result['pane']['title']}.")]
        if cmd in ("summarize", "summarise", "tldr"):
            if not arg:
                return [_entry("note", "Usage: /summarize <file or URL> [section N]")]
            return _app_turn("summarize", arg)
        if cmd in ("term", "terminal", "sh"):
            if not arg:
                return [_entry("note", "Usage: /term <allowlisted command>")]
            return _app_turn("term", arg)
        if cmd in ("close", "hide"):
            from . import apps

            index = int(arg) if arg.isdigit() else None
            had = bool(apps.layout()["panes"])
            apps.close_pane(index)
            return [_entry("note", "Pane closed." if had else "Nothing is open to close.")]
        if cmd in ("context", "ctx", "focus"):
            from . import context

            if cmd == "focus":
                from . import apps

                try:
                    index = int(arg) if arg else 1
                except ValueError:
                    return [_entry("note", "Usage: /focus <n>  (/context lists the stack)")]
                result = apps.reopen(index)
                if not result.get("ok"):
                    return [_entry("note", result.get("error", "could not reopen that"))]
                pane = result["pane"]
                return [_entry("note", f"Focused {pane['title']} ({pane['app']}).")]

            state = context.load()
            lines = [context.describe()]
            stack = context.recent()
            if stack:
                lines.append("Recent:")
                for i, item in enumerate(stack, 1):
                    marker = "*" if state.get("active") and item.get("source") == state["active"].get("source") else " "
                    lines.append(f" {marker}{i}. {item.get('app')} · {item.get('title')}")
            else:
                lines.append("Nothing opened yet.")
            return [_entry("note", "Context\n" + "\n".join(lines))]
        if cmd == "back":
            from . import apps

            result = apps.reopen(2)
            if not result.get("ok"):
                return [_entry("note", result.get("error", "nothing to go back to"))]
            pane = result["pane"]
            return [_entry("note", f"Back to {pane['title']} ({pane['app']}).")]
        if cmd == "memory":
            from .memory import Memory, recent_actions

            if arg:
                hits = Memory().recall(arg, 8)
                heading = f"Memory: {arg}"
            else:
                hits = recent_actions(8)
                heading = "Recent memory"
            if not hits:
                return [_entry("note", f"{heading}\n(nothing recorded yet)")]
            lines = [
                f"{time.strftime('%Y-%m-%d', time.localtime(h.get('ts') or 0))}  "
                f"{'ok' if h.get('success') else 'fail'}  {h.get('action', '?')}  "
                f"-> {str(h.get('result', ''))[:80]}"
                for h in hits
            ]
            return [_entry("note", heading + "\n" + "\n".join(lines))]
        if cmd in ("apps", "tools"):
            from . import apps

            lines = [
                f"{a['title']:10} {'ready' if a['available'] else 'unavailable'}  {a['description']}"
                for a in apps.registry()
            ]
            return [_entry("note", "Apps\n" + "\n".join(lines))]

        return [_entry("note", f"Unknown command: /{cmd}\n{HELP_TEXT}")]

    # Follow-ups about whatever is open: "what does it say about pets",
    # "find pets in the document", "close it", bare "section 7".
    from . import apps as apps_layer
    from . import context as ctx

    if _CLOSE_REF_RE.match(text):
        _entry("user", text)
        if ctx.active() is None:
            return [_entry("note", "Nothing is open to close.")]
        apps_layer.close_pane()
        return [_entry("note", "Pane closed.")]

    beside_match = _BESIDE_RE.match(text)
    if beside_match:
        _entry("user", text)
        return _app_turn("open", beside_match.group(1).strip(), beside=True)

    say = _SAY_RE.match(text)
    if say:
        _entry("user", text)
        current = ctx.current()
        if current is None:
            return [_entry("note", "Nothing is open yet - open a file or a page first.")]
        topic = (say.group(1) or "").strip()
        if topic:
            return _pane_answer(apps_layer.ask_pane(topic))
        return _pane_answer(apps_layer.summarize(current["source"], ""))

    find = _FIND_RE.match(text)
    if find:
        _entry("user", text)
        if ctx.current() is None:
            return [_entry("note", "Nothing is open yet - open a file or a page first.")]
        return _pane_answer(apps_layer.ask_pane(find.group(1)))

    bare = _BARE_FOCUS_RE.match(text)
    if bare:
        _entry("user", text)
        current = ctx.current()
        if current is None:
            return [_entry("note", "Nothing is open yet - open a file or a page first.")]
        return _app_turn("summarize", f"{current['source']} {text}")

    # Plain language: "open X" / "summarize X [section N]" are app capabilities.
    if _MANUAL_RE.match(text):
        _entry("user", text)
        from . import ui

        ui.request_manual()
        return [_entry("note", "Opening manual control.")]

    parsed = apps_layer.parse_goal(text)
    if parsed and parsed["capability"] == "open":
        _entry("user", text)
        return _app_turn("open", parsed["target"])
    if parsed and parsed["capability"] == "summarize":
        _entry("user", text)
        focus = parsed.get("focus", "")
        return _app_turn("summarize", f"{parsed['target']} {focus}".strip())

    return _turn(text, _classify_free_text(text))


def status() -> Dict[str, Any]:
    """Small header payload for the shell view."""
    from . import apps, brain, safety

    return {
        "brain": brain.status(),
        "safety": safety.status(),
        "apps": apps.registry(),
        "transcript": str(transcript_path()),
    }
