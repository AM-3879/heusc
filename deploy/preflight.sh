#!/bin/sh
# HEUSC Linux preflight — one command, no install, no root.
#
#   sh deploy/preflight.sh
#
# Prints what the machine is and whether it can run HEUSC windowed, as a
# kiosk, or from the bootable image. Paste the output back to choose the
# next step.

set -u

ok()      { printf '  [ok]      %s\n' "$*"; }
warn()    { printf '  [warn]    %s\n' "$*"; }
miss()    { printf '  [missing] %s\n' "$*"; }
info()    { printf '  [info]    %s\n' "$*"; }
section() { printf '\n%s\n' "$*"; }
have()    { command -v "$1" >/dev/null 2>&1; }

printf 'HEUSC preflight\n'
printf '===============\n'

# ---------------------------------------------------------------- machine
section 'Machine'
if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    info "OS: ${PRETTY_NAME:-${NAME:-unknown}}"
    info "ID: ${ID:-unknown} (like: ${ID_LIKE:-none})"
else
    warn "OS: /etc/os-release not found"
fi

info "Arch: $(uname -m)"
info "Kernel: $(uname -r)"

VENDOR=""
PRODUCT=""
[ -r /sys/devices/virtual/dmi/id/sys_vendor ] && VENDOR=$(cat /sys/devices/virtual/dmi/id/sys_vendor 2>/dev/null)
[ -r /sys/devices/virtual/dmi/id/product_name ] && PRODUCT=$(cat /sys/devices/virtual/dmi/id/product_name 2>/dev/null)
[ -n "$VENDOR$PRODUCT" ] && info "Model: $VENDOR $PRODUCT"

if [ -r /proc/cpuinfo ]; then
    CPU=$(awk -F: '/model name|Hardware|Processor/ {gsub(/^[ \t]+/, "", $2); print $2; exit}' /proc/cpuinfo)
    CORES=$(getconf _NPROCESSORS_ONLN 2>/dev/null || printf '?')
    info "CPU: ${CPU:-unknown} (${CORES} threads)"
fi

if [ -r /proc/meminfo ]; then
    awk '/MemTotal/ {printf "  [info]    RAM: %.1f GB\n", $2/1048576}' /proc/meminfo
fi

if FREE=$(df -Pk / 2>/dev/null | awk 'NR==2 {printf "%.1f GB free", $4/1048576}'); then
    [ -n "$FREE" ] && info "Disk /: $FREE"
fi

if have lspci; then
    GPU=$(lspci 2>/dev/null | grep -Ei 'vga|3d|display' | head -n 2 | cut -d: -f3- | sed 's/^ //')
    if [ -n "$GPU" ]; then info "GPU: $GPU"; else warn "GPU: not reported by lspci"; fi
else
    warn "GPU: lspci not installed (optional)"
fi

info "Session: ${XDG_SESSION_TYPE:-unknown} / ${XDG_CURRENT_DESKTOP:-unknown}"
[ -d /sys/firmware/efi ] && info "Firmware: UEFI" || info "Firmware: BIOS/legacy"

if have mokutil; then
    SB=$(mokutil --sb-state 2>/dev/null | head -n 1)
    [ -n "$SB" ] && info "Secure Boot: $SB"
fi

case "$(uname -r)" in
    *[Mm]icrosoft*) warn "WSL detected — the UI runs, kiosk and the ISO do not." ;;
esac

if have systemd-detect-virt; then
    VIRT=$(systemd-detect-virt 2>/dev/null || true)
    [ -n "$VIRT" ] && [ "$VIRT" != "none" ] && warn "Virtual machine: $VIRT (glass will be software-rendered)"
fi

# ---------------------------------------------------------------- packages
section 'Packages'
if have pacman; then
    info "Package manager: pacman (Arch)"
elif have apt-get; then
    info "Package manager: apt (Debian/Ubuntu)"
elif have dnf; then
    info "Package manager: dnf (Fedora)"
elif have zypper; then
    info "Package manager: zypper (openSUSE)"
elif have apk; then
    info "Package manager: apk (Alpine)"
else
    warn "Package manager: not recognised"
fi

# ---------------------------------------------------------------- runtime
section 'Runtime'
PY=""
for candidate in python3 python; do
    if have "$candidate"; then PY=$candidate; break; fi
done

if [ -z "$PY" ]; then
    miss "Python: not found (HEUSC needs 3.11+)"
else
    PYV=$("$PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null || printf '?')
    if "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
        ok "Python: $PYV ($PY)"
    else
        miss "Python: $PYV — HEUSC needs 3.11+"
    fi
fi

BROWSER=""
for candidate in chromium chromium-browser google-chrome google-chrome-stable brave-browser; do
    if have "$candidate"; then BROWSER=$candidate; break; fi
done
if [ -n "$BROWSER" ]; then
    ok "Browser: $BROWSER"
else
    miss "Browser: install Chromium (or Chrome)"
fi

# ---------------------------------------------------------------- kiosk
section 'Kiosk (optional)'
for candidate in cage seatd chromium; do
    if have "$candidate"; then ok "$candidate: present"; else warn "$candidate: not installed"; fi
done
have systemctl && ok "systemd: present" || warn "systemd: not present"

if have nmcli; then
    info "NetworkManager: $(nmcli -t -f STATE general 2>/dev/null || printf 'unknown')"
else
    warn "NetworkManager: nmcli not found"
fi

if [ -r /proc/asound/cards ] && ! grep -q 'no soundcards' /proc/asound/cards 2>/dev/null; then
    ok "Audio: sound card present"
else
    warn "Audio: no sound card detected"
fi

if have arecord; then
    MICS=$(arecord -l 2>/dev/null | grep -c '^card ' || true)
    if [ "${MICS:-0}" -gt 0 ]; then ok "Microphone: $MICS capture device(s)"; else warn "Microphone: none reported"; fi
fi

# ---------------------------------------------------------------- verdict
section 'Verdict'
READY=1
if [ -z "$PY" ]; then
    READY=0
elif ! "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    READY=0
fi
[ -n "$BROWSER" ] || READY=0

if [ "$READY" -eq 1 ]; then
    ok "Windowed HEUSC: ready"
else
    miss "Windowed HEUSC: install the missing runtime items above"
fi

if have cage && have chromium; then
    ok "Kiosk HEUSC: cage + chromium present"
else
    warn "Kiosk HEUSC: needs cage and chromium"
fi

if [ "$(uname -m)" = "x86_64" ]; then
    info "Bootable ISO: x86_64, build with deploy/image/build.sh on Arch"
else
    warn "Bootable ISO: the mkarchiso profile is x86_64 only"
fi

printf '\nNext (on this machine, after copying the heusc/ folder here):\n'
printf '  python3 -m venv .venv && . .venv/bin/activate\n'
printf '  pip install -r requirements.txt\n'
printf '  python -m heusc serve\n'
printf '  # open http://127.0.0.1:8420\n'
