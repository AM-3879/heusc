# HEUSC — Control Plane

A spec-aware, fully-configurable local agent control plane. The laptop is the
brain; every capability is a switch; the defaults adapt to the hardware it runs
on, and **you can override anything from the web UI**.

**HEUSC** (*"hyoo-sk"*) stands for **Human-Equivalent Unified System Control**:
one personal intelligence that remembers you, speaks with you, and operates every
device you own from a single, permissioned core. *Human-equivalent* is the
ambition, not a claim: it should feel like a peer, not a tool. *Unified* is the
architecture: one brain across laptop, phone, home, and network. *System control*
is the job: it runs the machine, not just a chat window.

This repo currently ships the **settings/control layer** — the part that answers
"what is this thing allowed to do, and how is it tuned for *this* machine."

## What it does

- **Detects your hardware** — CPU, cores, RAM, GPU/VRAM, and whether you're
  booting from USB.
- **Recommends settings for that hardware** — model size, context length, CPU
  threads, GPU offload, cache, concurrency.
- **Pins only what you change** — leave a value alone and it keeps following the
  hardware. Change it and it becomes *yours* until you reset it.
- **Exposes every knob in a web UI** — booleans, numbers, selects, lists,
  secrets — all rendered from a single declarative registry.
- **Ships a JSON API** (`/api/config`, `/api/hardware`) so other tools and the
  agent itself can read the same truth.
- **Boots as a shell, not a dashboard** — `/` is a conversation: say what you
  want, watch the plan, and let safe steps run. `/config` is the settings page.
- **Boots as an OS, not an app** — the image (`deploy/image/`) starts with the
  HEUSC wordmark on black, then a first-boot setup wizard, then an AI desktop
  that is just the same wordmark inside a glowing orb. The intro is one quiet
  screen: the wordmark, a hairline, nothing else. On a normal boot the wordmark
  shrinks into the orb's wordmark and the orb blooms around it, so the hand-off
  reads as one motion. Details in `deploy/image/README.md`.

## Run it

```bash
cd heusc
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python -m heusc show             # what did it detect?
python -m heusc recommend        # what does it suggest for this laptop?
python -m heusc serve            # open http://127.0.0.1:8420
```

`http://127.0.0.1:8420/` is the **intent surface** (transcript + composer).
Settings live at `/config`. To make a machine boot straight into the shell, see
`docs/kiosk.md` and `deploy/`.

## The shell

One input, one transcript. A turn becomes:

| You type | What happens |
|---|---|
| `what time is it` | Answer bubble (rules, no model needed) |
| `turn on the lights` | Plan bubble → runs if safe, confirms if risky |
| `/plan lock the door` | Plan only, nothing executed |
| `/run unlock the door` | Plan, then waits for **Confirm & run** |
| `/ask <anything>` | One model turn |
| `open manual control` or `/manual` | Slides in the manual system panel (the AI can also emit it as a plan step) |
| `/audit`, `/kill`, `/resume`, `/clear`, `/help` | Power commands |

Safe plans (nothing destructive, financial or denylisted) execute immediately;
anything else stops with a **Confirm & run** button. Every executed step still
passes the safety gate, so the kill switch applies inside the shell too.
The transcript persists in `~/.local/share/heusc/transcript.jsonl`.

## Apps as panes

Apps are capabilities, not icons. The shell summons one and shows the result in
a side pane, with **Summarize** and **Close** right there:

| You type | App | What happens |
|---|---|---|
| `open README.md` | Files | Opens the file (text, markdown, code, PDF*, image) |
| `open https://…` | Browser | Fetches the page and shows readable text |
| `summarize notes.txt section 4` | Files | Opens it and summarizes, focused on §4 |
| `/term curl --version` | Terminal | Runs one allowlisted command, output in the pane |
| `/apps` | – | Lists the registry and what is available |
| `/split https://…` | Browser | Opens it *beside* what is already there (two panes) |
| `/pane` · `/pane 2` | – | List panes · focus the second |
| `/close` · `/close 2` | – | Close the focused pane · close pane 2 |

### Two panes, one focus

`panes.py` keeps up to two panes and which one has focus, so a document and a
page can sit side by side. `open X beside it` (or `/split X`) adds the second
pane; the focused pane is the one follow-ups apply to. The model can arrange
this too: a plan step `{"action": "open", "target": "…", "beside": true}` puts
the plan next to the source.

