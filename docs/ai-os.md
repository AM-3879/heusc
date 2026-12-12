# HEUSC as an AI-first OS

> **The goal:** the AI *is* the operating system, not an app running on one.
> There is no desktop with a chat window on it. The conversational/intent surface
> is the shell, and applications become tools the shell invokes.

**HEUSC** (*"hyoo-sk"*) means **Human-Equivalent Unified System Control**: a
single personal intelligence that remembers you and operates all your devices
from one permissioned core. Human-equivalent is the direction; unified is the
architecture; system control is the scope.

This is a design sketch, not a promise of a shipping OS. It maps the HEUSC layers
already in this repo onto the pieces a Linux-based AI-first system needs, and it
gives a phased path that starts small.

---

## The principle

A conventional OS has three surfaces: a **shell** (where you type/click), a
**window manager/compositor** (what is on screen), and **services** (files,
network, power, apps). An AI-first OS keeps the services but replaces the shell
and much of the window management with an **intent layer**:

```
user intent  ->  brain (plan)  ->  capability (tool)  ->  verified result
                     ^                                     |
                     +------------ memory + context --------+
```

The UI is a **conversation + canvas**, not a grid of icons. Apps still exist, but
they are addressed by intent ("open the lease PDF", "reply to Priya") rather than
launched by name.

---

## Architecture (bottom-up)

| Layer | Responsibility | What we already have / what to use |
|---|---|---|
| 0. Kernel | Drivers, scheduling, filesystems, GPU, audio, power | Linux kernel; Mesa; PipeWire; NetworkManager |
| 1. Services | Settings, policy, memory, scheduling, audit | `heusc/settings`, `memory.py`, `proactivity.py`, `safety.py` |
| 2. Brain | Route, plan, execute, verify | `heusc/brain.py`, `perception.py`, `hands.py` |
| 3. Session | Own the login session, compositor, input | systemd user session; Wayland compositor (wlroots/Smithay, or start with Cage/sway) |
| 4. Intent surface | Full-screen conversation/canvas, no desktop | `shell.py` on `/` — today rendered by a Chromium kiosk; later Tauri/GTK webview |
| 5. Tools | Apps as capabilities | shell, browser (Playwright), GUI automation, Home Assistant, phone bridge |

The important inversion: **layer 4 is the home screen**, and layer 5 is invisible
until intent calls it. A "file manager" is a view the shell can render; a
"browser" is a pane the shell can open; a "settings app" is a conversation.

---

## Boot and session flow

```
firmware -> bootloader -> Linux kernel -> systemd
    -> heusc-session.target
        -> compositor (Wayland)
        -> heusc-serve (control plane + scheduler + phone bridge)
        -> heusc-shell (full-screen intent UI)
        -> audio / network / power services
```

`heusc-serve` is already the long-running process: it starts the web UI, the
proactivity scheduler, the phone bridge, and (optionally) the kill-switch hotkey.

---

## Why this is buildable from HEUSC

The hard part of an AI-first OS is not drawing a chat box. It is the boring
middle:

- **A policy layer** so the AI cannot silently do dangerous things.
  → `safety.py` (kill switch, denylist, confirmations, audit).
- **A memory layer** so the system has continuity.
  → `memory.py` (episodic/semantic/procedural).
- **A capability layer** with a stable vocabulary of actions.
  → `perception.py` + `brain.PLAN_ACTIONS`.
- **A scheduler** so the system is proactive, not just reactive.
  → `proactivity.py`.
- **A model router** so it runs on real hardware and can use the cloud when needed.
  → `brain.py`.
- **Multi-device presence** so the phone is a sensor/actuator, not a separate app.
  → `phone/`.

The missing piece is the **session/shell**: the thing that owns the screen and
input so the AI feels like the OS.

---

## Phased path (start small)

### Phase 1 — HEUSC as a kiosk session
Run a minimal Linux (Arch/Debian/Fedora) with **Cage** (a single-window Wayland
kiosk compositor) or **sway** in kiosk mode. Launch `heusc serve` and point the
only window at the HEUSC UI. Boot straight into it. No desktop, no panel.

**Outcome:** the machine boots into HEUSC. This is the cheapest way to feel the
"AI is the OS" experience.

**Status: ready to install.** `docs/kiosk.md` is the step-by-step guide, and
`deploy/` contains the systemd units and the session script.

### Phase 2 — Chat-first UI + command palette
Replace the settings page as the landing view with a conversation canvas:

