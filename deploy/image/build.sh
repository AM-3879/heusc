#!/usr/bin/env bash
#
# Build the HEUSC live image.
#
#   sudo ./build.sh
#
# Requirements (on an Arch Linux build host):
#   pacman -S archiso
#   /etc/pacman.d/mirrorlist must be populated
#
# Output: ./out/heusc-<date>-x86_64.iso
# Write it to a USB stick with:  sudo dd if=out/heusc-*.iso of=/dev/sdX bs=4M status=progress oflag=sync
#
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"       # repo root (contains heusc/ and requirements.txt)
PROFILE="$HERE/profile"
WORK="$HERE/work"
OUT="$HERE/out"

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  echo "error: run as root (sudo $0) - mkarchiso needs it" >&2
  exit 1
fi

if ! command -v mkarchiso >/dev/null 2>&1; then
  echo "error: mkarchiso not found. Install it with: pacman -S archiso" >&2
  exit 1
fi

if [ ! -f "$REPO/heusc/__main__.py" ]; then
  echo "error: cannot find heusc package at $REPO/heusc" >&2
  exit 1
fi

echo "[HEUSC] staging source into the image root"
DEST="$PROFILE/airootfs/opt/heusc"
rm -rf "$DEST"
mkdir -p "$DEST"
cp -r "$REPO/heusc" "$DEST/heusc"
cp "$REPO/requirements.txt" "$DEST/requirements.txt"
[ -f "$REPO/README.md" ] && cp "$REPO/README.md" "$DEST/README.md"
cat > "$DEST/run.sh" <<'EOF'
#!/bin/sh
cd /opt/heusc
exec /opt/heusc/.venv/bin/python -m heusc "$@"
EOF
chmod +x "$DEST/run.sh"

echo "[HEUSC] making scripts executable"
chmod +x "$PROFILE/airootfs/root/customize_airootfs.sh"
chmod +x "$PROFILE/airootfs/usr/local/bin/heusc-session"
chmod +x "$PROFILE/airootfs/etc/profile.d/heusc-session.sh" || true

mkdir -p "$WORK" "$OUT"

echo "[HEUSC] building ISO (this pulls packages and builds the squashfs; expect a while)"
mkarchiso -v -w "$WORK" -o "$OUT" "$PROFILE"

echo
echo "[HEUSC] done. Images in $OUT:"
ls -lh "$OUT"