### It remembers what you are looking at

Follow-ups need no target. The shell keeps a context stack (active pane + the
last few opens) in `~/.local/share/heusc/context.json`:

| You type | Resolves to |
|---|---|
| `summarize it section 4` | The open document, §4 |
| `section 7` | §7 of the open document |
| `what does it say about pets` | Searches the open document, answers from it |
| `find rent in the document` | Keyword search, offline |
| `/context` | Active target + MRU stack |
| `/focus 2` · `/back` | Reopen the 2nd most recent · go back one |
| `/memory [query]` | Recent actions, or recall matching ones |

The same context and the last few turns are handed to the model, so a cloud or
local model answers with the thread instead of from scratch. Executed plans are
also written to memory; `_recall` feeds matching past actions into the prompt and
`/memory` exposes them directly.

\* PDFs need `pip install pypdf`; JS-heavy pages render better with
`pip install playwright && playwright install chromium`. Without either, the
shell degrades gracefully instead of failing.

Opening a file or URL is gated and audited like every other action. The pane
state persists in `~/.local/share/heusc/pane.json`.

## Talk to it (voice, optional)

In the web shell, **tap the orb and speak**. The orb is always mic-reactive —
its glow and scale follow your voice in real time using the browser's audio
analyser, with no dependencies and no audio leaving the machine. Recognition is
a deliberate tap, never always-on:

- **Web Speech API** when the browser provides it (fastest; no install).
- Otherwise the browser posts a short 16 kHz WAV to `/api/voice/hear`, which uses
  `speech_recognition` or an offline Vosk model when installed.
- If neither is present, the orb still reacts and the status says voice input is
  unavailable, so you can type instead.

`voice.enabled` governs the always-on CLI/wake loop and spoken replies; the
orb's tap-to-speak is always available because it only listens for the turn you
opened, never in the background.

For the CLI and always-on wake phrase:

```bash
pip install -r requirements-voice.txt   # pyttsx3 + SpeechRecognition
python -m heusc set voice.enabled true

python -m heusc voice status            # which STT/TTS backends are available
python -m heusc voice ask "turn on the lights"   # text-mode turn (no mic)
python -m heusc voice say "hello"       # speak text aloud
python -m heusc voice wake              # always-on wake phrase ("hey heusc")
```

The voice layer is dependency-light: if no STT/TTS backend is installed it still
prints replies as captions, and `voice ask` routes spoken phrases onto the same
home / memory / shell actions as the CLI.

The deterministic command router runs first. Anything it does not understand is
handed to the brain (`voice.brain_fallback`), so with a model configured you can
just talk to it — "summarize the lease PDF" — while short commands stay instant
and offline.

## Safety (on by default)

Every action — shell, GUI, phone, home, proactivity — passes through one gate:

```bash
python -m heusc safety status                  # guardrails + kill switch state
python -m heusc safety kill "runaway task"     # halt all actions immediately
python -m heusc safety resume                  # allow actions again
python -m heusc safety audit 20                # last 20 actions, JSONL on disk
python -m heusc safety classify "rm -rf x"     # why an action would be gated
```

- **Kill switch** — a persisted flag, so it works even when no hotkey listener is
  running. The web UI has Engage/Release buttons; `pip install keyboard` also
  enables the global hotkey (`safety.kill_switch`).
- **Denylist** — `safety.app_denylist` (banking, password managers). The agent
  cannot address them.
- **Confirmations** — destructive and financial actions ask first. With no
  interactive terminal they are **denied**, never auto-approved.
- **Audit log** — one JSON line per action in
  `~/.local/share/heusc/audit.log` (toggle: `safety.audit_log`).

## Brain (router + planner)

```bash
python -m heusc brain status                 # which backend would be used?
python -m heusc brain ask "what is a cron expression?"
python -m heusc brain plan "lock the door"   # plan only, no execution
python -m heusc brain run "turn on the lights"
python -m heusc brain run --dry-run "turn off the lights"
```

The router sends short commands to the **local** model (Ollama) and harder work
to the **cloud** model, according to `model.router` (`auto` / `local` / `cloud`).
Configure a backend with:

```bash
# local
ollama pull qwen2.5:3b
python -m heusc set model.local.name qwen2.5:3b

# cloud (Google by default; also openai / anthropic / ollama-cloud)
python -m heusc set model.cloud.provider google
python -m heusc set model.cloud.api_key "YOUR_KEY"
```

