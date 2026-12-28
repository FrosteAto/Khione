# shellcheck shell=bash
# vst-lib.sh: shared by khione-vst, khione-vst-miku, khione-vst-wineloader and
# khione-fl-studio.
# Installed to /usr/local/lib/khione/vst-lib.sh.
#
# Windows plugins live in Bottles, one bottle per plugin maker, named
# vst-<maker>. These scripts work on the bottles from outside Bottles, always
# with the bottle's own Wine, so a bottle never sees two versions of Wine.
# The folder names below are Bottles' own (checked with Bottles 67.12).

BOTTLES_APP="com.usebottles.bottles"
BOTTLES_DATA="${BOTTLES_DATA:-$HOME/.var/app/$BOTTLES_APP/data/bottles}"
BOTTLES_DIR="$BOTTLES_DATA/bottles"
RUNNERS_DIR="$BOTTLES_DATA/runners"

# The Wine every plugin bottle runs on: the version this was tested with.
# It's a portable build, so Bottles and yabridge can both use the same copy.
VST_RUNNER="kron4ek-wine-9.21-staging-amd64"
VST_RUNNER_URL="https://github.com/Kron4ek/Wine-Builds/releases/download/9.21/wine-9.21-staging-amd64.tar.xz"
VST_RUNNER_SHA256="bf94c1f3271e6e8d7faf259ecaf3043ba01986191473350b4e4d3c3e344809ce"
VST_RUNNER_TOPDIR="wine-9.21-staging-amd64"

# FL Studio isn't a bottle: it needs a newer Wine than the plugins can have. The
# other tools call it fl-studio.
FL_STUDIO="${XDG_DATA_HOME:-$HOME/.local/share}/khione/fl-studio"
# shellcheck disable=SC2034  # the other two write and remove it
FL_STUDIO_MENU="${XDG_DATA_HOME:-$HOME/.local/share}/applications/khione-fl-studio.desktop"

is_fl_studio() { [[ "$1" == vst-fl-studio && -d "$FL_STUDIO" ]]; }

# From here on, wine, wineserver and winetricks work on FL Studio, with Arch's
# Wine. Installers don't get to add to the menu or take over kinds of files.
use_fl_studio_wine() {
  export WINEPREFIX="$FL_STUDIO" WINEDEBUG=-all WINEDLLOVERRIDES=winemenubuilder.exe=d
}

# A step the person should see. The window shows these lines and keeps the
# rest under "Details".
say() { printf ':: %s\n' "$*"; }

bottle_path() { printf '%s/%s\n' "$BOTTLES_DIR" "$1"; }

bottle_exists() { [[ -f "$BOTTLES_DIR/$1/bottle.yml" ]]; }

# Every plugin bottle, by folder name.
vst_bottles() {
  local b
  for b in "$BOTTLES_DIR"/vst-*/; do
    b="$(basename "$b")"
    if bottle_exists "$b"; then printf '%s\n' "$b"; fi
  done
}

