"""Brain layer for HEUSC - model router, planner, and execution loop.

This is the layer that turns a goal into actions. It has three parts:

1. **Router** (:func:`choose_backend`) - decides whether a request should go to
   the local model (Ollama) or a cloud model, based on the configured
   ``model.router`` policy and a cheap complexity estimate. It degrades
   gracefully: if no model is reachable, :func:`chat` falls back to the
   deterministic command router in :mod:`heusc.voice`.
2. **Planner** (:func:`plan`) - asks the chosen model for a small JSON plan, or
   falls back to a rule-based plan when the model is unavailable. Plans are
   validated against the action vocabulary and the shell allowlist before
   anything runs.
3. **Executor** (:func:`run_plan`) - runs each step through the existing action
   layer, so the safety gate (kill switch, denylist, confirmations, audit)
   applies to every step automatically.

Usage::

    python -m heusc brain status
    python -m heusc brain ask "explain what a cron expression is"
    python -m heusc brain plan "turn on the lights and lock the door"
    python -m heusc brain run  "turn on the lights and lock the door"

The planner never invents capabilities: a step is only executable if its action
is in :data:`PLAN_ACTIONS`. Shell steps must also pass the configured allowlist.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_LOCAL_URL = "http://127.0.0.1:11434"
DEFAULT_OPENAI_URL = "https://api.openai.com/v1"
DEFAULT_OLLAMA_CLOUD_URL = "https://ollama.com/v1"
GOOGLE_URL = "https://generativelanguage.googleapis.com/v1beta"
ANTHROPIC_URL = "https://api.anthropic.com/v1"

# The complete set of things a plan step may ask for.
PLAN_ACTIONS = frozenset(
    {
        "shell",
        "click",
        "type",
        "browser",
        "home_lights_on",
        "home_lights_off",
        "home_lock_door",
        "home_unlock_door",
        "network_vpn_toggle",
        "notify",
        "remember",
        "open",
        "manual",
        "answer",
        "done",
    }
)

SYSTEM_PROMPT = (
    "You are {name}, a concise local agent control plane running on the user's "
    "own computer. Answer directly and practically. Never claim you performed "
    "an action you did not perform. {tone}"
)

PLANNER_PROMPT = f"""You are the HEUSC planner. Turn the user's goal into the
smallest correct plan. Return ONLY a JSON object of the form:

{{"steps": [{{"action": "shell", "command": "git status", "why": "..."}}]}}

Allowed actions: {", ".join(sorted(PLAN_ACTIONS))}.
Rules:
- Use the fewest steps that accomplish the goal.
- Shell commands must use an allowed binary and be non-destructive.
- Use "home_lights_on"/"home_lights_off" for lights, "home_lock_door"/
  "home_unlock_door" for doors, "network_vpn_toggle" for VPN.
- Use "remember" with a "text" field to save a note to memory.
- Use "open" with a "target" (a file path or http(s) URL) to show a document in
  the pane. Add "beside": true to keep what is already open and place this next
  to it; omit it to replace the focused pane.
- Use "manual" when the user asks for direct system controls or the manual
  panel. It shows the switchboard (kill switch, settings, audit, memory).