If neither backend is reachable, the brain degrades to a deterministic rule
planner, so `brain plan`/`brain run` still work offline for the built-in intents
(lights, locks, VPN, memory, shell). Every planned step goes through the safety
gate, and shell steps must pass the allowlist.

The web shell (`python -m heusc serve`, `/`) uses this same brain: plain input is
planned, safe plans run immediately, risky plans wait for one confirmation. The
CLI keeps `brain ask|plan|run` for scripting.

## CLI

```bash
python -m heusc show             # specs + effective config, with sources
python -m heusc recommend        # recommended values for this machine
python -m heusc get ui.port
python -m heusc set model.local.name qwen2.5:1.5b
python -m heusc reset             # clear all overrides, follow hardware again
python -m heusc path              # where config.toml lives
```

## How the "changeable preferences" work

Three layers, resolved in order:

```
registry default  →  hardware recommendation  →  your override
   (code)              (detected at runtime)       (config.toml)
```

`store.resolve()` merges them. The UI shows a badge per setting:

- `auto` — currently following the hardware recommendation
- `custom` — you pinned it
- `default` — no recommendation, using the registry default

Hit **auto: …** on any row to drop your override and re-follow the hardware.

## The registry is the whole surface

Every setting lives in one place — `heusc/settings/registry.py`:

```python
Setting("model.local.threads", "CPU threads", "models", "int", 4,
        "Usually equals physical cores.", minimum=1, maximum=64)
```

Add a line, and it appears in the UI, the CLI, and the API automatically. No
per-setting code anywhere else.

## Layout

```
heusc/
  settings/
    registry.py   # every setting, declaratively
    hardware.py   # detect specs + recommend values
    store.py      # merge + persist (only your deviations)
  web/
    app.py        # FastAPI control plane
    templates/    # the UI
    static/       # styling
  perception.py   # eyes: UI tree + OCR + screen capture
  hands.py        # actions: allowlisted shell / GUI / browser
  memory.py       # episodic / semantic / procedural memory
  home.py         # Home Assistant + network / VPN
  proactivity.py  # cron, threshold, notification, geofence triggers
  voice.py        # wake phrase + STT + TTS
  safety.py       # kill switch, denylist, confirmations, audit log
  brain.py        # model router + planner + execution loop
  shell.py        # the intent surface: transcript, turn logic, confirmations
  apps.py         # tool registry + panes (files, browser, terminal)
  panes.py        # layout: up to two panes, which one has focus
  context.py      # focus stack: what is open, what was just asked
  ui.py           # one-shot UI requests (open the manual panel)
  phone/          # phone companion (TCP bridge + Android counterpart)
  main.py         # CLI
deploy/
  heusc-session.sh          # cage + chromium kiosk session
  systemd/heusc-serve.service
  systemd/heusc-shell.service
docs/
  linux-usb.md    # installing this on a pen drive
  kiosk.md        # booting straight into the shell (Phase 1)
  FEATURES.md     # full feature catalog + status
  ai-os.md        # design sketch: HEUSC as an AI-first OS
```

## Layers

| Layer | Status |
|---|---|
| Config plane + web UI + hardware-aware defaults | ✅ |
| Intent surface (chat shell, `/`, transcript, confirmations) | ✅ |
| Apps as panes (files, browser, terminal) | ✅ (PDF/JS extras optional) |
| Two panes + focus (split, `/pane n`, brain-driven layout) | ✅ |
| Eyes + Hands (perception, allowlisted actions, verify) | ✅ |
| Memory (episodic / semantic / procedural) | ✅ |
| Home + Network (Home Assistant, VPN) | ✅ (needs a real HA config) |
| Proactivity (cron / threshold / notification / geofence) | ✅ |
| Phone companion (TCP bridge + event triggers) | ✅ bridge · Android APK **coming soon** |
| Voice (wake phrase + STT + TTS) | ✅ (optional deps) |
| Safety (kill switch, denylist, confirmations, audit) | ✅ |
| Brain (model router + planner + executor) | ✅ (model optional; rule fallback) |
| Kiosk session (boot into the shell) | ✅ recipe: `deploy/image/` (mkarchiso ISO) |

**Coming soon:** the Android APK for the phone companion. The TCP bridge, the
event protocol and the CLI are done; the rooted-agent app is the next device
milestone.

Every layer reads its on/off state and tuning from *this* config.
