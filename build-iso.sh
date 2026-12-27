#!/bin/bash
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="$REPO_ROOT/out"
ISO_COMMON="$REPO_ROOT/iso-common"
TMP_PROFILE_ROOT="$(mktemp -d /tmp/khione-profiles.XXXXXX)"
# Several GB per edition while it builds. /tmp is held in memory, which is fast;
# point this at a folder on the disk if there isn't enough.
WORK_ROOT="${KHIONE_ISO_WORK:-/tmp}"

# archiso can build as a normal user, in a user namespace that only needs the ID range
# every Arch account gets. Older ones, and accounts without a range, need root.
if [[ "$(id -u)" -ne 0 ]] && grep -q '^ *_unshare()' "$(command -v mkarchiso)" &&
	unshare --map-auto --map-root-user true 2>/dev/null; then
	AS_BUILDER=()
	AS_OWNER=( unshare --map-auto --map-root-user )
else
	AS_BUILDER=( sudo )
	AS_OWNER=( sudo )
fi

cleanup() {
	rm -rf "$TMP_PROFILE_ROOT"
}

trap cleanup EXIT

# Per-edition values that vary across the otherwise-identical archiso profile:
# edition name, iso_label suffix, archinstall hostname, kernel package.
render_template() {
	local template="$1" dest="$2" edition="$3" iso_label_suffix="$4" hostname="$5" kernel="$6"

	sed \
		-e "s/@@EDITION@@/$edition/g" \
		-e "s/@@ISO_LABEL_SUFFIX@@/$iso_label_suffix/g" \
		-e "s/@@HOSTNAME@@/$hostname/g" \
		-e "s/@@KERNEL@@/$kernel/g" \
		"$template" > "$dest"
}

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

prepare_profile() {
	local edition="$1" iso_label_suffix="$2" hostname="$3" kernel="$4"
	local dest_profile="$TMP_PROFILE_ROOT/iso-$edition"
	local installer_dir="$dest_profile/airootfs/root/installer-src"

	mkdir -p "$dest_profile"
	tar --exclude='*.tmpl' --exclude='splash-variants' -C "$ISO_COMMON" -cf - . | tar -C "$dest_profile" -xf -

	# Per-edition boot splash: same cat icon, edition-specific wordmark.
	cp "$ISO_COMMON/splash-variants/splash-$edition.png" "$dest_profile/syslinux/splash.png"

	render_template "$ISO_COMMON/profiledef.sh.tmpl" \
		"$dest_profile/profiledef.sh" "$edition" "$iso_label_suffix" "$hostname" "$kernel"
	chmod 644 "$dest_profile/profiledef.sh"

	render_template "$ISO_COMMON/airootfs/root/arch-install-config.json.tmpl" \
		"$dest_profile/airootfs/root/arch-install-config.json" "$edition" "$iso_label_suffix" "$hostname" "$kernel"
	chmod 644 "$dest_profile/airootfs/root/arch-install-config.json"

	mkdir -p "$installer_dir"
	copy_without_ignored "$installer_dir" install.sh payload
	chmod -R a+rX "$installer_dir"
}

# edition -> "iso_label_suffix hostname kernel"
edition_meta() {
	case "$1" in
		desktop) echo "DSK  Khione-PC   linux" ;;
		server)  echo "SRV  Khione-SVR  linux-lts" ;;
		node)    echo "NODE Khione-NODE linux-lts" ;;
		ulw)     echo "ULW  Khione-ULW  linux" ;;
		*) return 1 ;;
	esac
}
ALL_EDITIONS=(desktop server node ulw)

# ./build-iso.sh [edition] builds just that one; no argument builds all of them.
if [[ $# -gt 0 ]]; then
	if ! edition_meta "$1" >/dev/null; then
		echo "ERROR: Unknown edition '$1'. Valid editions: ${ALL_EDITIONS[*]}" >&2
		exit 1
	fi
	EDITIONS=("$1")
else
	EDITIONS=("${ALL_EDITIONS[@]}")
fi

for edition in "${EDITIONS[@]}"; do
	"${AS_OWNER[@]}" rm -rf "$WORK_ROOT/work-$edition"
done
mkdir -p "$OUT_DIR" "$WORK_ROOT"

for edition in "${EDITIONS[@]}"; do
	read -r suffix hostname kernel <<<"$(edition_meta "$edition")"
	prepare_profile "$edition" "$suffix" "$hostname" "$kernel"
done

declare -A ISO_NAME=(
	[desktop]="Khione_Desktop.iso"
	[server]="Khione_Server.iso"
	[node]="Khione_Node.iso"
	[ulw]="Khione_ULW.iso"
)
for edition in "${EDITIONS[@]}"; do
	rm -f "$OUT_DIR/Khione-$edition-"*.iso
	"${AS_BUILDER[@]}" mkarchiso -v -w "$WORK_ROOT/work-$edition" -o "$OUT_DIR" "$TMP_PROFILE_ROOT/iso-$edition"
	# Several GB per edition, which may be in RAM.
	"${AS_OWNER[@]}" rm -rf "$WORK_ROOT/work-$edition"
	# mkarchiso puts the date in the name.
	mv -f "$OUT_DIR/Khione-$edition-"*.iso "$OUT_DIR/${ISO_NAME[$edition]}"
done

ls -lah "$OUT_DIR"