- Use "answer" for purely informational goals that require no action.
- Never invent an action that is not in the list. Do not wrap the JSON in prose.
"""


# --------------------------------------------------------------------------- #
# Config helpers
# --------------------------------------------------------------------------- #
def _values() -> Dict[str, Any]:
    try:
        from .settings import store

        values, _, _ = store.resolve()
        return values
    except Exception:  # noqa: BLE001
        return {}


def _text(key: str, default: str = "") -> str:
    return str(_values().get(key, default) or default)


def _int(key: str, default: int) -> int:
    try:
        return int(_values().get(key, default))
    except (TypeError, ValueError):
        return default


def _float(key: str, default: float) -> float:
    try:
        return float(_values().get(key, default))
    except (TypeError, ValueError):
        return default


_PERSONA_TONES = {
    "calm": "Speak calmly and unhurriedly, in short complete sentences.",
    "direct": "Be blunt and brief. Skip pleasantries.",
    "neutral": "Be concise and even-toned.",
}


def _system_prompt() -> str:
    """The identity/tone prompt, rebuilt from config on every call."""
    name = _text("ai.name", "HEUSC").strip() or "HEUSC"
    persona = _text("ai.persona", "neutral").strip().lower()
    tone = _PERSONA_TONES.get(persona, _PERSONA_TONES["neutral"])
    return SYSTEM_PROMPT.format(name=name, tone=tone)


# --------------------------------------------------------------------------- #
# Backend availability + routing
# --------------------------------------------------------------------------- #
_LOCAL_CACHE: Dict[str, Any] = {"at": 0.0, "value": False, "ttl": 5.0}


def local_available(timeout: float = 1.0) -> bool:
    """True when Ollama is reachable at the configured base URL.

    Results are cached briefly so status panels can be rendered without probing
    the model server on every keystroke / page load.
    """
    now = time.monotonic()
    if now - _LOCAL_CACHE["at"] < _LOCAL_CACHE["ttl"]:
        return bool(_LOCAL_CACHE["value"])

    values = _values()
    if not values.get("model.local.enabled", True):
        _LOCAL_CACHE.update(at=now, value=False)
        return False
    if str(values.get("model.local.name", "")).strip().lower() == "none":
        _LOCAL_CACHE.update(at=now, value=False)
        return False
    url = _text("model.local.base_url", DEFAULT_LOCAL_URL).rstrip("/")
    try:
        import requests

        ok = requests.get(f"{url}/api/tags", timeout=timeout).ok
    except Exception:  # noqa: BLE001
        ok = False
    _LOCAL_CACHE.update(at=now, value=ok)
    return ok


def cloud_configured() -> bool:
    """True when a cloud provider and key (or a local OpenAI-compatible URL) are set."""
    values = _values()
    if not values.get("model.cloud.enabled", True):
        return False
    provider = _text("model.cloud.provider", "none").lower()
    if provider == "none":
        return False
    key = _text("model.cloud.api_key", "").strip()
    # A self-hosted OpenAI-compatible endpoint may not need a key.
    if provider in ("openai", "ollama-cloud") and _text("model.cloud.base_url", "").strip():
        return True
    return bool(key)


_COMPLEX_HINTS = re.compile(
    r"\b(plan|analy[sz]e|explain|why|compare|design|architect|debug|refactor|"
    r"summari[sz]e|research|write|draft|code|implement|step[- ]by[- ]step|"
    r"how do i|what is the best)\b",
    re.IGNORECASE,
)


def task_complexity(task: str) -> str:
    """Cheap, deterministic complexity estimate used by the auto router."""
    text = (task or "").strip()
    words = len(text.split())
    if _COMPLEX_HINTS.search(text) or words >= 40:
        return "complex"
    if words <= 6:
        return "simple"
    return "moderate"


def choose_backend(task: str = "", force: Optional[str] = None) -> Optional[str]:
    """Return ``"local"``, ``"cloud"``, or ``None`` for the given task."""
    mode = (force or _text("model.router", "auto")).lower()
    local_ok = local_available()
    cloud_ok = cloud_configured()

    if mode == "local":
        return "local" if local_ok else ("cloud" if cloud_ok else None)
    if mode == "cloud":
        return "cloud" if cloud_ok else ("local" if local_ok else None)

    # auto: send complex/unsure work to the cloud, keep short commands local.
    complexity = task_complexity(task)
    if complexity == "complex" and cloud_ok:
        return "cloud"
    if local_ok:
        return "local"
    if cloud_ok:
        return "cloud"
    return None


# --------------------------------------------------------------------------- #
# Model clients (stdlib-friendly: requests is already used by home.py)
# --------------------------------------------------------------------------- #
def _post_json(url: str, payload: Dict[str, Any], headers: Optional[Dict[str, str]] = None,
               timeout: int = 60) -> Dict[str, Any]:
    import requests

    response = requests.post(url, json=payload, headers=headers or {}, timeout=timeout)
    response.raise_for_status()
    return response.json()


def _local_chat(prompt: str, system: Optional[str] = None) -> str:
    system = system or _system_prompt()
    values = _values()
    url = _text("model.local.base_url", DEFAULT_LOCAL_URL).rstrip("/")
    model = _text("model.local.name", "qwen2.5:3b")
    payload = {
        "model": model,
        "stream": False,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "options": {"temperature": _float("model.local.temperature", 0.3)},
    }
    data = _post_json(f"{url}/api/chat", payload, timeout=_int("model.timeout", 60))
    return str(data.get("message", {}).get("content", ""))


def _cloud_chat(prompt: str, system: Optional[str] = None, json_mode: bool = False) -> str:
    system = system or _system_prompt()
    values = _values()
    provider = _text("model.cloud.provider", "openai").lower()
    model = _text("model.cloud.model", "gemini-2.5-flash")
    key = _text("model.cloud.api_key", "").strip()
    timeout = _int("model.timeout", 60)
    max_tokens = _int("model.max_tokens", 1024)
    base = _text("model.cloud.base_url", "").strip().rstrip("/")

    if provider in ("openai", "ollama-cloud"):
        if not base:
            base = (
                DEFAULT_OLLAMA_CLOUD_URL
                if provider == "ollama-cloud"
                else DEFAULT_OPENAI_URL
            )
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        payload: Dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        data = _post_json(f"{base}/chat/completions", payload, headers, timeout)
        return str(data["choices"][0]["message"]["content"])

    if provider == "google":
        url = f"{GOOGLE_URL}/models/{model}:generateContent?key={key}"
        generation: Dict[str, Any] = {
            "maxOutputTokens": max_tokens,
            "temperature": 0.3,
        }
        if json_mode:
            generation["responseMimeType"] = "application/json"
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": generation,
        }
        data = _post_json(url, payload, timeout=timeout)
        return str(data["candidates"][0]["content"]["parts"][0]["text"])

    if provider == "anthropic":
        url = f"{ANTHROPIC_URL}/messages"
        headers = {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
        }
        data = _post_json(url, payload, headers, timeout)
        return str(data["content"][0]["text"])

    raise RuntimeError(f"unknown cloud provider: {provider!r}")


def _augment(prompt: str, context: str = "", history: str = "", memory: str = "") -> str:
    """Prefix a task with working context, recent turns and recalled memory."""
    blocks = []
    if (context or "").strip():
        blocks.append("Current context:\n" + context.strip())
    if (memory or "").strip():
        blocks.append("Relevant past actions (memory):\n" + memory.strip())
    if (history or "").strip():
        blocks.append("Recent conversation (oldest first):\n" + history.strip())
    if not blocks:
        return prompt
    return "\n\n".join(blocks) + "\n\n" + prompt


def chat(
    text: str,
    force: Optional[str] = None,
    context: str = "",
    history: str = "",
    memory: str = "",
) -> Dict[str, Any]:
    """Send ``text`` to the chosen model, or fall back to the rule router."""
    backend = choose_backend(text, force)
    if backend is None:
        from . import voice

        reply, _result = voice.interpret(text)
        return {"backend": "rules", "reply": reply, "model": None}

    prompt = _augment(text, context, history, memory)
    try:
        if backend == "local":
            reply = _local_chat(prompt)
            model = _text("model.local.name", "qwen2.5:3b")
        else:
            reply = _cloud_chat(prompt)
            model = _text("model.cloud.model", "")
        if not reply.strip():
            raise RuntimeError("model returned an empty reply")
        return {"backend": backend, "reply": reply.strip(), "model": model}
    except Exception as e:  # noqa: BLE001 - never leave the user without an answer
        logger.error("Model call failed (%s): %s", backend, e)
        from . import voice

        reply, _result = voice.interpret(text)
        return {"backend": "rules", "reply": reply, "model": None, "error": str(e)}


# --------------------------------------------------------------------------- #
# Planning
# --------------------------------------------------------------------------- #
def _extract_json(text: str) -> Any:
    """Pull the first JSON object/array out of a model reply."""
    if not text or not text.strip():
        raise ValueError("empty model output")
    raw = text.strip()
    decoder = json.JSONDecoder()
    for i, ch in enumerate(raw):
        if ch not in "[{":
            continue
        try:
            obj, _end = decoder.raw_decode(raw[i:])
            return obj
        except json.JSONDecodeError:
            continue
    raise ValueError("no JSON found in model output")


def rule_plan(goal: str) -> List[Dict[str, Any]]:
    """Deterministic plan used when no model is available."""
    text = (goal or "").strip()
    low = text.lower()
    steps: List[Dict[str, Any]] = []

    if re.search(r"\blights?\s+on\b", low) or (
        "turn on" in low and "light" in low
    ):
        steps.append({"action": "home_lights_on", "why": "turn the lights on"})
    elif re.search(r"\blights?\s+off\b", low) or (
        "turn off" in low and "light" in low
    ):
        steps.append({"action": "home_lights_off", "why": "turn the lights off"})

    if "unlock" in low and "door" in low:
        steps.append({"action": "home_unlock_door", "why": "unlock the door"})
    elif re.search(r"\block\b", low) and "door" in low:
        steps.append({"action": "home_lock_door", "why": "lock the door"})

    if "vpn" in low and any(w in low for w in ("toggle", "connect", "disconnect")):
        steps.append({"action": "network_vpn_toggle", "why": "toggle the VPN"})

    if re.search(r"\b(?:manual|system)\b.*\b(?:controls?|panel)\b", low):
        steps.append({"action": "manual", "why": "open manual control"})

    match = re.match(r"^(?:remember|note)\s+(?:that\s+)?(.+)$", text, re.IGNORECASE)
    if match:
        steps.append(
            {"action": "remember", "text": match.group(1).strip(), "why": "save a note"}
        )

    match = re.match(r"^(?:run|execute|shell)\s+(.+)$", text, re.IGNORECASE)
    if match:
        steps.append(
            {"action": "shell", "command": match.group(1).strip(), "why": "run a command"}
        )

    if not steps:
        from . import voice

        reply, _result = voice.interpret(goal)
        steps.append({"action": "answer", "text": reply, "why": "informational goal"})

    return steps


def validate_plan(steps: Any) -> List[Dict[str, Any]]:
    """Validate and normalise a plan before execution."""
    values = _values()
    raw_allow = str(values.get("actions.shell_allowlist", "") or "").strip()
    if raw_allow:
        allowlist = {s.strip() for s in raw_allow.split(",") if s.strip()}
    else:
        # Match the action layer's built-in fallback.
        allowlist = {"ls", "cat", "find", "grep", "python3", "git", "curl"}
    max_steps = _int("actions.max_steps", 25)

    if not isinstance(steps, list) or not steps:
        raise ValueError("plan is empty")
    if len(steps) > max_steps:
        raise ValueError(f"plan has {len(steps)} steps; max is {max_steps}")

    clean: List[Dict[str, Any]] = []
    for index, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            raise ValueError(f"step {index} is not an object")
        action = str(step.get("action", "")).strip()
        if action not in PLAN_ACTIONS:
            raise ValueError(f"step {index}: unknown action {action!r}")
        item = dict(step)
        item["action"] = action

        if action == "shell":
            command = str(item.get("command", "")).strip()
            if not command:
                raise ValueError(f"step {index}: shell step has no command")
            binary = command.split()[0]
            if binary not in allowlist:
                raise ValueError(f"step {index}: {binary!r} is not in the shell allowlist")
            item["command"] = command

        if action == "open":
            target = str(item.get("target", "") or item.get("url", "")).strip()
            if not target:
                raise ValueError(f"step {index}: open step has no target")
            item["target"] = target

        clean.append(item)
    return clean


def _safe_rule_plan(goal: str) -> List[Dict[str, Any]]:
    """A rule plan that always validates; a rejection becomes a plain answer."""
    steps = rule_plan(goal)
    try:
        return validate_plan(steps)
    except ValueError as e:
        logger.warning("Rule plan rejected (%s)", e)
        return [{"action": "answer", "text": f"I can't do that: {e}"}]


def plan(
    goal: str,
    force: Optional[str] = None,
    context: str = "",
    history: str = "",
    memory: str = "",
) -> Dict[str, Any]:
    """Return ``{"steps", "backend"}`` using the model, falling back to rules."""
    backend = choose_backend(goal, force)
    if backend is not None:
        try:
            prompt = _augment(f"{PLANNER_PROMPT}\n\nGoal: {goal}", context, history, memory)
            if backend == "local":
                raw = _local_chat(prompt)
            else:
                raw = _cloud_chat(prompt, json_mode=True)
            obj = _extract_json(raw)
            steps = obj.get("steps") if isinstance(obj, dict) else obj
            return {"steps": validate_plan(steps), "backend": backend}
        except Exception as e:  # noqa: BLE001 - a bad plan must not break the run
            logger.warning("Model plan rejected (%s); using rule plan", e)
            return {"steps": _safe_rule_plan(goal), "backend": "rules", "error": str(e)}

    return {"steps": _safe_rule_plan(goal), "backend": "rules"}


# --------------------------------------------------------------------------- #
# Execution
# --------------------------------------------------------------------------- #
def execute_step(step: Dict[str, Any]) -> Dict[str, Any]:
    """Execute one validated step and return ``{"ok", "output"}``."""
    action = step["action"]

    if action in ("answer", "done"):
        return {"ok": True, "output": str(step.get("text", ""))}

    if action == "open":
        from . import apps

        result = apps.open_target(
            str(step.get("target", "")),
            beside=bool(step.get("beside")),
        )
        if not result.get("ok"):
            return {"ok": False, "output": str(result.get("error", "could not open"))}
        pane = result.get("pane", {})
        return {"ok": True, "output": f"opened {pane.get('title', step.get('target'))}"}

    if action in ("shell", "click", "type", "browser"):
        from .perception import take_action

        if action == "shell":
            command = f"shell {step.get('command', '')}"
        elif action == "type":
            command = f"type {step.get('text', '')}"
        elif action == "click":
            command = f"click {step.get('target', '')}"
        else:
            command = f"browser {step.get('url', step.get('target', ''))}"
        output = take_action(command, {})
        lowered = output.lower()
        blocked = any(marker in lowered for marker in ("denied", "blocked", "error", "timed out"))
        if action == "shell":
            ok = ("returncode: 0" in lowered) and not blocked
        else:
            ok = not blocked
        return {"ok": ok, "output": output}

    if action in (
        "home_lights_on",
        "home_lights_off",
        "home_lock_door",
        "home_unlock_door",
        "network_vpn_toggle",
        "notify",
    ):
        from .proactivity import execute_action

        payload = dict(step)
        payload["type"] = action
        if action == "notify" and not payload.get("message"):
            payload["message"] = step.get("why") or _text("ai.name", "HEUSC")
        ok = execute_action(payload)
        return {"ok": bool(ok), "output": "ok" if ok else "failed"}

    if action == "manual":
        from . import ui

        ui.request_manual()
        return {"ok": True, "output": "manual control open"}

    if action == "remember":
        try:
            from .memory import Memory

            Memory().remember(
                str(step.get("text", "")), "planned via brain", success=True, tag="brain"
            )
            return {"ok": True, "output": "remembered"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "output": f"memory error: {e}"}

    return {"ok": False, "output": f"unknown action: {action}"}


def run_plan(steps: Any, dry_run: bool = False, stop_on_error: bool = True) -> Dict[str, Any]:
    """Execute a plan step by step. Returns a structured result."""
    from . import safety

    try:
        clean = validate_plan(steps)
    except ValueError as e:
        return {"plan": [], "results": [], "ok": False, "error": str(e)}
    results: List[Dict[str, Any]] = []
    all_ok = True

    for index, step in enumerate(clean, start=1):
        label = step["action"]
        why = step.get("why", "")
        print(f"[{index}/{len(clean)}] {label}" + (f" - {why}" if why else ""))

        if dry_run:
            results.append({"step": step, "ok": True, "output": "[dry-run]"})
            print("    [dry-run] not executed")
            continue

        outcome = execute_step(step)
        safety.audit(f"brain:{label}", json.dumps(step, ensure_ascii=False)[:200],
                     str(outcome["output"])[:200], ok=outcome["ok"])
        results.append({"step": step, "ok": outcome["ok"], "output": outcome["output"]})
        print(f"    {'ok' if outcome['ok'] else 'FAILED'}: {str(outcome['output'])[:160]}")

        if not outcome["ok"]:
            all_ok = False
            if stop_on_error:
                print("    stopping after failure")
                break

    return {"plan": clean, "results": results, "ok": all_ok}


def run_goal(goal: str, force: Optional[str] = None, dry_run: bool = False) -> Dict[str, Any]:
    """Plan and execute ``goal`` in one call."""
    made = plan(goal, force)
    print(f"Plan ({made['backend']}, {len(made['steps'])} step(s)):")
    for i, step in enumerate(made["steps"], start=1):
        detail = step.get("command") or step.get("text") or step.get("url") or ""
        print(f"  {i}. {step['action']}" + (f": {detail}" if detail else ""))
    result = run_plan(made["steps"], dry_run=dry_run)
    result["backend"] = made["backend"]
    return result


# --------------------------------------------------------------------------- #
# Status + CLI
# --------------------------------------------------------------------------- #
def status() -> Dict[str, Any]:
    values = _values()
    return {
        "router": values.get("model.router", "auto"),
        "local_enabled": bool(values.get("model.local.enabled", True)),
        "local_model": values.get("model.local.name", ""),
        "local_url": values.get("model.local.base_url", DEFAULT_LOCAL_URL),
        "local_available": local_available(),
        "cloud_enabled": bool(values.get("model.cloud.enabled", True)),
        "cloud_provider": values.get("model.cloud.provider", "none"),
        "cloud_model": values.get("model.cloud.model", ""),
        "cloud_configured": cloud_configured(),
        "choice": choose_backend("status"),
    }


def cmd_brain_status() -> None:
    s = status()
    print("=== Brain Status ===")
    print(f"  Router          : {s['router']}")
    print(f"  Would use       : {s['choice'] or 'rules (no model reachable)'}")
    print(f"  Local model     : {s['local_model'] or '(none)'}")
    print(f"    enabled       : {s['local_enabled']}")
    print(f"    url           : {s['local_url']}")
    print(f"    reachable     : {s['local_available']}")
    print(f"  Cloud provider  : {s['cloud_provider']}")
    print(f"    model         : {s['cloud_model'] or '(none)'}")
    print(f"    enabled       : {s['cloud_enabled']}")
    print(f"    configured    : {s['cloud_configured']} (needs an API key or base_url)")


def cmd_brain_ask(text: str) -> None:
    if not text:
        print("Usage: python -m heusc brain ask <text>")
        return
    result = chat(text)
    tag = f"{result['backend']}:{result.get('model') or 'n/a'}"
    print(f"[HEUSC/{tag}] {result['reply']}")


def cmd_brain_plan(text: str) -> None:
    if not text:
        print("Usage: python -m heusc brain plan <goal>")
        return
    made = plan(text)
    print(f"Plan ({made['backend']}):")
    print(json.dumps({"steps": made["steps"]}, indent=2, ensure_ascii=False))


def cmd_brain_run(text: str, dry_run: bool = False) -> None:
    if not text:
        print("Usage: python -m heusc brain run [--dry-run] <goal>")
        return
    result = run_goal(text, dry_run=dry_run)
    print(f"\nResult: {'ok' if result['ok'] else 'FAILED'} "
          f"({len(result['results'])} step(s), backend={result['backend']})")
