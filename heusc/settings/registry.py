"""The single source of truth for every setting.

Each :class:`Setting` is a declarative spec. The UI renders widgets from it,
hardware recommendations override ``default`` when possible, and the store
only persists *your* deviations from those recommendations.

Adding a new knob = adding one line here. Nothing else needs to change.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

FieldType = Literal["bool", "int", "float", "str", "secret", "select", "list"]


@dataclass(frozen=True)
class Setting:
    key: str
    label: str
    category: str
    type: FieldType
    default: Any
    help: str = ""
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    options: tuple[str, ...] = ()
    advanced: bool = False
    restart: bool = False


# id -> (title, one-line description)
CATEGORIES: dict[str, tuple[str, str]] = {
    "identity": ("Identity", "What it calls itself and how it talks to you."),
    "models": ("Brains", "Local model, cloud model, and how it thinks."),
    "performance": ("Performance", "Speed versus safety trade-offs."),
    "perception": ("Perception", "What the agent can see and hear."),
    "voice": ("Voice", "Wake word, speech-to-text, and talking back."),
    "actions": ("Actions", "What it is allowed to do, and how."),
    "safety": ("Safety", "Guardrails, confirmations, and the kill switch."),
    "memory": ("Memory", "What it remembers and for how long."),
    "triggers": ("Triggers", "When it acts on its own."),
    "ui": ("Interface", "Dashboard and appearance."),
}

_LOCAL_MODELS = (
    "none",
    "qwen2.5:1.5b",
    "qwen2.5:3b",
    "phi3.5:3.8b",
    "llama3.2:3b",
    "gemma3:1b",
)

SETTINGS: tuple[Setting, ...] = (
    # ---------------------------------------------------------------- identity
    Setting("ai.name", "AI name", "identity", "str", "HEUSC",
            "What it calls itself on screen and in conversation."),
    Setting("ai.persona", "Voice style", "identity", "select", "neutral",
            "Tone of replies. Calm speaks slower; direct speaks faster.",
            options=("neutral", "calm", "direct")),

    # ------------------------------------------------------------------ brains
    Setting("model.router", "Router policy", "models", "select", "auto",
            "auto = local for simple work, cloud for hard work; or force one.",
            options=("auto", "local", "cloud"), advanced=True),
    Setting("model.local.enabled", "Use a local model", "models", "bool", True,
            "Run a small model on this laptop with Ollama. Needs RAM."),
    Setting("model.local.name", "Local model", "models", "select", "qwen2.5:3b",
            "Instruct model served by Ollama. Bigger = smarter, slower.",
            options=_LOCAL_MODELS),
    Setting("model.local.base_url", "Ollama URL", "models", "str", "http://127.0.0.1:11434",
            "Where the local model server listens.", advanced=True),
    Setting("model.local.context", "Context length", "models", "int", 4096,
            "Tokens of working memory. Bigger eats more RAM.", minimum=1024, maximum=32768, step=1024),
    Setting("model.local.threads", "CPU threads", "models", "int", 4,
            "Usually equals physical cores. More is not always faster.", minimum=1, maximum=64),
    Setting("model.local.gpu_layers", "GPU offload layers", "models", "int", 0,
            "0 = CPU only. Raise if you have a GPU; 128 = everything.", minimum=0, maximum=128),
    Setting("model.local.temperature", "Temperature", "models", "float", 0.3,
            "Lower = more deterministic. Higher = more creative.", minimum=0.0, maximum=2.0, step=0.05),
    Setting("model.cloud.enabled", "Use a cloud model", "models", "bool", True,
            "Fallback brain for hard tasks and screen understanding."),
    Setting("model.cloud.provider", "Cloud provider", "models", "select", "google",
            "Where the cloud brain lives.", options=("none", "openai", "anthropic", "google", "ollama-cloud")),
    Setting("model.cloud.model", "Cloud model", "models", "str", "gemini-2.5-flash",
            "Model name for the chosen provider."),
    Setting("model.cloud.api_key", "API key", "models", "secret", "",
            "Stored locally in config.toml. Only ever sent to the provider."),
    Setting("model.cloud.base_url", "Cloud base URL", "models", "str", "",
            "Override for OpenAI-compatible endpoints. Empty = provider default.", advanced=True),
    Setting("model.max_tokens", "Max output tokens", "models", "int", 1024,
            "Per response.", minimum=64, maximum=8192, step=64),
    Setting("model.timeout", "Model timeout (s)", "models", "int", 60,
            "Give up on a model request after this long.", minimum=5, maximum=300, advanced=True),

    # ------------------------------------------------------------- performance
    Setting("perf.max_tasks", "Max concurrent tasks", "performance", "int", 1,
            "Keep at 1 on a laptop. Raise only with headroom.", minimum=1, maximum=8),
    Setting("perf.cache_mb", "Cache size (MB)", "performance", "int", 256,
            "Screens / OCR results kept hot in memory.", minimum=0, maximum=4096, step=64),
    Setting("perf.snapshot_before_action", "Snapshot before risky actions", "performance", "bool", True,
            "Take a btrfs snapshot / backup before destructive steps."),
    Setting("perf.screenshot_interval_ms", "Screenshot interval (ms)", "performance", "int", 800,
            "How often it looks at the screen while working.", minimum=100, maximum=10000, step=100),
    Setting("perf.keep_awake", "Prevent sleep while running", "performance", "bool", True,
            "Stop the laptop sleeping mid-task."),

    # --------------------------------------------------------------- perception
    Setting("perception.ui_tree", "Read the UI tree", "perception", "bool", True,
            "Structured accessibility tree — cheap and precise, prefer it over pixels."),
    Setting("perception.screenshot", "See the screen", "perception", "bool", True,
            "Screenshots for apps with no usable tree (games, canvas)."),
    Setting("perception.ocr", "OCR text", "perception", "bool", True,
            "Extract text from images when the tree is empty."),
    Setting("perception.audio", "Hear the microphone", "perception", "bool", False,
            "Enable voice input and ambient listening."),
    Setting("perception.wake_word", "Wake word", "perception", "bool", False,
            "Always-on trigger phrase.", advanced=True),
    Setting("perception.wake_word_phrase", "Wake phrase", "perception", "str", "hey heusc",
            "What you say to summon it.", advanced=True),

    # -------------------------------------------------------------------- voice
    Setting("voice.enabled", "Voice interface", "voice", "bool", False,
            "Talk to HEUSC and let it talk back. Needs a microphone and a TTS backend."),
    Setting("voice.stt_backend", "Speech-to-text backend", "voice", "select", "auto",
            "How speech is transcribed. 'auto' uses the first available.",
            options=("auto", "speech_recognition", "vosk", "none"), advanced=True),
    Setting("voice.tts_backend", "Text-to-speech backend", "voice", "select", "auto",
            "How replies are spoken. 'auto' tries pyttsx3, then the OS voice.",
            options=("auto", "pyttsx3", "system", "none"), advanced=True),
    Setting("voice.rate", "Speech rate (wpm)", "voice", "int", 170,
            "Words per minute for spoken replies.", minimum=80, maximum=320, step=10, advanced=True),
    Setting("voice.volume", "Speech volume", "voice", "float", 1.0,
            "0.0 (silent) to 1.0 (full).", minimum=0.0, maximum=1.0, step=0.1, advanced=True),
    Setting("voice.listen_seconds", "Listen window (s)", "voice", "float", 5.0,
            "How long to capture a single utterance.", minimum=1.0, maximum=30.0, step=0.5, advanced=True),
    Setting("voice.vosk_model", "Vosk model path", "voice", "str", "",
            "Directory of an offline Vosk model. Empty = use HEUSC_VOSK_MODEL.", advanced=True),
    Setting("voice.brain_fallback", "Ask the brain when unsure", "voice", "bool", True,
            "Hand phrases the command router does not understand to the model."),

    # ------------------------------------------------------------------ actions
    Setting("actions.shell_enabled", "Run shell commands", "actions", "bool", True,
            "The most powerful — and most dangerous — capability."),
    Setting("actions.shell_allowlist", "Shell allowlist", "actions", "list",
            "ls,cat,find,grep,python3,git,curl",
            "Only these binaries may run. Empty = nothing runs.", advanced=True),
    Setting("actions.gui_enabled", "Control the GUI", "actions", "bool", True,
            "Clicks, typing, window control via native APIs."),
    Setting("actions.browser_enabled", "Control the browser", "actions", "bool", True,
            "Playwright-driven browsing and form filling."),
    Setting("actions.dry_run", "Dry run", "actions", "bool", False,
            "Plan everything, execute nothing. Use this while testing."),
    Setting("actions.max_steps", "Max steps per task", "actions", "int", 25,
            "Hard cap that stops runaway loops.", minimum=1, maximum=200),

    # ------------------------------------------------------------------- safety
    Setting("safety.enabled", "Safety guardrails", "safety", "bool", True,
            "Master switch for the kill switch, denylist, confirmations and audit log."),
    Setting("safety.confirm_destructive", "Confirm destructive actions", "safety", "bool", True,
            "rm, format, overwrite, uninstall — always ask first."),
    Setting("safety.confirm_financial", "Confirm financial actions", "safety", "bool", True,
            "Any payment, purchase, or transfer."),
    Setting("safety.confirm_always", "Confirm everything", "safety", "bool", False,
            "Paranoid mode: approve every single step."),
    Setting("safety.app_denylist", "Never touch these apps", "safety", "list",
            "1password,bitwarden,banking",
            "Comma-separated. The agent cannot address these.", advanced=True),
    Setting("safety.audit_log", "Audit log", "safety", "bool", True,
            "Record every action with a timestamp."),
    Setting("safety.audit_path", "Audit log path", "safety", "str",
            "~/.local/share/heusc/audit.log", "", advanced=True),
    Setting("safety.kill_switch", "Kill switch hotkey", "safety", "str", "ctrl+alt+shift+k",
            "Instantly halts the agent.", advanced=True),

    # ------------------------------------------------------------------- memory
    Setting("memory.enabled", "Long-term memory", "memory", "bool", True,
            "Remember what it did, what worked, and what it learned."),
    Setting("memory.path", "Memory database", "memory", "str",
            "~/.local/share/heusc/memory.db", "", advanced=True),
    Setting("memory.retention_days", "Keep history (days)", "memory", "int", 365,
            "0 = keep forever.", minimum=0, maximum=36500),
    Setting("memory.embedding_model", "Embedding model", "memory", "str", "nomic-embed-text",
            "Used to search memory semantically.", advanced=True),

    # ----------------------------------------------------------------- triggers
    Setting("triggers.on_startup", "Act on startup", "triggers", "bool", False,
            "Run a routine when the agent launches."),
    Setting("triggers.notifications", "React to notifications", "triggers", "bool", False,
            "Watch system notifications for triggers.", advanced=True),
    Setting("triggers.schedule", "Schedule (cron)", "triggers", "str", "",
            "e.g. 0 8 * * * for 8am daily. Empty = off.", advanced=True),

    # ---------------------------------------------------------------- interface
    Setting("ui.theme", "Theme", "ui", "select", "dark", "",
            options=("dark", "light")),
    Setting("ui.bind", "Bind address", "ui", "select", "127.0.0.1",
            "Keep localhost unless you have a reason.", options=("127.0.0.1", "0.0.0.0")),
    Setting("ui.port", "Port", "ui", "int", 8420, "",
            minimum=1024, maximum=65535),
    Setting("ui.language", "Language", "ui", "str", "en",
            "UI language code.", advanced=True),
)

BY_KEY: dict[str, Setting] = {s.key: s for s in SETTINGS}
