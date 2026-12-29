#!/bin/bash
# Makes out/Khione.iso, which installs any of the editions.
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="$REPO_ROOT/out"
ISO_COMMON="$REPO_ROOT/iso-common"
TMP_PROFILE_ROOT="$(mktemp -d /tmp/khione-profiles.XXXXXX)"
PROFILE="$TMP_PROFILE_ROOT/profile"
# Several GB while it builds. /tmp is held in memory, which is fast; point this at a
# folder on the disk if there isn't enough.
WORK_ROOT="${KHIONE_ISO_WORK:-/tmp}"

# archiso can build as a normal user, in a user namespace that only needs the ID range
# every Arch account gets. Older ones, and accounts without a range, need root.
if [[ "$(id -u)" -ne 0 ]] && grep -q '^ *_unshare()' "$(command -v mkarchiso)" &&
	unshare --map-auto --map-root-user true 2>/dev/null; then
	AS_BUILDER=()
	AS_OWNER=( unshare --map-auto --map-root-user )
	IN_NAMESPACE=( -N )
else
	AS_BUILDER=( sudo )
	AS_OWNER=( sudo )
	IN_NAMESPACE=()
fi

cleanup() {
	rm -rf "$TMP_PROFILE_ROOT"
}

trap cleanup EXIT

if [[ $# -gt 0 ]]; then
	echo "ERROR: there's one ISO for every edition now, so nothing goes after ./build-iso.sh." >&2
	exit 1
fi

# Copies files and folders of this one into another, without what git ignores:
# apps and tests leave things behind here, and once there was a password in one.
# A copy downloaded without git only has what belongs.
copy_without_ignored() {
	local dest="$1"
	shift
	if [[ -e "$REPO_ROOT/.git" ]]; then
		git -c safe.directory="$REPO_ROOT" -C "$REPO_ROOT" ls-files -z --cached --others --exclude-standard -- "$@"
	else
		(cd "$REPO_ROOT" && find "$@" -name __pycache__ -prune -o ! -type d -print0)
	fi | tar -C "$REPO_ROOT" --null --files-from=- --ignore-failed-read -cf - | tar -C "$dest" -xf -
}

# Arch doesn't have Calamares, the installer's windows. It's built in a small Arch of its own, from the
# same servers as the ISO's packages and right before them, so the libraries it needs are the ones there.
build_calamares() {
	local root="$WORK_ROOT/work-calamares" packages="$TMP_PROFILE_ROOT/packages" recipe="$ISO_COMMON/calamares/PKGBUILD"
	local -a needs
	mapfile -t needs < <(bash -euc 'source "$1"; printf "%s\n" "${depends[@]}" "${makedepends[@]}"' _ "$recipe")
	"${AS_OWNER[@]}" rm -rf "$root"
	mkdir -p "$root" "$packages"
	"${AS_BUILDER[@]}" pacstrap "${IN_NAMESPACE[@]}" -C "$ISO_COMMON/pacman.conf" "$root" base-devel "${needs[@]}"
	"${AS_BUILDER[@]}" arch-chroot "${IN_NAMESPACE[@]}" "$root" useradd -m builder
	"${AS_OWNER[@]}" install -m644 "$recipe" "$root/home/builder/PKGBUILD"
	"${AS_BUILDER[@]}" arch-chroot "${IN_NAMESPACE[@]}" -u builder "$root" \
		bash -euc "cd /home/builder && PKGDEST=/home/builder PKGEXT=.pkg.tar.zst makepkg"
	"${AS_OWNER[@]}" bash -euc 'cd "$1/home/builder" && tar -cf - calamares-*.pkg.tar.zst' _ "$root" | tar -C "$packages" -xf -
	"${AS_OWNER[@]}" rm -rf "$root"
	repo-add -q "$packages/khione.db.tar.gz" "$packages"/calamares-*.pkg.tar.zst
	printf '\n[khione]\nSigLevel = Optional TrustAll\nServer = file://%s\n' "$packages" >>"$PROFILE/pacman.conf"
}

mkdir -p "$PROFILE" "$OUT_DIR" "$WORK_ROOT"
"${AS_OWNER[@]}" rm -rf "$WORK_ROOT/work-iso"
rm -f "$OUT_DIR/Khione-"*.iso

tar --exclude='./calamares' --exclude=__pycache__ -C "$ISO_COMMON" -cf - . | tar -C "$PROFILE" -xf -
sed -i "s/@@VERSION@@/$(<"$REPO_ROOT/payload/VERSION")/" "$PROFILE/airootfs/etc/calamares/branding/khione/branding.desc"
mkdir -p "$PROFILE/airootfs/root/installer-src"
copy_without_ignored "$PROFILE/airootfs/root/installer-src" install.sh payload
chmod -R a+rX "$PROFILE/airootfs/root/installer-src"

build_calamares
"${AS_BUILDER[@]}" mkarchiso -v -w "$WORK_ROOT/work-iso" -o "$OUT_DIR" "$PROFILE"
# Several GB, which may be in RAM.
"${AS_OWNER[@]}" rm -rf "$WORK_ROOT/work-iso"
# mkarchiso puts the date in the name.
mv -f "$OUT_DIR/Khione-"*.iso "$OUT_DIR/Khione.iso"

ls -lah "$OUT_DIR"
if [[ -z "${KHIONE_ISO_QUICK:-}" ]] && (($(stat -c %s "$OUT_DIR/Khione.iso") >= 2 ** 31)); then
	echo "WARNING: GitHub takes no files of 2 GiB or more, and this one is. Take something out of iso-common/packages.x86_64." >&2
fi