- a persistent transcript + a single input,
- a command palette for power actions (`/plan`, `/run`, `/settings`),
- the settings form moved behind a "config" view,
- inline plan/result cards (the web UI already renders these).

**Outcome:** the default interaction is intent, not forms.

**Status: done.** `/` is the shell (transcript, safe actions auto-run, risky
plans wait for one confirmation), `/config` holds the settings form, and the
transcript persists to `~/.local/share/heusc/transcript.jsonl`.

### Phase 3 — Apps as panes and tools
Wrap real programs as tools the shell can summon:

- browser pane (Playwright / embedded webview),
- document viewer, editor, terminal (as a tool, not the shell),
- app registry with a capability schema (what it can do, what it needs),
- focus/context: the shell knows which document/window the user is talking about.

**Outcome:** "open the lease and summarize section 4" works without naming an app.

**Status: done.** `apps.py` holds the registry and the pane: files
(text/markdown/code/PDF/images/directories), browser (HTTP text, Playwright when
installed) and terminal (allowlisted commands). `context.py` adds the missing
focus layer: an active target plus an MRU stack, so "summarize it", "section 7",
"what does it say about pets" and "close it" resolve without repeating the name;
`/context`, `/focus <n>` and `/back` expose the stack. Context and recent turns
are passed into model prompts. Still open (optional): a writable editor and PDF
page rendering.

### Phase 4 — Intent-driven window management
Replace the kiosk with a small compositor (wlroots or Smithay) whose layout is
driven by the brain: split panes, focus, tiling, "show me the plan next to the
document". The AI can arrange the screen as part of a task.

**Outcome:** the AI manages attention, not just windows.

**Status: shell done, compositor open.** `panes.py` owns the layout state (up to
two panes, one focused) and `apps.py` exposes it, so "open X beside it",
`/split <target>`, `/pane <n>` and `/close <n>` work today, and the model may
emit `open` steps with `"beside": true` to arrange the screen as part of a task.
Old single-pane `pane.json` files migrate automatically. What remains is the
compositor
swap: today the layout is the web pane split; on the image it becomes a real
tiled surface. That is environment-bound (needs a Linux box), so it stays a
later step.

### Phase 5 — Bootable image
Build a reproducible image (Arch `mkarchiso`, Debian live-build, or
Buildroot/Yocto for embedded) with the session preconfigured. Sign it, ship
updates, add a recovery mode.

**Outcome:** installable media that boots into the AI shell.

**Status: recipe ready, not boot-tested.** `deploy/image/` is a complete
`mkarchiso` profile: Plymouth boot splash with the HEUSC wordmark, hidden GRUB, a
quiet kernel, autologin, then Cage + Chromium in kiosk mode pointed at `/boot`
(one screen: the wordmark and a hairline), which hands off to the AI desktop (or
to the first-boot setup wizard, whose answers are written to `config.toml`). The
wordmark shrinks into the exact spot and size of the wordmark inside the desktop
orb, then the orb blooms around it, so boot reads as a single motion. The build
is `sudo deploy/image/build.sh` on an Arch host; it outputs a bootable ISO for
USB or a VM. Not validated from this repo (no Linux environment here).
Persistence, an install-to-disk installer and secure-boot signing remain
follow-ups.

---

## Design rules

1. **The AI proposes, the policy disposes.** No action bypasses `safety.gate`.
2. **Every action is auditable.** One JSON line per step.
3. **The model is replaceable.** Local when possible, cloud when needed, rules
   when neither is available.
4. **Tools are explicit.** A fixed action vocabulary; no free-form "run this
   string" without an allowlist.
5. **The user can always take over.** Kill switch, keyboard, and a plain terminal
   remain reachable.
6. **No lock-in to one app.** Apps are capabilities behind the intent layer.

---

## Prior art / building blocks

- **Compositors:** wlroots, Smithay, Cage, sway, Hyprland.
- **UI shells:** Tauri, Electron, GTK4/libadwaita, webview.
- **Session/services:** systemd user units, PipeWire, NetworkManager, Polkit.
- **Images:** mkarchiso, live-build, Buildroot, Yocto.
- **AI-native experiments:** the broader "LLM as an interface" / "agent OS" space.

---

## Reality check

A personal/educational AI-first OS is achievable. A general-purpose OS that
competes with macOS needs drivers, GPU/audio/power work, security updates, an app
ecosystem, accessibility, localization, and hardware certification — years of
team effort. Start with Phase 1 on a spare laptop or VM; the HEUSC layers above
the kernel are already here.
