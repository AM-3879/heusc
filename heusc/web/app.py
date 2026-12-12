"""The HEUSC control plane: a chat-first shell plus the settings page.

Run with:  python -m heusc serve
Then open: http://127.0.0.1:8420

``/`` is the intent surface (a conversation). ``/config`` is the classic
settings form, kept for precise control over every knob.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import apps as apps_layer
from .. import brain as brain_layer
from .. import safety, shell, ui
from ..settings import hardware, registry, store

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE / "templates"))

# First-boot / setup state, kept beside the kill switch and audit log.
def _setup_flag() -> Path:
    override = os.environ.get("HEUSC_SETUP_PATH")
    if override:
        return Path(override)
    return safety.DATA_DIR / "setup.json"


def setup_complete() -> bool:
    flag = _setup_flag()
    try:
        data = json.loads(flag.read_text(encoding="utf-8"))
        return bool(data.get("done"))
    except (OSError, json.JSONDecodeError):
        return False


def mark_setup_complete() -> None:
    flag = _setup_flag()
    try:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text(json.dumps({"done": True}), encoding="utf-8")
    except OSError:  # pragma: no cover - best effort
        pass


app = FastAPI(title="HEUSC Control Plane", version="0.2.0")
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")


def _safe_back(value: str, default: str = "/") -> str:
    """Only allow local absolute paths as a redirect target."""
    target = (value or "").strip()
    if target.startswith("/") and not target.startswith("//"):
        return target
    return default


# --------------------------------------------------------------------------- #
# Shell (the intent surface)
# --------------------------------------------------------------------------- #
def _shell_context(request: Request) -> dict[str, Any]:
    values, _, _ = store.resolve()
    return {
        "request": request,
        "entries": shell.load_transcript(),
        "theme": values.get("ui.theme", "dark"),
        "ai_name": values.get("ai.name", "HEUSC"),
        "knob_count": len(registry.SETTINGS),
        "shell": shell.status(),
        "pane": apps_layer.current_pane(),
        "pane_layout": apps_layer.layout(),
        "hw": hardware.detect(),
        "manual": request.query_params.get("manual") == "1",
        "arriving": request.query_params.get("arrive") == "1",
    }


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    if not setup_complete():
        return RedirectResponse("/boot", status_code=303)
    return templates.TemplateResponse(request, "shell.html", _shell_context(request))


@app.get("/boot", response_class=HTMLResponse)
def boot(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "boot.html")


@app.get("/setup", response_class=HTMLResponse)
def setup(request: Request) -> HTMLResponse:
    values, _, _ = store.resolve()
    return templates.TemplateResponse(request, "setup.html", {
        "ai_name": values.get("ai.name", "HEUSC"),
        "language": values.get("ui.language", "en"),
    })


@app.get("/api/first-boot")
def api_first_boot() -> JSONResponse:
    return JSONResponse({"needs_setup": not setup_complete()})


_PERSONAS = {"neutral", "calm", "direct"}
_SAFETY_MODES = {"balanced", "strict"}


@app.post("/api/setup/complete")
async def api_setup_complete(request: Request) -> JSONResponse:
    """Persist the wizard's answers, then mark first boot done.

    Only the keys the wizard actually asks about are accepted. Values that
    match the hardware recommendation are not pinned, so the config keeps
    following the machine until the user deliberately deviates.
    """
    try:
        payload = await request.json()
    except (ValueError, json.JSONDecodeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    changes: dict[str, Any] = {}

    language = str(payload.get("language") or "").strip()[:16]
    if language and all(ch.isalnum() or ch in "-_" for ch in language):
        changes["ui.language"] = language

    name = " ".join(str(payload.get("ai_name") or "").split())[:40]
    if name:
        changes["ai.name"] = name

    persona = str(payload.get("persona") or "").strip().lower()
    if persona in _PERSONAS:
        changes["ai.persona"] = persona

    safety_mode = str(payload.get("safety_mode") or "").strip().lower()
    if safety_mode in _SAFETY_MODES:
        changes["safety.confirm_always"] = safety_mode == "strict"

    if changes:
        store.save_values(changes)
    mark_setup_complete()
    return JSONResponse({"ok": True, "saved": sorted(changes)})


@app.post("/say")
def say(text: str = Form("")) -> RedirectResponse:
    try:
        shell.handle(text)
    except Exception as e:  # noqa: BLE001 - the shell must always answer
        shell._entry("note", f"error: {e}")
    target = "/?manual=1" if ui.consume_manual() else "/"
    return RedirectResponse(target, status_code=303)


@app.post("/shell/run")
def shell_run(goal: str = Form("")) -> RedirectResponse:
    """Execute a plan the shell flagged as needing confirmation."""
    goal = (goal or "").strip()
    if goal:
        try:
            shell.run_confirmed(goal)
        except Exception as e:  # noqa: BLE001
            shell._entry("note", f"error: {e}")
    target = "/?manual=1" if ui.consume_manual() else "/"
    return RedirectResponse(target, status_code=303)


@app.post("/shell/clear")
def shell_clear() -> RedirectResponse:
    shell.clear_transcript()
    return RedirectResponse("/", status_code=303)


# --------------------------------------------------------------------------- #
# Panes (apps as tools)
# --------------------------------------------------------------------------- #
@app.post("/pane/close")
def pane_close(index: int = Form(0)) -> RedirectResponse:
    apps_layer.close_pane(index or None)
    return RedirectResponse("/", status_code=303)


@app.post("/pane/focus")
def pane_focus(index: int = Form(1)) -> RedirectResponse:
    apps_layer.focus_pane(index)
    return RedirectResponse("/", status_code=303)


@app.post("/pane/summarize")
def pane_summarize(source: str = Form(""), focus: str = Form("")) -> RedirectResponse:
    source = (source or "").strip()
    focus = (focus or "").strip()
    if source:
        try:
            result = apps_layer.summarize(source, focus)
            if result.get("ok"):
                shell._entry(
                    "answer",
                    str(result["summary"]),
                    backend=result.get("backend", "?"),
                    focus=focus,
                )
            else:
                shell._entry("note", result.get("error", "could not summarize that"))
        except Exception as e:  # noqa: BLE001
            shell._entry("note", f"error: {e}")
    return RedirectResponse("/", status_code=303)


# --------------------------------------------------------------------------- #
# Settings (the config view)
# --------------------------------------------------------------------------- #
def _config_context(request: Request, saved: str = "") -> dict:
    hw = hardware.detect()
    values, recommended, sources = store.resolve()

    groups: dict[str, dict] = {}
    for cid, (title, desc) in registry.CATEGORIES.items():
        groups[cid] = {"title": title, "desc": desc, "settings": []}
    for setting in registry.SETTINGS:
        groups[setting.category]["settings"].append(setting)

    return {
        "request": request,
        "groups": groups,
        "values": values,
        "sources": sources,
        "recommended": recommended,
        "hw": hw,
        "saved": saved,
        "theme": values.get("ui.theme", "dark"),
        "config_file": str(store.CONFIG_FILE),
        "safety": safety.status(),
    }


@app.get("/config", response_class=HTMLResponse)
def config(request: Request, saved: str = "") -> HTMLResponse:
    return templates.TemplateResponse(request, "settings.html", _config_context(request, saved))


@app.post("/save")
async def save(request: Request) -> RedirectResponse:
    form = await request.form()
    store.save_from_form(form)
    return RedirectResponse("/config?saved=Preferences+saved", status_code=303)


@app.post("/reset/{key}")
async def reset_one(key: str) -> RedirectResponse:
    store.reset_key(key)
    return RedirectResponse("/config?saved=Reset+to+auto", status_code=303)


@app.post("/reset-all")
async def reset_everything() -> RedirectResponse:
    store.reset_all()
    return RedirectResponse("/config?saved=All+reset+to+auto", status_code=303)


# --------------------------------------------------------------------------- #
# Safety
# --------------------------------------------------------------------------- #
@app.post("/safety/kill")
def safety_kill(back: str = Form("/")) -> RedirectResponse:
    safety.engage("web control plane")
    return RedirectResponse(_safe_back(back), status_code=303)


@app.post("/safety/resume")
def safety_resume(back: str = Form("/")) -> RedirectResponse:
    safety.release()
    return RedirectResponse(_safe_back(back), status_code=303)


@app.get("/api/safety")
def api_safety() -> JSONResponse:
    return JSONResponse(safety.status())


@app.get("/api/audit")
def api_audit(limit: int = 20) -> JSONResponse:
    return JSONResponse({"path": str(safety.audit_path()), "entries": safety.read_audit(limit)})


@app.get("/api/brain")
def api_brain() -> JSONResponse:
    return JSONResponse(brain_layer.status())


@app.get("/api/shell")
def api_shell() -> JSONResponse:
    return JSONResponse({"status": shell.status(), "entries": shell.load_transcript()})


# --------------------------------------------------------------------------- #
# Voice (browser microphone -> transcript)
# --------------------------------------------------------------------------- #
@app.post("/api/voice/hear")
async def api_voice_hear(request: Request) -> JSONResponse:
    """Transcribe a short WAV recorded by the browser.

    This is called only on a deliberate tap, never in the background. When no
    STT backend is installed the response says so plainly; the shell keeps the
    orb reactive and the user can type instead.
    """
    from .. import voice

    values, _, _ = store.resolve()
    if str(values.get("voice.stt_backend", "auto")).lower() == "none":
        return JSONResponse({"ok": False, "transcript": None,
                             "reason": "voice input is switched off"})

    body = await request.body()
    if not body:
        return JSONResponse({"ok": False, "transcript": None, "reason": "no audio"})
    if len(body) > 12 * 1024 * 1024:
        return JSONResponse({"ok": False, "transcript": None, "reason": "recording too long"})

    fd, path = tempfile.mkstemp(prefix="heusc-voice-", suffix=".wav")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(body)
        transcript = voice.transcribe_file(path)
    except Exception:  # noqa: BLE001 - voice must never take down the shell
        transcript = None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

    if not transcript:
        return JSONResponse({"ok": False, "transcript": None,
                             "reason": "can’t hear that — voice input isn’t installed"})
    return JSONResponse({"ok": True, "transcript": transcript})


# --------------------------------------------------------------------------- #
# API: config + hardware
# --------------------------------------------------------------------------- #
@app.get("/api/config")
def api_config() -> JSONResponse:
    values, recommended, sources = store.resolve()
    return JSONResponse(
        {
            "values": values,
            "recommended": recommended,
            "sources": sources,
            "hardware": hardware.detect().as_dict(),
            "config_file": str(store.CONFIG_FILE),
        }
    )


@app.get("/api/hardware")
def api_hardware() -> JSONResponse:
    return JSONResponse(hardware.detect().as_dict())
