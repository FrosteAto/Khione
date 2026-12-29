#!/usr/bin/env bash
# shellcheck disable=SC2034

iso_name="Khione"
iso_label="KHIONE"
iso_publisher="Khione <https://github.com/FrosteAto/Khione> Based On Arch Linux <https://archlinux.org>"
iso_application="Khione installer"
iso_version="$(date --date="@${SOURCE_DATE_EPOCH:-$(date +%s)}" +%Y.%m.%d)"
install_dir="arch"
buildmodes=('iso')
bootmodes=('bios.syslinux'
           'uefi.systemd-boot')
pacman_conf="pacman.conf"
airootfs_image_type="squashfs"
airootfs_image_tool_options=('-comp' 'xz' '-Xbcj' 'x86' '-b' '1M' '-Xdict-size' '1M')
# Test Lab throws its ISOs away, so there quick to make beats small.
if [[ -n "${KHIONE_ISO_QUICK:-}" ]]; then
  airootfs_image_tool_options=('-comp' 'zstd' '-Xcompression-level' '3' '-mem' '1G')
fi
bootstrap_tarball_compression=('zstd' '-c' '-T0' '--auto-threads=logical' '--long' '-19')
file_permissions=(
  ["/etc/shadow"]="0:0:400"
  ["/root"]="0:0:750"
  ["/root/.automated_script.sh"]="0:0:755"
  ["/root/start-install.sh"]="0:0:755"
  ["/root/start-windows.sh"]="0:0:755"
  ["/root/.gnupg"]="0:0:700"
  ["/usr/local/bin/choose-mirror"]="0:0:755"
  ["/usr/local/bin/khione-install"]="0:0:755"
  ["/usr/local/bin/khione-start"]="0:0:755"
  ["/usr/local/bin/Installation_guide"]="0:0:755"
  ["/usr/local/bin/livecd-sound"]="0:0:755"
)
