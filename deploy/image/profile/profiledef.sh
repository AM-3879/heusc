#!/usr/bin/env bash
# shellcheck disable=SC2034
#
# HEUSC live image profile (Arch / mkarchiso).
# Build with:  sudo ./build.sh
#
# The image boots straight into the HEUSC shell: firmware -> GRUB (hidden) ->
# kernel + Plymouth (HEUSC logo) -> autologin -> cage -> chromium --kiosk.
# No desktop environment, no greeter, no panel.

iso_name="heusc"
iso_label="HEUSC"
iso_publisher="HEUSC <https://heusc.local>"
iso_application="HEUSC AI Operating System"
iso_version="$(date --date="@${SOURCE_DATE_EPOCH:-$(date +%s)}" +%Y.%m.%d)"
install_dir="arch"

buildmodes=('iso')

# BIOS + UEFI, so the same stick boots on old and new machines.
# `bios.syslinux` and `uefi.systemd-boot` are the current names; the split
# *.mbr / *.eltorito / uefi-x64.* forms are deprecated in archiso. Each builds
# both the MBR/ESP image and the El Torito entry the ISO needs.
bootmodes=(
  'bios.syslinux'
  'uefi.systemd-boot'
)

arch="x86_64"
pacman_conf="pacman.conf"
airootfs_image_type="squashfs"
airootfs_image_tool_options=('-comp' 'xz' '-Xbcj' 'x86' '-b' '1M' '-Xdict-size' '1M')

bootstrap_tarball_compression=('zstd' '-c' '-T0' '--auto-threads=logical' '--long' '-19')

file_permissions=(
  ["/etc/shadow"]="0:0:400"
  ["/etc/gshadow"]="0:0:400"
  ["/root"]="0:0:750"
  ["/root/customize_airootfs.sh"]="0:0:755"
  ["/usr/local/bin/heusc-session"]="0:0:755"
)
