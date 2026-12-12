# HEUSC live image (bootable USB)

This builds an Arch-based live image that boots **straight into HEUSC**: no
desktop, no greeter, no visible Linux. The screen you land on is the AI.

```
firmware -> GRUB (hidden) -> kernel + Plymouth (HEUSC wordmark)
         -> systemd -> autologin on tty1 -> cage -> chromium --kiosk
         -> /boot (wordmark + hairline) -> /setup (first boot) or / (AI desktop)
```

Everything above the kernel is this repo plus the profile in this folder.

---

## Build on GitHub (works from Windows)

You do not need Linux, a VM, or an Arch install. GitHub runs `mkarchiso` in a
privileged Arch container and hands you the finished `.iso`.

1. Put this folder in a GitHub repository (public is simplest: image builds are
   free, and the artifact is downloadable for 7 days).
2. Open the repository's **Actions** tab -> **HEUSC image** -> **Run workflow**.
3. Wait ~30-45 minutes. The run has two jobs: `Smoke test` (fails fast if the
   app is broken) and `Arch live ISO`.
4. Download the **heusc-iso** artifact at the bottom of the run. It contains
   `heusc-<date>-x86_64.iso` and `SHA256SUMS`.

Pushing a tag (`git tag v0.1.0 && git push --tags`) builds it too.

---

## Build locally on Arch

- An **Arch Linux** host (physical or VM). `mkarchiso` does not run on
  Debian or Windows.
- `pacman -S archiso`
- A populated `/etc/pacman.d/mirrorlist`
- ~10 GB free disk and a network connection (packages are downloaded)

```bash
cd deploy/image
sudo ./build.sh
```

`build.sh` stages the `heusc/` package into the image root, then runs
`mkarchiso`. Output: `out/heusc-<date>-x86_64.iso`.

---

## Write it to a USB stick

**Windows** (either works, DD mode matters):

- **Rufus**: select the ISO, choose **DD mode** when asked, target the stick.
- **balenaEtcher**: flash the ISO directly.
- **No GUI**: `deploy/windows/flash-usb.ps1` writes the image to the physical
  drive directly (elevated). It targets the stick by serial number, so a stale
  disk number cannot hit the wrong drive:

  ```powershell
  powershell -ExecutionPolicy Bypass -File deploy\windows\flash-usb.ps1 `
      -Iso "$env:USERPROFILE\Downloads\heusc-iso\heusc-2026.12.12-x86_64.iso" `
      -Serial AA00000000000485 -Force
  ```

  Windows will then report the stick has no partitions. That is correct for a
  hybrid ISO image; do not "fix" it by formatting.

**Linux:**

```bash
sudo dd if=out/heusc-*-x86_64.iso of=/dev/sdX bs=4M status=progress oflag=sync
```

`/dev/sdX` is the **whole stick**, not a partition. Confirm with `lsblk` first -
the command overwrites the target completely.

Minimum stick: 8 GB. USB 3 strongly preferred; the system runs from the stick.

---

## Before the first boot: two laptop settings

1. **Secure Boot must be off.** This image is not signed, and Arch's bootloader
   is not signed by Microsoft's keys, so firmware will refuse to boot it while
   Secure Boot is enabled. Enter the firmware settings (usually `F2`, `F10`,
   `Del`), disable Secure Boot, save, reboot. Boot menu is usually `F12`.
2. **Suspend BitLocker first** if the Windows disk uses it (Windows 11 Home
   often encrypts automatically). Changing Secure Boot state can trigger a
   BitLocker recovery prompt on the next Windows boot. In Windows:
   Settings -> Privacy & security -> Device encryption -> **Suspend**, or use
   `manage-bde -protectors -disable C: -rebootcount 1`, and keep the recovery
   key. Re-enable it after you are done testing.

The stick does not touch the internal disk. Removing it and rebooting returns
you to Windows exactly as before.

---

## Persistence: read this before you expect it to remember you

A live image runs from RAM. The desktop, setup answers, memory and transcript
are **gone on reboot** unless HEUSC is given somewhere to live.

Tomorrow's step is an installer that turns the stick itself into a persistent
system (ESP + ext4 root + systemd-boot). Until then, two manual options exist:

**A. Persist `/home`.** Create an ext4 partition on the stick, label it
`HEUSC_HOME`, and mount it at `/home` (`/etc/fstab` in the image, or by hand from
a TTY). Setup answers (`~/.config/heusc`), memory and the audit log
(`~/.local/share/heusc`) then survive reboots. The session trigger lives in
`/etc/profile.d`, not in `/home`, so an empty home still boots into HEUSC.

**B. Install to internal storage.** Boot the stick, open a TTY
(`Ctrl+Alt+F2`), and copy the running system to the target disk. This is the
live system, persisted.

---

## What happens on boot

1. **Plymouth** shows the HEUSC wordmark on black while the kernel starts.
2. **Chromium** opens `/boot` full-screen: one quiet screen - the same wordmark
   and a single hairline that fills as the system arrives.
3. First boot -> the **setup wizard** (`/setup`): language, AI name and voice
   style, safety mode. Apple-inspired, dark only. Answers are written into
   `config.toml`, pinning only values that differ from the hardware defaults.
4. After setup, and on every later boot, the hairline completes and the screen
   hands off to the **AI desktop**: the wordmark shrinks into the orb's
   wordmark, the orb blooms around it, the status fades in. One motion, no page
   change, on an otherwise black screen.

---

## Escape hatches (always present)

| Escape | What it does |
|---|---|
| `Ctrl+Alt+F2` .. `F6` | Real TTY. The AI session stays on F1. |
| `heusc-session` | Restart the AI session from a TTY. |
| `python -m heusc safety kill` | Engage the kill switch from a TTY. |
| Hold `Esc` at boot | Show the GRUB menu (normal + safe mode). |

If the kiosk exits, the session drops to a shell instead of a black screen.

---

## Customising

- **Wordmark / boot splash:** the brand is the single SVG at
  `heusc/web/templates/_wordmark.html` (included by the intro, the desktop orb
  and setup), with a standalone copy at `assets/wordmark.svg`. Plymouth uses
  `profile/airootfs/usr/share/plymouth/themes/heusc/logo.png`, rendered from
  `assets/logo.html`. Replace the SVG once and re-render the PNGs; every screen
  follows.
- **Kernel command line / splash text:**
  `profile/airootfs/root/customize_airootfs.sh`.
- **Packages:** `profile/packages.x86_64` (includes `inter-font` for the UI and
  PipeWire for the orb's microphone).
- **Autologin user / session:** `profile/airootfs/etc/profile.d/heusc-session.sh`
  and `usr/local/bin/heusc-session`.

---

## Known limits of this phase

- **No compositor.** The "desktop" is one full-screen Chromium window (Cage).
  The orb, panes and composer all render inside it. A real compositor is the
  next phase (see `docs/ai-os.md`).
- **No installer yet.** Live boot works; the stick is read-only in practice
  until persistence is set up (above).
- **Secure Boot unsupported.** Signing the image is a later step.
- **Not boot-tested from this repo.** The profile follows Arch/mkarchiso
  conventions and the app is smoke-tested, but real hardware still has to
  confirm it (Wi-Fi firmware, GPU, sleep, audio).
- **No model bundled.** The brain starts as a deterministic rule planner; a
  local model is swapped in later. Nothing is sent anywhere.
