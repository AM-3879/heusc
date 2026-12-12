#!/usr/bin/env bash
# Runs inside the freshly built airootfs, as root, during mkarchiso.
set -e -u

echo "[HEUSC] customize_airootfs.sh"

# ---------------------------------------------------------------------------
# 1. The kiosk user
# ---------------------------------------------------------------------------
if ! id -u heusc >/dev/null 2>&1; then
  # seatd should create this, but never assume it on a minimal image.
  getent group seat >/dev/null 2>&1 || groupadd --system seat
  useradd -m -G wheel,video,input,audio,seat -s /bin/bash heusc
  echo "heusc:heusc" | chpasswd
fi

# Personal machine: let the kiosk user administer it without a password.
echo 'heusc ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/10-heusc
chmod 440 /etc/sudoers.d/10-heusc

# ---------------------------------------------------------------------------
# 2. HEUSC python environment
# ---------------------------------------------------------------------------
python -m venv /opt/heusc/.venv
/opt/heusc/.venv/bin/pip install --no-cache-dir --upgrade pip
/opt/heusc/.venv/bin/pip install --no-cache-dir -r /opt/heusc/requirements.txt

# ---------------------------------------------------------------------------
# 3. Services
# ---------------------------------------------------------------------------
systemctl enable seatd.service
systemctl enable NetworkManager.service
systemctl enable getty@tty1.service
systemctl set-default multi-user.target

# Voice needs a working audio server for the kiosk user, and no desktop session
# is around to start one. Enable the user units globally so the orb can open the
# microphone and replies can be spoken on a bare tty session.
systemctl --global enable pipewire.socket pipewire-pulse.socket wireplumber.service || true

# ---------------------------------------------------------------------------
# 4. Boot splash (Plymouth)
# ---------------------------------------------------------------------------
# Include the plymouth hook in the initramfs so the logo appears before root
# is mounted, then rebuild the initramfs with the theme baked in.
if ! grep -q '\bplymouth\b' /etc/mkinitcpio.conf; then
  sed -i 's/^HOOKS=.*/HOOKS=(base udev plymouth autodetect modconf kms keyboard keymap consolefont block filesystems fsck)/' /etc/mkinitcpio.conf
fi

cat > /etc/plymouth/plymouthd.conf <<'EOF'
[Daemon]
Theme=heusc
ShowDelay=0
DeviceTimeout=8
EOF

plymouth-set-default-theme heusc
mkinitcpio -P || true

# ---------------------------------------------------------------------------
# 5. Kernel command line: quiet + splash, no cursor, no log spam
# ---------------------------------------------------------------------------
mkdir -p /etc/kernel/cmdline.d
if [ -f /etc/default/grub ]; then
  sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="quiet splash loglevel=3 rd.udev.log_level=3 vt.global_cursor_default=0"/' /etc/default/grub
  sed -i 's/^GRUB_TIMEOUT=.*/GRUB_TIMEOUT=1/' /etc/default/grub
  sed -i 's/^GRUB_TIMEOUT_STYLE=.*/GRUB_TIMEOUT_STYLE=hidden/' /etc/default/grub
fi

echo "[HEUSC] customize_airootfs.sh done"
