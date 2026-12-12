"""Voice layer for HEUSC - wake word, speech-to-text, and text-to-speech.

This closes the loop between the user's voice and the rest of the control
plane. It is deliberately dependency-light and degrades gracefully:

- **TTS**: pyttsx3 (offline, cross-platform) -> the OS voice
  (Windows SAPI via PowerShell, macOS ``say``, Linux espeak/spd-say) -> a
  printed caption in the terminal.
- **STT**: ``speech_recognition`` (Google / offline Sphinx) -> Vosk (offline,
  needs a model path) -> unavailable (a clear message is returned).

The command router (:func:`interpret`) is deterministic and safe. It maps
spoken phrases onto existing capabilities (home control, memory, status,
shell) so the whole layer is testable without a microphone via
:func:`handle_text`.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Configuration helpers
# --------------------------------------------------------------------------- #
def _values() -> Dict[str, Any]:
    try:
        from .settings import store

        values, _, _ = store.resolve()
        return values
    except Exception:  # noqa: BLE001 - voice must never take down the CLI
        return {}


def _text(key: str, default: str) -> str:
    return str(_values().get(key, default))


def _num(key: str, default: Any, cast=float):
    try:
        return cast(_values().get(key, default))
    except (TypeError, ValueError):
        return default


_PERSONA_RATE = {"neutral": 170, "calm": 150, "direct": 190}


def _speech_rate() -> int:
    """Words per minute: an explicit voice.rate wins, else the persona sets it."""
    try:
        from .settings import store

        values, _, sources = store.resolve()
    except Exception:  # noqa: BLE001
        values, sources = {}, {}
    if sources.get("voice.rate") == "custom":
        try:
            return int(values.get("voice.rate", 170))
        except (TypeError, ValueError):
            pass
    persona = str(values.get("ai.persona", "neutral")).lower()
    return _PERSONA_RATE.get(persona, 170)


def is_enabled() -> bool:
    """True when the voice interface is switched on in config."""
    return bool(_values().get("voice.enabled", False))


def wake_phrase() -> str:
    """The configured wake phrase, lower-cased."""
    return _text("perception.wake_word_phrase", "hey heusc").lower().strip()


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _system_voice_available() -> bool:
    system = platform.system()
    if system == "Windows":
        return shutil.which("powershell") is not None or shutil.which("pwsh") is not None
    if system == "Darwin":
        return shutil.which("say") is not None
    return any(shutil.which(bin) for bin in ("espeak-ng", "espeak", "spd-say"))


# --------------------------------------------------------------------------- #
# Text-to-speech
# --------------------------------------------------------------------------- #
def _speak_pyttsx3(text: str) -> bool:
    try:
        import pyttsx3  # type: ignore
    except Exception:  # noqa: BLE001
        return False
    try:
        engine = pyttsx3.init()
        engine.setProperty("rate", _speech_rate())
        engine.setProperty("volume", max(0.0, min(1.0, float(_num("voice.volume", 1.0)))))
        engine.say(text)
        engine.runAndWait()
        return True
    except Exception as e:  # noqa: BLE001
        logger.error("pyttsx3 TTS failed: %s", e)
        return False


def _speak_system(text: str) -> bool:
    system = platform.system()
    try:
        if system == "Darwin" and shutil.which("say"):
            subprocess.run(["say", text], check=True, timeout=60)
            return True

        if system == "Windows":
            shell = shutil.which("pwsh") or shutil.which("powershell")
            if not shell:
                return False
            # Map words-per-minute (~170 baseline) onto SAPI's -10..10 range.
            rate = _speech_rate()
            sapi_rate = max(-10, min(10, round((rate - 170) / 15)))
            script = (
                "Add-Type -AssemblyName System.Speech"
                "; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer"
                f"; $s.Rate = {sapi_rate}"
                "; $t = [Console]::In.ReadToEnd()"
                "; if ($t) { $s.Speak($t) }"
            )
            subprocess.run(
                [shell, "-NoProfile", "-Command", script],
                input=text,
                text=True,
                check=True,
                timeout=60,
            )
            return True

        for binary in ("espeak-ng", "espeak", "spd-say"):
            if shutil.which(binary):
                subprocess.run([binary, text], check=True, timeout=60)
                return True
    except (OSError, subprocess.SubprocessError) as e:
        logger.error("system TTS failed: %s", e)
    return False


def speak(text: str, force: bool = False) -> bool:
    """Speak ``text`` with the best available backend.

    Always prints a caption; only produces audio when voice is enabled (or
    ``force`` is set). Returns True if audio was actually produced.
    """
    text = (text or "").strip()
    if not text:
        return False

    print(f"[{_text('ai.name', 'HEUSC') or 'HEUSC'}] {text}")

    if not force and not is_enabled():
        return False

    backend = _text("voice.tts_backend", "auto").lower()
    if backend == "none":
        return False
    if backend in ("auto", "pyttsx3") and _speak_pyttsx3(text):
        return True
    if backend in ("auto", "system") and _speak_system(text):
        return True
    return False


# --------------------------------------------------------------------------- #
# Speech-to-text
# --------------------------------------------------------------------------- #
def _stt_speech_recognition(seconds: float) -> Optional[str]:
    try:
        import speech_recognition as sr  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    try:
        recognizer = sr.Recognizer()
        with sr.Microphone() as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.3)
            audio = recognizer.listen(source, timeout=seconds, phrase_time_limit=seconds)
        try:
            return recognizer.recognize_google(audio)
        except Exception:  # noqa: BLE001 - fall back to offline Sphinx if present
            try:
                return recognizer.recognize_sphinx(audio)
            except Exception:  # noqa: BLE001
                return None
    except Exception as e:  # noqa: BLE001
        logger.error("speech_recognition STT failed: %s", e)
        return None


def _stt_vosk(seconds: float) -> Optional[str]:
    try:
        import sounddevice as sd  # type: ignore
        import vosk  # type: ignore
    except Exception:  # noqa: BLE001
        return None

    model_path = _text("voice.vosk_model", "") or os.environ.get("HEUSC_VOSK_MODEL", "")
    if not model_path or not Path(model_path).exists():
        logger.error("vosk model path not set (voice.vosk_model / HEUSC_VOSK_MODEL)")
        return None

    try:
        model = vosk.Model(model_path)
        recognizer = vosk.KaldiRecognizer(model, 16000)
        data = sd.rec(int(seconds * 16000), samplerate=16000, channels=1, dtype="int16")
        sd.wait()
        recognizer.AcceptWaveform(data.tobytes())
        return json.loads(recognizer.Result()).get("text") or None
    except Exception as e:  # noqa: BLE001
        logger.error("vosk STT failed: %s", e)
        return None


def listen(seconds: Optional[float] = None) -> Optional[str]:
    """Capture one utterance and return the transcript (or None)."""
    if seconds is None:
        seconds = float(_num("voice.listen_seconds", 5.0))
    backend = _text("voice.stt_backend", "auto").lower()
    if backend == "none":
        return None

    if backend in ("auto", "speech_recognition"):
        transcript = _stt_speech_recognition(seconds)
        if transcript:
            return transcript
    if backend in ("auto", "vosk"):
        transcript = _stt_vosk(seconds)
        if transcript:
            return transcript
    return None


def _stt_file_speech_recognition(path: str) -> Optional[str]:
    try:
        import speech_recognition as sr  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    try:
        recognizer = sr.Recognizer()
        with sr.AudioFile(path) as source:
            audio = recognizer.record(source)
        try:
            return recognizer.recognize_google(audio)
        except Exception:  # noqa: BLE001 - offline fallback when Sphinx exists
            try:
                return recognizer.recognize_sphinx(audio)
            except Exception:  # noqa: BLE001
                return None
    except Exception as e:  # noqa: BLE001
        logger.error("speech_recognition file STT failed: %s", e)
        return None


def _stt_file_vosk(path: str) -> Optional[str]:
    try:
        import wave

        import vosk  # type: ignore
    except Exception:  # noqa: BLE001
        return None

    model_path = _text("voice.vosk_model", "") or os.environ.get("HEUSC_VOSK_MODEL", "")
    if not model_path or not Path(model_path).exists():
        logger.error("vosk model path not set (voice.vosk_model / HEUSC_VOSK_MODEL)")
        return None

    try:
        with wave.open(path, "rb") as wf:
            recognizer = vosk.KaldiRecognizer(vosk.Model(model_path), wf.getframerate())
            while True:
                data = wf.readframes(4000)
                if not data:
                    break
                recognizer.AcceptWaveform(data)
            return json.loads(recognizer.FinalResult()).get("text") or None
    except Exception as e:  # noqa: BLE001
        logger.error("vosk file STT failed: %s", e)
        return None


def transcribe_file(path: str) -> Optional[str]:
    """Transcribe an uploaded recording (WAV) with the configured backends.

    Used by the web shell: the browser records a short utterance and posts it,
    so the microphone can live on the phone or the kiosk rather than on the
    server. Returns None when no backend can decode the audio.
    """
    if not path or not Path(path).exists():
        return None
    backend = _text("voice.stt_backend", "auto").lower()
    if backend == "none":
        return None

    if backend in ("auto", "speech_recognition"):
        transcript = _stt_file_speech_recognition(path)
        if transcript:
            return transcript
    if backend in ("auto", "vosk"):
        transcript = _stt_file_vosk(path)
        if transcript:
            return transcript
    return None


# --------------------------------------------------------------------------- #
# Command routing
# --------------------------------------------------------------------------- #
def _reply_lights(on: bool) -> Tuple[str, Dict[str, Any]]:
    from . import home

    if not home.is_configured():
        return ("Home Assistant isn't configured yet.", {"intent": "lights", "configured": False})
    lights = home.get_ha_config().get("entities", {}).get("lights", [])
    if not lights:
        return ("No lights are configured.", {"intent": "lights", "configured": True, "total": 0})
    fn = home.turn_on_light if on else home.turn_off_light
    ok = sum(1 for eid in lights if fn(eid))
    word = "on" if on else "off"
    return (f"Turned {word} {ok} of {len(lights)} lights.",
            {"intent": "lights", "on": on, "ok": ok, "total": len(lights)})


def _reply_lock(unlock: bool) -> Tuple[str, Dict[str, Any]]:
    from . import home

    if not home.is_configured():
        return ("Home Assistant isn't configured yet.", {"intent": "lock", "configured": False})
    locks = home.get_ha_config().get("entities", {}).get("locks", [])
    target = locks[0] if locks else ""
    if not target:
        return ("No locks are configured.", {"intent": "lock", "configured": True})
    fn = home.unlock_door if unlock else home.lock_door
    ok = fn(target)
    verb = "Unlocked" if unlock else "Locked"
    reply = f"{verb} {target}." if ok else f"Failed to {'unlock' if unlock else 'lock'} {target}."
    return (reply, {"intent": "lock", "unlock": unlock, "ok": ok})


def _reply_status() -> Tuple[str, Dict[str, Any]]:
    from . import home

    if not home.is_configured():
        return ("Home Assistant isn't configured yet.", {"intent": "status", "configured": False})
    status = home.get_home_status()
    lights_on = sum(1 for info in status["lights"].values() if info.get("state") == "on")
    locked = sum(1 for info in status["locks"].values() if info.get("state") == "locked")
    return (
        f"{lights_on} lights on, {locked} of {len(status['locks'])} locks locked.",
        {"intent": "status", "lights_on": lights_on, "locks_locked": locked},
    )


def interpret(text: str) -> Tuple[str, Dict[str, Any]]:
    """Map a spoken phrase to a reply + action result (no audio side effects)."""
    raw = (text or "").strip()
    phrase = wake_phrase()
    # Strip the wake phrase once, from the original text, so every intent
    # (including regex-based ones like "remember ...") sees the bare command.
    if phrase and raw.lower().startswith(phrase):
        raw = raw[len(phrase):].strip()
    low = raw.lower()

    # Stop / cancel
    if low in ("stop", "cancel", "never mind", "nevermind", "shut up", "quiet"):
        return ("Stopping.", {"intent": "stop"})

    # Time / date
    if "what time" in low or low in ("time", "the time"):
        return (datetime.now().strftime("%I:%M %p").lstrip("0"), {"intent": "time"})
    if "what day" in low or "what's the date" in low or "whats the date" in low or low == "date":
        return (datetime.now().strftime("%A, %B %d, %Y"), {"intent": "date"})

    # Home: lights
    if re.search(r"\b(turn on|switch on|lights on|light on)\b", low) or low == "on":
        return _reply_lights(True)
    if re.search(r"\b(turn off|switch off|lights off|light off)\b", low) or low == "off":
        return _reply_lights(False)

    # Home: locks
    if re.search(r"\b(unlock)\b", low) and "door" in low:
        return _reply_lock(True)
    if re.search(r"\block\b", low) and "door" in low:
        return _reply_lock(False)

    # Home / network status
    if low in ("status", "home status", "what's the status", "whats the status"):
        return _reply_status()
    if "network" in low:
        from . import home

        info = home.get_network_info()
        return (f"IP {info.get('ip', 'unknown')}, gateway {info.get('gateway', 'unknown')}.",
                {"intent": "network", **info})
    if "vpn" in low:
        from . import home

        status = home.vpn_status()
        return (f"VPN is {status.get('status', 'unknown')}.", {"intent": "vpn", **status})

    # Memory
    match = re.match(r"^(?:remember(?: that)?|note that|make a note that)\s+(.+)$", raw, re.IGNORECASE)
    if match:
        note = match.group(1).strip()
        try:
            from .memory import Memory

            Memory().remember(note, "noted via voice", success=True, tag="voice")
            return (f"I'll remember that: {note}", {"intent": "remember", "text": note})
        except Exception as e:  # noqa: BLE001
            return ("I couldn't save that to memory.", {"intent": "remember", "error": str(e)})

    match = re.match(r"^(?:search(?: memory)?(?: for)?|what do you remember about)\s+(.+)$",
                     raw, re.IGNORECASE)
    if match:
        query = match.group(1).strip()
        try:
            from .memory import Memory

            results = Memory().recall_search(query, n=5)
            return (f"I found {len(results)} memories about {query}.",
                    {"intent": "recall", "query": query, "count": len(results)})
        except Exception as e:  # noqa: BLE001
            return ("Memory search failed.", {"intent": "recall", "error": str(e)})

    # Shell (respects the actions allowlist + dry-run)
    match = re.match(r"^(?:run|execute|shell)\s+(.+)$", raw, re.IGNORECASE)
    if match:
        command = match.group(1).strip()
        from .perception import take_action

        output = take_action(f"shell {command}", {})
        return (str(output)[:300], {"intent": "shell", "command": command, "output": output})

    return (f"I don't know how to do that yet: {raw!r}", {"intent": "unknown", "text": raw})


def brain_fallback_enabled() -> bool:
    """True when unknown phrases may be handed to the brain layer."""
    return bool(_values().get("voice.brain_fallback", True))


def handle_text(
    text: str, speak_reply: bool = True, use_brain: bool = True
) -> Dict[str, Any]:
    """Interpret ``text``, speak the reply, and return the structured result.

    The deterministic router runs first. Only when it does not understand the
    phrase — and ``voice.brain_fallback`` is on — the text is handed to
    :mod:`heusc.brain`, so a configured model can answer. The brain's own rule
    fallback reuses :func:`interpret`, which keeps this from recursing.
    """
    reply, result = interpret(text)

    if (
        use_brain
        and brain_fallback_enabled()
        and result.get("intent") == "unknown"
    ):
        try:
            from . import brain

            outcome = brain.chat(text)
            # "rules" means the brain had no model either; its reply is the
            # same deterministic one we already have.
            if outcome.get("backend") not in (None, "rules") and outcome.get("reply"):
                reply = str(outcome["reply"])
                result = {
                    "intent": "brain",
                    "backend": outcome.get("backend"),
                    "model": outcome.get("model"),
                    "text": text,
                }
            elif outcome.get("error"):
                result = {**result, "brain_error": str(outcome["error"])}
        except Exception as e:  # noqa: BLE001 - voice must never crash
            result = {**result, "brain_error": str(e)}

    if speak_reply:
        speak(reply)
    return {"input": text, "reply": reply, "result": result}


# --------------------------------------------------------------------------- #
# Loops
# --------------------------------------------------------------------------- #
def run_once(text: Optional[str] = None) -> int:
    """One voice turn: listen (unless ``text`` given), interpret, reply."""
    if text is None:
        heard = listen()
        if not heard:
            print("(nothing heard — check microphone permissions / STT backend)")
            return 1
        text = heard
    print(f"Heard: {text}")
    handle_text(text)
    return 0


def wake_loop(max_turns: Optional[int] = None) -> int:
    """Continuously listen; when the wake phrase is heard, run the command."""
    if not is_enabled():
        print("Voice is disabled. Run: python -m heusc set voice.enabled true")
        return 1

    phrase = wake_phrase()
    print(f"Listening for wake phrase: '{phrase}' (Ctrl+C to stop)")
    turns = 0
    try:
        while max_turns is None or turns < max_turns:
            heard = listen()
            turns += 1
            if not heard:
                # Avoid a hot loop when no STT backend / no speech is available.
                time.sleep(0.25)
                continue
            print(f"  heard: {heard}")
            if phrase and phrase in heard.lower():
                command = heard.lower().split(phrase, 1)[1].strip()
                if not command:
                    speak("Yes?")
                    command = listen() or ""
                if command:
                    handle_text(command)
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


# --------------------------------------------------------------------------- #
# CLI commands (called by heusc.main)
# --------------------------------------------------------------------------- #
def cmd_voice_status() -> None:
    """Print voice backends and availability."""
    values = _values()
    print("=== Voice Status ===")
    print(f"  Enabled     : {values.get('voice.enabled', False)}")
    print(f"  Wake phrase : '{values.get('perception.wake_word_phrase', 'hey heusc')}' "
          f"(wake_word={values.get('perception.wake_word', False)})")
    print(f"  STT backend : {values.get('voice.stt_backend', 'auto')}")
    print(f"    speech_recognition : {_module_available('speech_recognition')}")
    print(f"    vosk               : {_module_available('vosk')}")
    print(f"    sounddevice        : {_module_available('sounddevice')}")
    print(f"    vosk model         : {values.get('voice.vosk_model', '') or '(unset)'}")
    print(f"  TTS backend : {values.get('voice.tts_backend', 'auto')}")
    print(f"    pyttsx3            : {_module_available('pyttsx3')}")
    print(f"    system voice       : {_system_voice_available()}")
    print(f"  Rate/volume : {_speech_rate()} wpm / {values.get('voice.volume', 1.0)}")
    print(f"  Style       : {values.get('ai.persona', 'neutral')}")
    print(f"  Listen      : {values.get('voice.listen_seconds', 5.0)}s window")
    try:
        from . import brain

        backend = brain.choose_backend("status")
        brain_state = backend or "rules (no model reachable)"
    except Exception:  # noqa: BLE001
        brain_state = "unavailable"
    print(f"  Brain fallback : {values.get('voice.brain_fallback', True)} -> {brain_state}")


def cmd_voice_say(text: str) -> None:
    """Speak (and print) the given text."""
    if not text:
        print("Usage: python -m heusc voice say <text>")
        return
    speak(text, force=True)


def cmd_voice_listen() -> None:
    """Capture one utterance and print the transcript."""
    heard = listen()
    print(f"Heard: {heard}" if heard else "(nothing heard)")


def cmd_voice_ask(text: str) -> None:
    """Text-mode voice turn (no microphone): interpret and reply."""
    if not text:
        print("Usage: python -m heusc voice ask <text>")
        return
    handle_text(text)


def cmd_voice_run() -> None:
    """One microphone turn: listen, interpret, reply."""
    run_once()


def cmd_voice_wake() -> None:
    """Run the always-on wake-word loop."""
    wake_loop()