# The bottle for a maker: "Native Instruments" and "vst-native-instruments"
# both give vst-native-instruments. Fails on a name with no usable letters.
bottle_name() {
  local name="${1#vst-}"
  if [[ -n "$name" && "$name" != */* ]] && bottle_exists "vst-$name"; then
    printf 'vst-%s\n' "$name"
    return 0
  fi
  name="$(tr '[:upper:]' '[:lower:]' <<<"$name" | sed -E 's/[^a-z0-9]+/-/g; s/^-+//; s/-+$//')"
  [[ -n "$name" ]] || return 1
  printf 'vst-%s\n' "$name"
}

# The wine program a bottle runs on.
bottle_wine() {
  local runner
  bottle_exists "$1" || return 1
  runner="$(sed -n 's/^Runner:[[:space:]]*//p' "$BOTTLES_DIR/$1/bottle.yml" | head -n 1 | tr -d "\"'")"
  [[ -n "$runner" && -x "$RUNNERS_DIR/$runner/bin/wine" ]] || return 1
  printf '%s\n' "$RUNNERS_DIR/$runner/bin/wine"
}

# From here on, wine, wineserver and winetricks work on this bottle.
use_bottle_wine() {
  local wine
  if ! wine="$(bottle_wine "$1")"; then
    echo "The bottle $1 uses a Wine version that isn't in $RUNNERS_DIR." >&2
    return 1
  fi
  export WINEPREFIX="$BOTTLES_DIR/$1"
  export PATH="${wine%/*}:$PATH"
  export WINE="$wine" WINELOADER="$wine" WINESERVER="${wine%/*}/wineserver"
}

winetricks_once() {
  grep -Fxqs "$1" "$WINEPREFIX/winetricks.log" && return 0
  WINEDEBUG=-all winetricks -q "$1"
}

bottles_cli() { flatpak run --command=bottles-cli "$BOTTLES_APP" "$@"; }

ensure_vst_runner() {
  [[ -x "$RUNNERS_DIR/$VST_RUNNER/bin/wine" ]] && return 0
  local tmp
  say "Downloading Wine 9.21 for your plugins (60 MB, only the first time)"
  mkdir -p "$RUNNERS_DIR"
  tmp="$(mktemp -d "$BOTTLES_DATA/khione-runner.XXXXXX")"
  if ! curl -fsSL -o "$tmp/runner.tar.xz" "$VST_RUNNER_URL"; then
    echo "The download failed: $VST_RUNNER_URL" >&2
  elif ! sha256sum -c --quiet - <<<"$VST_RUNNER_SHA256  $tmp/runner.tar.xz"; then
    echo "The Wine download isn't the file it should be, so it wasn't used." >&2
  elif tar -xJf "$tmp/runner.tar.xz" -C "$tmp"; then
    mv "$tmp/$VST_RUNNER_TOPDIR" "$RUNNERS_DIR/$VST_RUNNER"
  fi
  rm -rf "$tmp"
  [[ -x "$RUNNERS_DIR/$VST_RUNNER/bin/wine" ]]
}

# DXVK is Vulkan-based Direct3D. Wine's own stand-in files carry its name.
bottle_has_dxvk() {
  local dll="$BOTTLES_DIR/$1/drive_c/windows/system32/dxgi.dll"
  [[ -f "$dll" ]] && ! head -c 256 "$dll" | grep -qaE 'Wine (builtin|placeholder) DLL'
}

# Many plugins (everything made with JUCE 7) wait for the screen's refresh
# through Direct3D before they redraw. Wine can't do that by itself: the
# plugin's window stays frozen while its sound works. DXVK can.
ensure_dxvk() {
  local version
  bottle_has_dxvk "$1" && return 0
  version="$(find "$BOTTLES_DATA/dxvk" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' 2>/dev/null \
    | grep -E '^dxvk-[0-9.]+$' | sort -V | tail -n 1 || true)"
  if [[ -n "$version" ]]; then
    say "Turning on DXVK, which plugin windows need"
    # Two calls: Bottles installs it with the first and shows it as on with the second.
    if bottles_cli edit -b "$1" --dxvk "$version"; then
      bottles_cli edit -b "$1" --params dxvk:true || true
    fi
  fi
  bottle_has_dxvk "$1" ||
    echo "WARNING: DXVK isn't on in $1. Some plugins' windows may look frozen." >&2
}

# Make a plugin bottle, or get an existing one ready.
prepare_bottle() {
  if ! flatpak info "$BOTTLES_APP" >/dev/null 2>&1; then
    echo "Bottles isn't installed. Install it with: flatpak install flathub $BOTTLES_APP" >&2
    return 1
  fi
  if ! bottle_exists "$1"; then
    if [[ -e "$BOTTLES_DIR/$1" ]]; then
      echo "There's a folder in the way that isn't a bottle: $BOTTLES_DIR/$1" >&2
      return 1
    fi
    ensure_vst_runner || return 1
    say "Making the bottle $1 (a minute or two)"
    bottles_cli new --bottle-name "$1" --environment custom --runner "$VST_RUNNER" --arch win64 || true
    if ! bottle_exists "$1"; then
      echo "Bottles couldn't make $1. Open Bottles once, finish its welcome screens, then try again." >&2
      return 1
    fi
  fi
  ensure_dxvk "$1"
}

# The folders inside a bottle that plugins are installed to, in any letter case.
bottle_plugin_dirs() {
  local c="$BOTTLES_DIR/$1/drive_c"
  [[ -d "$c" ]] || return 0
  find "$c" -maxdepth 5 -type d \( \
    -ipath "$c/Program Files/Common Files/VST3" -o \
    -ipath "$c/Program Files/Common Files/CLAP" -o \
    -ipath "$c/Program Files/Common Files/VST2" -o \
    -ipath "$c/Program Files/Common Files/Steinberg/VST2" -o \
    -ipath "$c/Program Files/Steinberg/VstPlugins" -o \
    -ipath "$c/Program Files/VstPlugins" -o \
    -ipath "$c/VST2" -o \
    -ipath "$c/VST3" \) 2>/dev/null | sort
}

# The links to Windows plugins that yabridge has put where Bitwig looks, as
# pairs: the link, then the file it points at.
bridge_links() {
  local dir
  for dir in "$HOME/.vst/yabridge" "$HOME/.vst3/yabridge" "$HOME/.clap/yabridge"; do
    [[ -d "$dir" ]] || continue
    find "$dir" -type l \( -name '*.dll' -o -name '*.clap-win' -o -path '*/Contents/x86*-win/*.vst3' \) \
      -printf '%p\0%l\0'
  done
}

# What Bitwig can see from the bottles: bottle, plugin and format, with tabs between.
bridged_plugins() {
  local link target name format
  while IFS= read -r -d '' link && IFS= read -r -d '' target; do
    [[ "$target" == "$BOTTLES_DIR"/*/* && -e "$target" ]] || continue
    name="$(basename "$link")"
    case "$name" in
      *.dll) format=VST2 ;;
      *.vst3) format=VST3 ;;
      *) format=CLAP ;;
    esac
    target="${target#"$BOTTLES_DIR"/}"
    printf '%s\t%s\t%s\n' "${target%%/*}" "${name%.*}" "$format"
  done < <(bridge_links) | LC_ALL=C sort -u
}

# Forget plugins and bottles that are gone. "yabridgectl sync --prune" would
# do this too, but it deletes every Linux plugin it doesn't know in each
# folder it walks, so it's never used here.
forget_missing_plugins() {
  local link target dir
  while IFS= read -r dir; do
    if [[ "$dir" == "$BOTTLES_DIR"/* && ! -d "$dir" ]]; then yabridgectl rm "$dir"; fi
  done < <(yabridgectl list 2>/dev/null)
  while IFS= read -r dir; do
    if [[ "$dir" == "$BOTTLES_DIR"/* && ! -d "$dir" ]]; then yabridgectl blacklist rm "$dir"; fi
  done < <(yabridgectl blacklist list 2>/dev/null)
  while IFS= read -r -d '' link && IFS= read -r -d '' target; do
    [[ "$target" == "$BOTTLES_DIR"/* && ! -e "$target" ]] || continue
    case "$link" in
      *.dll) rm -f -- "$link" "${link%.dll}.so" ;;
      *.clap-win) rm -f -- "$link" "${link%-win}" ;;
      *) rm -rf -- "${link%/Contents/*}" ;;
    esac
  done < <(bridge_links)
}

# Give every bottle's plugins to yabridge, which makes Linux copies of them
# where Bitwig looks: ~/.vst/yabridge, ~/.vst3/yabridge and ~/.clap/yabridge.
connect_plugins() {
  local name dir junction known
  if ! command -v yabridgectl >/dev/null 2>&1; then
    echo "yabridgectl is missing. Install it with: sudo pacman -S yabridgectl" >&2
    return 1
  fi
  # Bitwig only watches the folders that were there when it started.
  mkdir -p "$HOME/.vst/yabridge" "$HOME/.vst3/yabridge" "$HOME/.clap/yabridge"
  forget_missing_plugins
  known="$(yabridgectl list 2>/dev/null || true)"
  while IFS= read -r name; do
    while IFS= read -r dir; do
      grep -Fxq -- "$dir" <<<"$known" || yabridgectl add "$dir"
      # Wine keeps Windows' folder links in .REPARSE_POINT. One of them can
      # lead to the whole PC, and yabridgectl would search all of it.
      while IFS= read -r junction; do
        yabridgectl blacklist add "$junction"
      done < <(find "$dir" -type d -name .REPARSE_POINT -prune 2>/dev/null)
    done < <(bottle_plugin_dirs "$name")
  done < <(vst_bottles)
  # Its check after syncing would start Wine in ~/.wine, which plugins don't use.
  yabridgectl sync --no-verify
}

# Run a Windows program in the bottle that use_bottle_wine chose, with any options
# it should get. An installer can leave something running for ever, so SIGUSR1 (the window's "I've finished"
# button) or Ctrl+C stops the waiting, without closing the program.
stop_waiting=""
allow_stop_waiting() { trap 'stop_waiting=1' USR1 INT; }
wait_for() { if [[ -z "$stop_waiting" ]]; then wait "$1" || true; fi; }

run_installer() {
  local -a cmd=(wine "$@")
  if [[ "${1,,}" == *.msi ]]; then cmd=(wine msiexec /i "$@"); fi
  # The window offers its "I've finished" button while the step starts with "Waiting for".
  say "Waiting for the installer $(basename "$1"). Go through its windows and keep the folders it suggests"
  WINEDEBUG=-all "${cmd[@]}" &
  wait_for $!
}
