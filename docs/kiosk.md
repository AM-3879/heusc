# HEUSC as a kiosk session (Phase 1)

> **Goal:** the machine boots straight into HEUSC. No desktop, no panel, no
> launcher — the intent surface *is* the screen. This is the cheapest way to feel
> "the AI is the OS" before writing a compositor.
>
> **Prebuilt image:** `deploy/image/` now contains a full `mkarchiso` profile
> (Plymouth splash, hidden GRUB, kiosk session) that produces a bootable ISO. If
> you want the packaged result instead of wiring this by hand, start there:
> `sudo deploy/image/build.sh` on Arch. The manual recipe below is the same flow
> explained step by step.

Phase 1 is deliberately boring infrastructure: a minimal Linux install, a
single-window Wayland compositor (**Cage**), and one full-screen browser window
pointed at the shell (`http://127.0.0.1:8420/`).

```
firmware -> bootloader -> kernel -> systemd -> autologin -> cage -> chromium --kiosk
                                                              |
                                                     heusc serve (web UI,
                                                     scheduler, phone bridge)
```

Everything above the kernel already lives in this repo.

---

## What you need

- A spare laptop or a VM (2 GB RAM is enough; 8 GB if the local model is in use).
- A Linux distro. Both recipes below assume a *minimal* install: no GNOME/KDE.
- One of:

| Package | Arch | Debian/Ubuntu |
|---|---|---|
| Cage (kiosk compositor) | `cage` | `cage` |
| Chromium | `chromium` | `chromium` |
| Session/seat management | `seatd` | `seatd` |
| Network | `networkmanager` | `network-manager` |
| Audio (for voice) | `pipewire` | `pipewire` |

Python 3.11+ is required by HEUSC (`tomllib`, `tomli-w`).

---

## 0. Check the machine first

No installs, no root. One command prints the distro, architecture, Python,
Chromium, kiosk packages, GPU, audio, and which of the three paths this laptop
can take:

```bash
sh deploy/preflight.sh
```

If it says **Windowed HEUSC: ready**, you can stop reading the ISO section and
run the app in a browser. If it lists missing packages, install those first.

---

## 1. Base system

### Arch

```bash
# minimal install, then:
pacman -S --needed cage chromium seatd networkmanager pipewire \
               python python-pip curl git
systemctl enable seatd NetworkManager
systemctl enable --now seatd NetworkManager
```

### Debian / Ubuntu

```bash
apt install cage chromium seatd network-manager pipewire \
            python3 python3-pip python3-venv curl git
systemctl enable seatd NetworkManager
systemctl enable --now seatd NetworkManager
```

> Cage needs a seat. `seatd` (or `logind`) provides it; make sure your user is in
> the `video` and `input` groups, and `seatd` is running **before** the session.

---

## 2. Install HEUSC

```bash
git clone <your-repo> ~/heusc      # or copy the folder
cd ~/heusc
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
# optional: pip install -r requirements-voice.txt

# first run creates the config file and the hardware recommendations
python -m heusc show
```

Make sure the control plane runs by hand before wiring it into boot:

```bash
python -m heusc serve
# open http://127.0.0.1:8420 in any browser on the machine
```

Check the shell: ask a question, plan an action, engage/release the kill switch.

---

## 3. Autologin (no display manager)

The session is a plain TTY autologin, not a greeter.

### systemd (both distros)

```bash
sudo mkdir -p /etc/systemd/system/getty@tty1.service.d
sudo tee /etc/systemd/system/getty@tty1.service.d/autologin.conf >/dev/null <<'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin heusc --noclear %I $TERM
EOF
```

Adjust the username (`heusc`) to yours. On Debian the getty path is
`/sbin/agetty`; on Arch it is `/usr/bin/agetty`.

---

## 4. Start the session

Two equivalent options. Pick one.

### Option A — systemd user units (recommended)

Copy the units from `deploy/systemd/` and enable them:

```bash
mkdir -p ~/.config/systemd/user
cp deploy/systemd/heusc-serve.service deploy/systemd/heusc-shell.service \
   ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable heusc-serve.service heusc-shell.service
```

Then start the user manager on login. In `~/.bash_profile` (or `~/.zprofile`):

```bash
if [ -z "$WAYLAND_DISPLAY" ] && [ "$(tty)" = "/dev/tty1" ]; then
    exec systemctl --user start heusc-shell.service
fi
```

`heusc-shell.service` runs Cage around Chromium in kiosk mode and waits for the
control plane's API before opening the window.

### Option B — a single session script

```bash
chmod +x deploy/heusc-session.sh
# in ~/.bash_profile:
if [ -z "$WAYLAND_DISPLAY" ] && [ "$(tty)" = "/dev/tty1" ]; then
    exec ~/heusc/deploy/heusc-session.sh
fi
```

The script starts `heusc serve`, waits for `/api/safety` to answer, then runs
`cage -- chromium --kiosk --app=http://127.0.0.1:8420/`.

---

## 5. Escape hatches (keep these)

An AI-first OS must never trap you.

| Escape | What it does |
|---|---|
| `Ctrl+Alt+F2` … `F6` | Switch to a plain text TTY (the session stays on F1) |
| `python -m heusc safety kill` | Engage the kill switch from a TTY |
| `python -m heusc safety resume` | Release it |
| `systemctl --user stop heusc-shell` | Kill the kiosk UI |
| `POST /safety/kill` | Same, from a second device on the LAN (if you bind `ui.bind`) |

The kill switch is a **persisted flag**, not a hotkey, so it works even if the
session crashed.

---

## 6. Things worth knowing

- **Screen size / scaling.** Cage has no settings UI. For HiDPI, set
  `GDK_SCALE=2` / Chromium `--force-device-scale-factor=2` in the unit.
- **No on-screen keyboard by default.** If the target is a tablet, add
  `wvkbd` (Wayland virtual keyboard) or `squeekboard`.
- **Local model.** `ollama serve` can be a separate user unit. On 8 GB RAM use
  `qwen2.5:1.5b`; the router will send the hard questions to the cloud if a key
  is configured.
- **Updates.** This is a personal system: `git pull` + `systemctl --user restart
  heusc-serve` is enough. A shipping OS would need signed images.
- **The transcript** lives in `~/.local/share/heusc/transcript.jsonl` and is
  capped at the last 200 turns. `/clear` empties it.
- **Voice.** Add `safety.kill_switch` + `pip install keyboard` for a global
  hotkey; otherwise the TTY escape hatches above are the way out.

---

## 7. What this proves — and what comes next

After Phase 1 you have a machine that boots into a conversation. That is the
core claim of the project.

The next steps (see `docs/ai-os.md`) replace the pieces that are still borrowed:

1. **Chat-first UI** — done: `/` is the shell, `/config` is the settings page.
2. **Apps as panes** — a browser pane, document viewer, editor, terminal-as-tool.
3. **Intent-driven window management** — a small compositor whose layout follows
   the plan, instead of a single kiosk window.
4. **Bootable image** — `mkarchiso` / Debian `live-build` so Phase 1 installs
   from a USB stick.
