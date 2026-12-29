"""Tests for the Windows plugin tools in payload/editions/desktop/audio: khione-vst,
khione-vst-miku, khione-vst-wineloader, khione-fl-studio and the Windows Plugins window.

Everything runs in a temporary HOME with made-up bottles and stand-ins for Bottles, Wine and
yabridgectl, so no Windows program, download or window is involved.

    python3 -I tools/tests/test_khione_vst.py -v
"""
import importlib.machinery
import importlib.util
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from hashlib import sha256
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
AUDIO = REPO / "payload/editions/desktop/audio"
RUNNER = "kron4ek-wine-9.21-staging-amd64"
WINDOWS = b"MZ\x90\0"  # how every Windows program and plugin starts
VST3 = "Program Files/Common Files/VST3"

# Bottles' command line: makes a bottle, and turns DXVK on.
FLATPAK = r'''#!/bin/bash
echo "flatpak $*" >>"$LOG"
[[ "$1" == info ]] && exit "${NO_BOTTLES:-0}"
shift 3
command="$1"; shift
while (($#)); do case "$1" in
  --bottle-name | -b) name="$2" ;; --runner) runner="$2" ;; --dxvk) dxvk="$2" ;;
esac; shift; done
b="$BOTTLES_DATA/bottles/$name"
if [[ "$command" == new ]]; then
  mkdir -p "$b/drive_c/windows/system32"
  echo "Runner: $runner" >"$b/bottle.yml"
  printf 'MZ Wine builtin DLL' >"$b/drive_c/windows/system32/dxgi.dll"
elif [[ -n "${dxvk:-}" ]]; then
  printf 'MZ This program cannot be run in DOS mode' >"$b/drive_c/windows/system32/dxgi.dll"
fi
'''

# Wine: "installs" whatever $INSTALLS says for an installer of that name.
WINE = r'''#!/bin/bash
echo "wine ${WINEPREFIX##*/} $*" >>"$LOG"
[[ "$1" == reg && "$5" == ACP ]] && echo '"ACP"="932"' >>"$WINEPREFIX/system.reg"
[[ "$1" == regedit ]] && cat >"$WINEPREFIX/user.reg"
for last; do :; done
while IFS='|' read -r installer result; do
  if [[ -n "$installer" && "$*" == *"$installer"* ]]; then
    mkdir -p "$(dirname "$WINEPREFIX/drive_c/$result")"
    printf 'MZ' >"$WINEPREFIX/drive_c/$result"
  fi
done <<<"${INSTALLS:-}"
[[ "$last" == *stays-open.exe ]] && exec sleep 30
exit 0
'''

# yabridgectl: the parts khione-vst uses, following folder links like the real one.
YABRIDGECTL = r'''#!/usr/bin/python3 -I
import os, sys
from pathlib import Path
from unittest import mock
home, args = Path(os.environ["HOME"]), sys.argv[1:]
with open(os.environ["LOG"], "a") as log:
    print("yabridgectl", *args, file=log)
store = home / ("blacklist" if args[0] == "blacklist" else "folders")
def lines(path): return path.read_text().splitlines() if path.exists() else []
if args[0] == "blacklist": args = args[1:]
if args[0] == "list": print("\n".join(lines(store)))
elif args[0] == "add": store.write_text("\n".join(dict.fromkeys(lines(store) + [args[1]])))
elif args[0] == "rm": store.write_text("\n".join(l for l in lines(store) if l != args[1]))
elif args[0] == "sync":
    skip = lines(home / "blacklist")
    for folder in lines(home / "folders"):
        for top, dirs, files in os.walk(folder, followlinks=True):
            dirs[:] = [d for d in dirs if os.path.join(top, d) not in skip]
            for f in files:
                stem, ext = os.path.splitext(f)
                source = os.path.join(top, f)
                if f == "outside-the-bottle": sys.exit("walked out of the bottle")
                if ext == ".vst3": link = home / ".vst3/yabridge" / f / "Contents/x86_64-win" / f
                elif ext == ".dll": link = home / ".vst/yabridge" / f
                elif ext == ".clap": link = home / ".clap/yabridge" / (f + "-win")
                else: continue
                link.parent.mkdir(parents=True, exist_ok=True)
                if not link.is_symlink(): link.symlink_to(source)
                if ext == ".dll": link.with_suffix(".so").touch()
                if ext == ".clap": link.with_name(f).touch()
'''


class Bottles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home, self.bin, self.log = self.tmp / "home", self.tmp / "bin", self.tmp / "log"
        self.downloads = self.tmp / "downloads"
        self.data = self.tmp / "bottles data"
        self.bottles = self.data / "bottles"
        for folder in (self.home, self.bin, self.downloads, self.bottles, self.data / "dxvk/dxvk-3.1.1",
                       self.data / "dxvk/dxvk-3.0", self.data / "dxvk/dxvk-async-9"):
            folder.mkdir(parents=True)
        self.log.touch()
        self.program(self.bin / "flatpak", FLATPAK)
        self.program(self.bin / "yabridgectl", YABRIDGECTL)
        self.program(self.bin / "system-wine", '#!/bin/bash\necho "system loader=${WINELOADER:-none} $*"\n')
        self.program(self.bin / "winetricks", '#!/bin/bash\necho "winetricks $*" >>"$LOG"\necho "$2" >>"$WINEPREFIX/winetricks.log"\n')
        self.wine = self.data / "runners" / RUNNER / "bin/wine"
        self.program(self.wine, WINE)
        for tool in ("wineserver", "wineboot"):
            self.program(self.wine.with_name(tool), f'#!/bin/bash\necho "{tool} $*" >>"$LOG"\n')
        self.env = {
            "HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "LOG": str(self.log),
            "BOTTLES_DATA": str(self.data), "KHIONE_VST_LIB": str(AUDIO / "vst-lib.sh"),
            "KHIONE_SYSTEM_WINE": str(self.bin / "system-wine"), "KHIONE_SYSTEM_FONTS": str(self.tmp / "fonts"),
        }

    @staticmethod
    def program(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)

    def bottle(self, name, *plugins, runner=RUNNER, dxvk=True):
        """A bottle with these files in its drive C."""
        root = self.bottles / name
        self.file(root / "drive_c/windows/system32/dxgi.dll", b"MZ native" if dxvk else b"MZ Wine builtin DLL")
        (root / "bottle.yml").write_text(f"Name: {name}\nRunner: '{runner}'\n")
        for plugin in plugins:
            self.file(root / "drive_c" / plugin)
        return root

    @staticmethod
    def file(path, data=WINDOWS):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def zip(self, name, *members, data=WINDOWS):
        path = self.downloads / name
        with zipfile.ZipFile(path, "w") as z:
            for member in members:
                z.writestr(member, data)
        return path

    def run_tool(self, tool, *args, ok=True, **env):
        done = subprocess.run([str(AUDIO / tool), *map(str, args)], env={**self.env, **env}, capture_output=True,
                              text=True, check=False, stdin=subprocess.DEVNULL, timeout=60)
        if ok is not None:
            self.assertEqual(done.returncode == 0, ok, done.stdout + done.stderr)
        return done

    def vst(self, *args, **options):
        return self.run_tool("khione-vst", *args, **options)

    def listed(self):
        return self.vst("list", "--plain").stdout.splitlines()

    def logged(self, start):
        return [line for line in self.log.read_text().splitlines() if line.startswith(start)]


class AddingPlugins(Bottles):
    def test_an_installer_gets_a_new_bottle_with_dxvk(self):
        setup = self.file(self.downloads / "Some Synth Setup.exe")
        out = self.vst("install", "Some Maker!", setup, INSTALLS=f"Setup.exe|{VST3}/Some Synth.vst3").stdout
        self.assertEqual(self.listed(), ["vst-some-maker\tSome Synth\tVST3"])
        self.assertIn(":: Added: Some Synth\n", out)
        self.assertIn(f"wine vst-some-maker {setup}", self.logged("wine "))
        self.assertIn("--dxvk dxvk-3.1.1", "\n".join(self.logged("flatpak")))
        self.assertIn("--params dxvk:true", "\n".join(self.logged("flatpak")))
        self.assertIn(f"--environment custom --runner {RUNNER}", "\n".join(self.logged("flatpak")))

    def test_a_second_plugin_goes_into_the_same_bottle(self):
        self.bottle("vst-Some-Maker", f"{VST3}/One.vst3")
        self.vst("sync")
        out = self.vst("install", "Some-Maker", self.file(self.downloads / "Two.vst3")).stdout
        self.assertIn(":: Added: Two\n", out)
        self.assertEqual(self.listed(), ["vst-Some-Maker\tOne\tVST3", "vst-Some-Maker\tTwo\tVST3"])
        self.assertFalse(self.logged("flatpak run"))

    def test_dxvk_is_turned_on_in_a_bottle_made_without_it(self):
        self.bottle("vst-x", dxvk=False)
        self.vst("install", "x", self.file(self.downloads / "a.clap"))
        self.assertTrue(self.logged("flatpak run"))

    def test_an_msi_goes_through_msiexec(self):
        self.bottle("vst-x")
        msi = self.file(self.downloads / "Thing.MSI")
        self.vst("install", "x", msi)
        self.assertEqual(self.logged("wine "), [f"wine vst-x msiexec /i {msi}"])

    def test_plain_plugins_go_where_their_kind_belongs(self):
        root = self.bottle("vst-x") / "drive_c"
        (root / "Program Files/Steinberg/VSTPLUGINS").mkdir(parents=True)
        bundle = self.downloads / "Bundle.vst3"
        self.file(bundle / "Contents/x86_64-win/Bundle.vst3")
        self.vst("install", "x", bundle, self.file(self.downloads / "a.clap"), self.file(self.downloads / "b.dll"))
        self.assertTrue((root / VST3 / "Bundle.vst3/Contents/x86_64-win/Bundle.vst3").is_file())
        self.assertTrue((root / "Program Files/Common Files/CLAP/a.clap").is_file())
        self.assertTrue((root / "Program Files/Steinberg/VSTPLUGINS/b.dll").is_file())

    def test_adding_a_plugin_again_replaces_it(self):
        root = self.bottle("vst-x") / "drive_c" / VST3
        self.file(root / "A.vst3/Contents/x86_64-win/A.vst3")
        self.file(root / "A.vst3/Contents/Resources/old")
        self.file(self.downloads / "A.vst3/Contents/x86_64-win/A.vst3", b"MZ new")
        self.vst("install", "x", self.downloads / "A.vst3")
        self.assertEqual((root / "A.vst3/Contents/x86_64-win/A.vst3").read_bytes(), b"MZ new")
        self.assertFalse((root / "A.vst3/Contents/Resources").exists())

    def test_a_linux_plugin_is_refused(self):
        self.bottle("vst-x")
        done = self.vst("install", "x", self.file(self.downloads / "a.clap", b"\x7fELF"), ok=False)
        self.assertIn("a.clap isn't a 64-bit Windows plugin", done.stderr)

    def test_a_zip_with_an_installer_runs_the_64_bit_one(self):
        self.bottle("vst-x")
        pack = self.zip("Pack.zip", "Pack/Setup x86.exe", "Pack/Setup x86_64.exe", "Pack/readme.txt")
        self.vst("install", "x", pack)
        self.assertEqual(len(self.logged("wine ")), 1)
        self.assertTrue(self.logged("wine ")[0].endswith("/Pack/Setup x86_64.exe"))
        self.assertEqual(list((self.home / ".cache/khione").iterdir()), [], "what was unpacked is still there")

    def test_a_zip_of_plugins_is_copied_newest_kind_first(self):
        root = self.bottle("vst-x") / "drive_c"
        pack = self.zip("Pack.zip", "Win32/A.vst3", "Win64/A.vst3", "Win64/A.dll", "__MACOSX/Win64/._B.vst3")
        self.vst("install", "x", pack)
        self.assertEqual(self.listed(), ["vst-x\tA\tVST3"])
        self.assertFalse((root / "Program Files/Steinberg").exists())

    def test_a_zip_with_several_installers_says_so(self):
        self.bottle("vst-x")
        done = self.vst("install", "x", self.zip("Two.zip", "One.exe", "Two.exe"), ok=False)
        self.assertIn("  One.exe\n  Two.exe\n", done.stderr)
        self.assertFalse(self.logged("wine "))

    def test_a_zip_with_nothing_to_install_says_so(self):
        self.bottle("vst-x")
        done = self.vst("install", "x", self.zip("Presets.zip", "a.fxp"), ok=False)
        self.assertIn("no Windows installer or plugin in Presets.zip", done.stderr)

    def test_an_installer_that_leaves_something_open_can_be_skipped(self):
        self.bottle("vst-x")
        setup = self.file(self.downloads / "stays-open.exe")
        with subprocess.Popen([str(AUDIO / "khione-vst"), "install", "x", str(setup)], env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as tool:
            line = ""
            while not line.startswith(":: Waiting for "):
                line = tool.stdout.readline()
                self.assertTrue(line)
            time.sleep(0.3)
            tool.send_signal(signal.SIGUSR1)
            started = time.monotonic()
            self.assertEqual(tool.wait(timeout=15), 0)
            self.assertLess(time.monotonic() - started, 10)
        self.assertTrue(self.logged("yabridgectl sync"))

    def test_without_bottles_it_says_what_to_install(self):
        done = self.vst("install", "x", self.file(self.downloads / "a.exe"), ok=False, NO_BOTTLES="1")
        self.assertIn("Bottles isn't installed", done.stderr)

    def test_names_that_cant_be_bottles_are_refused(self):
        file = self.file(self.downloads / "a.exe")
        for name in ("", "vst-", "../..", "///", "日本"):
            self.assertIn("can't be used as a name", self.vst("install", name, file, ok=False).stderr, name)
        self.assertEqual(list(self.bottles.iterdir()), [])


class ConnectingToBitwig(Bottles):
    def test_every_plugin_folder_is_found_in_any_letter_case(self):
        self.bottle("vst-crypton", "Program Files/Vstplugins/Piapro Studio VSTi.dll")
        self.bottle("vst-x", "Program Files/Common Files/Steinberg/VST2/deep.dll", "VST2/a.dll",
                    "Program Files/common files/clap/b.clap")
        self.bottle("games", "Program Files/VstPlugins/not-a-plugin-bottle.dll")
        self.vst("sync")
        self.assertEqual(self.listed(), ["vst-crypton\tPiapro Studio VSTi\tVST2", "vst-x\ta\tVST2", "vst-x\tb\tCLAP",
                                         "vst-x\tdeep\tVST2"])

    def test_folder_links_out_of_the_bottle_arent_followed(self):
        self.file(self.tmp / "whole pc/outside-the-bottle")
        root = self.bottle("vst-x", f"{VST3}/Surge/Surge.vst3") / "drive_c" / VST3 / "Surge/.REPARSE_POINT"
        root.mkdir()
        (root / "SurgeData").symlink_to(self.tmp / "whole pc")
        self.vst("sync")
        self.assertEqual(self.listed(), ["vst-x\tSurge\tVST3"])

    def test_prune_is_never_used(self):
        self.bottle("vst-x", "VST2/a.dll")
        self.vst("sync")
        self.vst("remove", "x", "--yes")
        self.assertEqual(set(self.logged("yabridgectl sync")), {"yabridgectl sync --no-verify"})

    def test_plugins_that_are_gone_are_forgotten_and_others_kept(self):
        self.bottle("vst-x", f"{VST3}/a.vst3", "VST2/b.dll", "Program Files/Common Files/CLAP/c.clap", "VST2/kept.dll")
        gone = self.bottle("vst-gone", f"{VST3}/g.vst3")
        self.vst("sync")
        mine = self.file(self.home / ".vst/yabridge/mine.so")
        for name in (f"{VST3}/a.vst3", "VST2/b.dll", "Program Files/Common Files/CLAP/c.clap"):
            (self.bottles / "vst-x/drive_c" / name).unlink()
        shutil.rmtree(gone)
        self.vst("sync")
        self.assertEqual(self.listed(), ["vst-x\tkept\tVST2"])
        left = sorted(p.name for d in (".vst", ".vst3", ".clap") for p in (self.home / d / "yabridge").iterdir())
        self.assertEqual(left, ["kept.dll", "kept.so", "mine.so"])
        self.assertTrue(mine.exists())
        self.assertNotIn("vst-gone", (self.home / "folders").read_text())

    def test_removing_a_maker(self):
        self.bottle("vst-x", "VST2/a.dll")
        self.bottle("vst-y", "VST2/b.dll")
        self.vst("sync")
        self.vst("remove", "x", ok=False)  # nobody there to say yes
        self.assertTrue((self.bottles / "vst-x").exists())
        self.vst("remove", "vst-x", "--yes")
        self.assertEqual(self.listed(), ["vst-y\tb\tVST2"])
        self.assertEqual([p.name for p in self.bottles.iterdir()], ["vst-y"])
        for name in ("nobody", "", "..", "../bottles"):
            self.vst("remove", name, "--yes", ok=False)
        self.assertTrue((self.bottles / "vst-y").exists())

    def test_the_folders_bitwig_watches_are_there_before_the_first_plugin(self):
        self.vst("sync")
        for folder in (".vst", ".vst3", ".clap"):
            self.assertTrue((self.home / folder / "yabridge").is_dir())

    def test_the_list_shows_makers_without_plugins(self):
        self.assertEqual(self.listed(), [])
        self.bottle("vst-x")
        self.assertEqual(self.listed(), ["vst-x\t\t"])
        self.assertIn("no plugins connected", self.vst("list").stdout)


class WhichWine(Bottles):
    def wineloader(self, prefix):
        env = {"WINEPREFIX": str(prefix), "WINELOADER": str(AUDIO / "khione-vst-wineloader")}
        return self.run_tool("khione-vst-wineloader", "yabridge-host.exe", "x", **env).stdout.strip()

    def test_a_plugin_runs_on_its_bottles_wine(self):
        root = self.bottle("vst-x")
        self.program(self.wine, '#!/bin/bash\necho "loader=$WINELOADER $*"\n')
        for prefix in (root, f"{root}/"):
            self.assertEqual(self.wineloader(prefix), f"loader={self.wine} yabridge-host.exe x")

    def test_anything_else_runs_on_the_systems_wine(self):
        for prefix in (self.home / ".wine", self.bottle("vst-x", runner="not-here-1.0"), ""):
            self.assertEqual(self.wineloader(prefix), "system loader=none yabridge-host.exe x")


class RunnerDownload(Bottles):
    def download(self, checksum=None):
        shutil.rmtree(self.data / "runners")
        fake = self.file(self.tmp / "wine-9.21-staging-amd64/bin/wine", b"#!/bin/sh\n")
        fake.chmod(0o755)
        tarball = self.tmp / "runner.tar.xz"
        with tarfile.open(tarball, "w:xz") as tar:
            tar.add(fake.parents[1], "wine-9.21-staging-amd64")
        self.program(self.bin / "curl", f'#!/bin/bash\ncp "{tarball}" "$3"\n')
        script = f'source "{AUDIO}/vst-lib.sh"; VST_RUNNER_SHA256="{checksum or sha256(tarball.read_bytes()).hexdigest()}"; ensure_vst_runner'
        return subprocess.run(["bash", "-euc", script], env=self.env, capture_output=True, text=True, check=False)

    def test_the_download_becomes_a_runner(self):
        self.assertEqual(self.download().returncode, 0)
        self.assertTrue(self.wine.exists())
        self.assertFalse(list(self.data.glob("khione-runner.*")))

    def test_a_download_that_was_changed_is_refused(self):
        done = self.download("0" * 64)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("isn't the file it should be", done.stderr)
        self.assertFalse(self.wine.exists())
        self.assertFalse(list(self.data.glob("khione-runner.*")))


class Miku(Bottles):
    PACK = "HATSUNE_MIKU_V4X_BUNDLE_Win"
    CRYPTON = f"{PACK}/Crypton Software Installer (64bit)"
    MEMBERS = [f"{CRYPTON}/Mutant/ja-JP/MutantInstaller x64.msi", f"{CRYPTON}/Mutant/en-US/MutantInstaller x64.msi",
               f"{CRYPTON}/PiaproStudio/ja-JP/PiaproStudioInstaller x64.msi",
               f"{CRYPTON}/PiaproStudio/en-US/PiaproStudioInstaller x64.msi",
               f"{PACK}/MIKU V4X Installer/setup.exe", f"{PACK}/MIKU V4 English Installer/setup.exe"]
    VOICES = "Program Files (x86)/Common Files/VOCALOID4/voicelib"
    INSTALLS = "\n".join([
        "MutantInstaller x64.msi|Program Files/Vstplugins/Mutant VSTi.dll",
        "PiaproStudioInstaller x64.msi|Program Files/Vstplugins/Piapro Studio VSTi.dll",
        f"MIKU V4X Installer/setup.exe|{VOICES}/A/MIKU_V4X_Soft_EVEC.ddb",
        f"MIKU V4 English Installer/setup.exe|{VOICES}/B/MIKU_V4_English.ddb"])

    def miku(self, *args, **options):
        return self.run_tool("khione-vst-miku", *args, **{"INSTALLS": self.INSTALLS, **options})

    def installers(self):
        return [line.split(self.PACK + "/")[1] for line in self.logged("wine ") if self.PACK in line]

    def test_everything_from_the_zip_in_order_and_in_english(self):
        font = self.file(self.tmp / "fonts/noto/NotoSansCJK-Regular.ttc")
        out = self.miku(self.zip("43901_win.zip", *self.MEMBERS)).stdout
        crypton = self.CRYPTON.split("/")[1]
        self.assertEqual(self.installers(), [
            f"{crypton}/Mutant/en-US/MutantInstaller x64.msi", f"{crypton}/PiaproStudio/en-US/PiaproStudioInstaller x64.msi",
            "MIKU V4X Installer/setup.exe", "MIKU V4 English Installer/setup.exe"])
        self.assertIn(":: Miku is ready", out)
        self.assertEqual([line.split()[2] for line in self.logged("winetricks")], ["win11", "allfonts", "fontfix"])
        link = self.bottles / "vst-crypton/drive_c/windows/Fonts" / font.name
        self.assertEqual(link.readlink(), font)
        self.assertIn("vst-crypton\tPiapro Studio VSTi\tVST2", self.listed())
        self.assertEqual(list((self.home / ".cache/khione").iterdir()), [], "what was unpacked is still there")

    def test_a_second_run_installs_nothing_again(self):
        pack = self.zip("miku.zip", *self.MEMBERS)
        self.miku(pack)
        self.log.write_text("")
        out = self.miku(pack).stdout
        self.assertIn(":: Miku is ready", out)
        self.assertNotIn("Unpacking", out)
        self.assertEqual(self.logged("wine ") + self.logged("winetricks"), [])

    def test_a_part_that_didnt_install_is_named(self):
        done = self.miku(self.zip("miku.zip", *self.MEMBERS), ok=False, INSTALLS=self.INSTALLS.split("\nMIKU V4X")[0])
        self.assertIn("not installed: Miku V4X (Japanese voices), Miku V4 English.", done.stderr)
        self.assertIn("vst-crypton\tPiapro Studio VSTi\tVST2", self.listed())

    def test_the_wrong_file_is_refused_before_anything_starts(self):
        for wrong in (self.zip("other.zip", "Setup.exe"), self.downloads, self.file(self.downloads / "a.txt")):
            self.miku(wrong, ok=False)
        self.assertEqual(list(self.bottles.iterdir()), [])


class WithFLStudio(Bottles):
    FOLDER = "Program Files/Image-Line/FL Studio 2026"
    INSTALLS = f"flstudio_win64.exe|{FOLDER}/FL64.exe\nflstudio stays-open.exe|{FOLDER}/FL64.exe"

    def setUp(self):
        super().setUp()
        self.fl = self.home / ".local/share/khione/fl-studio"
        self.menu = self.home / ".local/share/applications/khione-fl-studio.desktop"
        self.program(self.bin / "wine", WINE)
        self.program(self.bin / "wineserver", '#!/bin/bash\necho "wineserver $*" >>"$LOG"\n')
        self.program(self.bin / "wineboot", '#!/bin/bash\n[[ -z "${NO_WINE:-}" ]] || exit 1\n'
                     'echo "wineboot $WINEPREFIX $WINEDLLOVERRIDES" >>"$LOG"\nmkdir -p "$WINEPREFIX/drive_c/windows/Fonts"\n')
        self.program(self.bin / "fc-match", '#!/bin/bash\nprintf %s "$FONTS/$3"\n')
        self.env["FONTS"] = str(self.tmp / "fonts")
        for font in ("Arial", "Arial:bold", "Verdana", "Noto Sans CJK JP"):
            self.file(self.tmp / "fonts" / font, font.encode())
        # 7-Zip shows what a program says about itself. These installers are only that text.
        real = shutil.which("7z") or "false"
        self.program(self.bin / "7z", f'#!/bin/bash\n[[ "$1" == l && "$3" == *.exe ]] && exec cat "$3"\nexec {real} "$@"\n')

    def installer(self, name="flstudio_win64.exe", version="26.2.3.0", product="FL Studio"):
        about = f"FileVersion: 1\nProductVersion: {version}\nProductVersion: 7\nCompanyName: Image-Line\nProductName: {product}\n"
        return self.file(self.downloads / name, about.encode())

    def studio(self, *args, **options):
        return self.run_tool("khione-fl-studio", *args, **{"INSTALLS": self.INSTALLS, **options})


class FLStudio(WithFLStudio):
    def test_it_installs_and_opens(self):
        setup = self.installer()
        out = self.studio(setup, "/S").stdout
        self.assertEqual(self.logged("wine "), ["wine fl-studio regedit /S -", f"wine fl-studio {setup} /S"])
        self.assertIn(":: Waiting for the installer flstudio_win64.exe.", out)
        self.assertTrue(out.splitlines()[-1].startswith(":: FL Studio is ready. "))
        self.log.write_text("")
        self.studio()
        self.assertEqual(self.logged("wine "), [f"wine fl-studio {self.fl}/drive_c/{self.FOLDER}/FL64.exe"])

    def test_it_never_touches_the_plugins_wine_or_bottles(self):
        self.studio(self.installer())
        self.assertEqual(self.logged("flatpak") + self.logged("yabridgectl"), [])
        self.assertEqual(list(self.bottles.iterdir()), [])
        self.assertEqual(self.logged("wineboot"), [f"wineboot {self.fl} winemenubuilder.exe=d"])

    def test_the_menu_gets_an_entry_that_works(self):
        self.studio(self.installer(), INSTALLS=f"{self.INSTALLS}\nflstudio_win64.exe|{self.FOLDER}/Data/System/icon.ico")
        entry = dict(line.split("=", 1) for line in self.menu.read_text().splitlines()[1:])
        self.assertEqual((entry["Name"], entry["Exec"]), ("FL Studio", "/usr/local/bin/khione-fl-studio %u"))
        self.assertEqual(Path(entry["Icon"]).name, "fl-studio.ico", "an icon theme can have another one of that name")
        self.assertTrue(Path(entry["Icon"]).is_file())
        if shutil.which("update-desktop-database"):
            self.assertIn("x-scheme-handler/flstudio=khione-fl-studio.desktop;", self.menu.with_name("mimeinfo.cache").read_text())
        self.studio("flstudio://unlock?x=1")
        self.assertTrue(self.logged("wine ")[-1].endswith("/FL64.exe flstudio://unlock?x=1"))

    def test_what_its_first_start_needs_is_there_before_the_installer(self):
        done = self.studio(self.installer(version="27.0.1.0"), INSTALLS="", ok=False)  # it was closed halfway
        self.assertIn("wasn't installed", done.stderr)
        fonts = self.fl / "drive_c/windows/Fonts"
        self.assertEqual({f.name: f.read_text() for f in fonts.iterdir()}, {
            "arial.ttf": "Arial", "arialbd.ttf": "Arial:bold", "verdana.ttf": "Verdana", "msgothic.ttc": "Noto Sans CJK JP"})
        settings = (self.fl / "user.reg").read_text()
        self.assertTrue(settings.startswith("Windows Registry Editor Version 5.00\n\n"))
        self.assertIn('[HKEY_CURRENT_USER\\Software\\Wine\\AppDefaults\\msedgewebview2.exe]\n"Version"="win8"\n', settings)
        for port in ("PipeWire-System", "PipeWire-RT-Event"):
            self.assertIn(f'[HKEY_CURRENT_USER\\Software\\Image-Line\\FL Studio 27\\Devices\\MIDI input\\{port} - input]\n'
                          '"Enabled"="0"\n"ConnectionCounter"="1"\n"IDString"="-"\n"Port"="-1"\n"ScriptFolder"=""\n"Type"="0"\n', settings)
        self.assertFalse(self.menu.exists())
        self.assertIn("isn't installed yet", self.studio(ok=False).stderr)

    def test_a_newer_one_takes_over(self):
        self.studio(self.installer())
        newer = self.FOLDER.replace("2026", "2027")
        self.studio(self.installer(version="27.0.0.0"), INSTALLS=f"flstudio_win64.exe|{newer}/FL64.exe")
        self.log.write_text("")
        self.studio()
        self.assertIn(newer, self.logged("wine ")[0])
        self.assertEqual((self.fl / "winetricks.log").read_text(), "dxvk\n", "it was fetched twice")

    def test_no_internet_for_dxvk_doesnt_stop_it(self):
        self.program(self.bin / "winetricks", "#!/bin/bash\nexit 1\n")
        done = self.studio(self.installer())
        self.assertIn("WARNING: DXVK couldn't be downloaded", done.stderr)
        self.assertTrue(self.menu.exists())

    def test_a_wine_that_doesnt_start_is_said(self):
        self.assertIn("Wine couldn't start", self.studio(self.installer(), ok=False, NO_WINE="1").stderr)
        self.assertEqual(self.logged("wine "), [])

    def test_the_wrong_file_is_refused_before_anything_starts(self):
        for wrong in (self.installer("synth.exe", product="Some Synth"), self.installer("mobile.exe", product="FL Studio Mobile"),
                      self.file(self.downloads / "odd.exe", b"ProductName: FL Studio"), self.zip("flstudio.zip", "Setup.exe"), self.downloads,
                      self.downloads / "gone.exe"):
            self.assertIn("isn't FL Studio's installer", self.studio(wrong, ok=False).stderr, wrong)
        self.assertFalse(self.fl.exists())
        self.assertEqual(self.log.read_text(), "")

    def test_an_installer_that_leaves_something_open_can_be_skipped(self):
        with subprocess.Popen([str(AUDIO / "khione-fl-studio"), str(self.installer("flstudio stays-open.exe"))],
                              env={**self.env, "INSTALLS": self.INSTALLS}, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as tool:
            line = ""
            while not line.startswith(":: Waiting for "):
                line = tool.stdout.readline()
                self.assertTrue(line)
            time.sleep(0.3)
            tool.send_signal(signal.SIGUSR1)
            started = time.monotonic()
            self.assertEqual(tool.wait(timeout=15), 0)
            self.assertLess(time.monotonic() - started, 10)
        self.assertTrue(self.menu.exists())

    def test_plugins_are_added_to_it_and_not_to_bitwig(self):
        self.studio(self.installer())
        self.log.write_text("")
        setup = self.file(self.downloads / "Synth Setup.exe")
        out = self.vst("install", "FL Studio", setup, self.file(self.downloads / "a.dll"), self.zip("b.zip", "Win64/b.vst3")).stdout
        self.assertIn("press Find installed plugins", out.splitlines()[-1])
        common = self.fl / "drive_c/Program Files/Common Files"
        self.assertTrue((common / "VST2/a.dll").is_file(), "FL Studio doesn't look in the folder Bitwig's go to")
        self.assertTrue((common / "VST3/b.vst3").is_file())
        self.assertEqual(self.logged("wine "), [f"wine fl-studio {setup}"])
        self.assertEqual(self.logged("yabridgectl") + self.logged("flatpak"), [])
        self.assertEqual(self.listed(), ["fl-studio\t\t"])
        self.assertIn("listed in FL Studio itself", self.vst("list").stdout)

    def test_a_maker_of_that_name_is_a_bottle_until_its_installed(self):
        self.vst("install", "FL Studio", self.file(self.downloads / "a.clap"))
        self.assertEqual(self.listed(), ["vst-fl-studio\ta\tCLAP"])

    def test_removing_it_leaves_songs_and_other_plugins(self):
        self.bottle("vst-x", "VST2/a.dll")
        self.vst("sync")
        self.studio(self.installer())
        song = self.file(self.home / "Documents/Image-Line/FL Studio/Projects/song.flp")
        (self.fl / "drive_c/users/me").mkdir(parents=True)
        (self.fl / "drive_c/users/me/Documents").symlink_to(self.home / "Documents")
        self.vst("remove", "FL Studio", ok=False)  # nobody there to say yes
        self.assertTrue(self.fl.exists())
        self.assertIn("Your songs are still in Documents", self.vst("remove", "fl-studio", "--yes").stdout)
        self.assertEqual(self.logged("wineserver"), ["wineserver -k"])
        self.assertFalse(self.fl.exists() or self.menu.exists())
        self.assertTrue(song.exists())
        self.assertEqual(self.listed(), ["vst-x\ta\tVST2"])
        self.vst("remove", "fl-studio", "--yes", ok=False)


class InstalledWithKhione(unittest.TestCase):
    """The installer's part, with stand-ins for everything that changes the system."""
    PROGRAMS = {
        "sudo": '#!/bin/bash\n[[ "$1" == -u ]] && shift 2\nexec "$@"\n',
        # A build leaves a package behind, or fails.
        "makepkg": '#!/bin/bash\necho "makepkg $* in $(ls)" >>"$LOG"\n[[ -z "$BROKEN" ]] && touch yabridge-1-x86_64.pkg.tar.zst\n',
        "vercmp": '#!/bin/bash\n[[ "$1" == "$2" ]] && echo 0 && exit\n'
                  '[[ "$(printf "%s\\n" "$1" "$2" | sort -V | tail -n 1)" == "$1" ]] && echo 1 || echo -1\n',
        "pacman": '#!/bin/bash\n[[ "$1" == -Si ]] && { echo "Version         : $OFFICIAL"; exit; }\n'
                  '[[ "$1" == -Qq ]] && { [[ " $INSTALLED " == *" $2 "* ]]; exit; }\n'
                  'echo "pacman ${*//\\/*\\//}" >>"$LOG"\n',
        "env": '#!/bin/bash\nwhile [[ "$1" == *=* ]]; do shift; done\nexec "$@"\n',
    }

    def install(self, call, **env):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in self.PROGRAMS.items():
                Bottles.program(Path(tmp) / "bin" / name, text)
            log = Path(tmp) / "log"
            log.touch()
            done = subprocess.run(
                ["/bin/bash", "-c", f'set -euo pipefail; source "{REPO}/payload/common/lib/common.sh"; {call}'],
                env={"PATH": f"{tmp}/bin:/usr/bin:/bin", "LOG": str(log), "TMPDIR": tmp, "BROKEN": "", "INSTALLED": "",
                     "OFFICIAL": "5.1.1-10", **env}, capture_output=True, text=True, check=False)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["bin", "log"], "the build folder is still there")
            return log.read_text().splitlines()

    def yabridge(self, **env):
        return self.install(f'install_yabridge "$(id -un)" "{AUDIO}/yabridge"', **env)

    def test_yabridge_is_built_and_installed(self):
        self.assertEqual(self.yabridge(), ["makepkg -sr --noconfirm in PKGBUILD",
                                           "pacman -U --noconfirm yabridge-1-x86_64.pkg.tar.zst"])

    def test_the_last_release_is_installed_when_the_build_fails(self):
        self.assertEqual(self.yabridge(BROKEN="yes")[1:], ["pacman -S --needed --noconfirm yabridge"])

    def test_a_newer_release_is_installed_instead_of_building(self):
        self.assertEqual(self.yabridge(OFFICIAL="5.2.0-1"), ["pacman -S --needed --noconfirm yabridge"])

    def test_pipewires_jack_replaces_the_other_one(self):
        call = "PKGS=(kitty pipewire-jack); install_official_packages PKGS"
        install = "pacman -S --needed --noconfirm kitty pipewire-jack"
        self.assertEqual(self.install(call, INSTALLED="jack2"), ["pacman -Rdd --noconfirm jack2", install])
        self.assertEqual(self.install(call), [install])

    def test_every_file_the_installer_copies_is_there(self):
        common = (REPO / "payload/common/lib/common.sh").read_text()
        body = common.split("install_audio_base() {")[1].split("\n}\n")[0]
        names = set(re.findall(r'\$audio_dir/([\w./-]+)', body)) | set(
            re.search(r"for f in ([\w -]*khione-vst[\w -]*);", body)[1].split())
        self.assertGreater(len(names), 9)
        for name in names:
            self.assertTrue((AUDIO / name).exists(), name)
            if "." not in name and name != "yabridge":
                self.assertTrue(os.access(AUDIO / name, os.X_OK), name)


try:
    import PySide6  # noqa: F401
except ImportError:
    PySide6 = None


@unittest.skipUnless(PySide6, "PySide6 isn't installed")
class TheWindow(WithFLStudio):
    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        with mock.patch.object(sys, "path", [str(AUDIO.parents[2] / "common/ui"), *sys.path]):
            importlib.import_module("khione_ui")  # this one, and not the one that may be installed here
        loader = importlib.machinery.SourceFileLoader("khione_plugins", str(AUDIO / "khione-plugins"))
        loader.set_data = lambda *_a, **_k: None  # leave no .pyc next to the script
        cls.plugins = importlib.util.module_from_spec(importlib.util.spec_from_loader("khione_plugins", loader))
        loader.exec_module(cls.plugins)
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.plugins.ENGINE, self.plugins.MIKU = str(AUDIO / "khione-vst"), str(AUDIO / "khione-vst-miku")
        self.plugins.FL_STUDIO = str(AUDIO / "khione-fl-studio")
        self.old_env = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self.old_env)))
        os.environ.update(self.env)

    def wait(self, until, seconds=20):
        end = time.monotonic() + seconds
        while not until() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(until())

    def test_makers_are_suggested_from_the_file_name(self):
        for name, maker in {
            "surge-xt-win64-1.3.4-setup.exe": "surge xt", "SpitfireAudio-Win-3.4.9.exe": "Spitfire Audio",
            "Vital Setup x64.msi": "Vital", "Install OB-Xd VST3 v2.10.zip": "OB Xd", "setup.exe": "",
        }.items():
            self.assertEqual(self.plugins.suggest_maker(name), maker, name)
        self.assertEqual(self.plugins.suggest_maker("SurgeXT-2.exe", ["Crypton", "Surge"]), "Surge")

    def test_adding_a_plugin(self):
        os.environ["INSTALLS"] = f"Setup.exe|{VST3}/Synth.vst3"
        window = self.plugins.Window()
        self.assertFalse(window.empty.isHidden())
        window.run([self.plugins.ENGINE, "install", "Maker", str(self.file(self.downloads / "Setup.exe"))])
        self.wait(lambda: window.process is None)
        self.assertEqual(window.step.text(), "Added: Synth")
        self.assertIn("Bitwig finds it by itself", window.hint.text())
        window.show_plugins()
        self.assertEqual(window.makers, {"vst-maker": {"Synth": ["VST3"]}})
        self.assertEqual(window.tree.topLevelItem(0).text(0), "Maker")

    def test_the_finished_button_shows_while_an_installer_is_open(self):
        self.bottle("vst-x")
        window = self.plugins.Window()
        window.run([self.plugins.ENGINE, "install", "x", str(self.file(self.downloads / "stays-open.exe"))])
        self.assertTrue(window.finished_button.isHidden())
        self.wait(lambda: not window.finished_button.isHidden())
        time.sleep(0.3)
        window.finished_button.click()
        self.wait(lambda: window.process is None, 10)
        self.assertTrue(window.step.text().startswith("Finished, with no new plugins"))

    def test_a_failure_shows_why(self):
        self.bottle("vst-x")
        window = self.plugins.Window()
        window.run([self.plugins.ENGINE, "install", "x", str(self.zip("Presets.zip", "a.fxp"))])
        self.wait(lambda: window.process is None)
        self.assertEqual(window.step.text(), "That didn't work")
        self.assertEqual(window.hint.text(), "There's no Windows installer or plugin in Presets.zip.")
        self.assertTrue(window.details.isChecked())

    def choosing(self, *files, maker=("Maker", True)):
        """Stands in for the person at the file window and the question who makes it."""
        from PySide6.QtWidgets import QFileDialog, QInputDialog
        files = [str(file) for file in files]
        for where, name, answer in ((QFileDialog, "getOpenFileNames", (files, "")), (QFileDialog, "getOpenFileName", (files[0] if files else "", "")),
                                    (QInputDialog, "getItem", maker)):
            patch = mock.patch.object(where, name, return_value=answer)
            self.asked = patch.start()  # the last one: who makes it
            self.addCleanup(patch.stop)

    def test_adding_one_with_the_button(self):
        os.environ["INSTALLS"] = f"Setup.exe|{VST3}/Synth.vst3"
        self.bottle("vst-surge")
        window = self.plugins.Window()
        self.choosing()
        window.choose_files()  # closed without choosing
        self.assertIsNone(window.process)
        self.choosing(self.file(self.downloads / "Setup.exe"), maker=("Maker", False))
        window.choose_files()  # changed their mind at the question
        self.assertIsNone(window.process)
        self.choosing(self.downloads / "Setup.exe")
        window.choose_files()
        self.assertEqual(self.asked.call_args[0][3], ["", "Surge"])
        self.wait(lambda: window.process is None)
        self.assertEqual(window.step.text(), "Added: Synth")

    def test_dropping_files_on_the_window(self):
        from PySide6.QtCore import QMimeData, QUrl
        os.environ["INSTALLS"] = f"Setup.exe|{VST3}/Synth.vst3"
        window = self.plugins.Window()
        self.choosing()

        def dropped(*urls):
            data = QMimeData()
            data.setUrls([QUrl(url) for url in urls])
            event = mock.Mock(mimeData=lambda: data)
            window.dragEnterEvent(event)
            if event.acceptProposedAction.called:
                window.dropEvent(event)
            return event.acceptProposedAction.called

        self.assertFalse(dropped("https://example.org/Setup.exe"))
        file = self.file(self.downloads / "Setup.exe")
        self.assertTrue(dropped(file.as_uri()))
        self.assertFalse(dropped(file.as_uri()), "it's busy with the first one")
        self.wait(lambda: window.process is None)
        self.assertEqual(window.step.text(), "Added: Synth")

    def test_removing_a_maker_asks_first(self):
        from PySide6.QtWidgets import QMessageBox
        self.bottle("vst-maker", f"{VST3}/Synth.vst3")
        self.vst("sync")
        window = self.plugins.Window()
        self.assertFalse(window.remove_button.isEnabled())
        window.tree.topLevelItem(0).child(0).setSelected(True)  # its plugin will do, too
        self.assertTrue(window.remove_button.isEnabled())
        with mock.patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Cancel) as asked:
            window.remove_button.click()
        self.assertIn("Synth", asked.call_args[0][2])
        self.assertIsNone(window.process)
        with mock.patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Yes):
            window.remove_button.click()
        self.wait(lambda: window.process is None)
        window.show_plugins()
        self.assertEqual(window.makers, {})

    def press(self, launcher, file, use=None):
        """What a button in Khione Hub starts, all of it. Returns the windows that were in sight when it asked for the file."""
        from PySide6.QtWidgets import QFileDialog
        entry = dict(line.split("=", 1) for line in (AUDIO / f"{launcher}.desktop").read_text().splitlines()[1:])
        sights = []

        def ask(*_):
            sights.extend(self.in_sight())
            return str(file or ""), ""

        app = mock.Mock(exec=lambda: use(entry["Name"]))
        with mock.patch.object(self.plugins, "QApplication", return_value=app), \
                mock.patch.object(sys, "argv", shlex.split(entry["Exec"])), \
                mock.patch.object(QFileDialog, "getOpenFileName", side_effect=ask) as asked:
            self.plugins.main()
        asked.assert_called_once()
        app.setDesktopFileName.assert_called_once_with(launcher)
        return sights

    def in_sight(self):
        return [window for window in self.app.topLevelWidgets() if window.isVisible()]

    def test_the_buttons_for_miku_and_fl_studio_open_only_their_own_window(self):
        for launcher, program in ("khione-plugins-miku", self.plugins.MIKU), ("khione-plugins-fl-studio", self.plugins.FL_STUDIO):
            def use(name, program=program):
                window, = self.in_sight()
                self.assertEqual(window.windowTitle(), name)
                self.assertEqual(window.process.program(), program)
                self.assertFalse(window.acceptDrops())
                self.wait(lambda: window.process is None)
                self.assertFalse(window.tree.isVisible() or window.empty.isVisible())
                window.done_button.click()
                self.assertEqual(self.in_sight(), [], "Done went on to the list of plugins")
                used.append(name)

            used = []
            with self.subTest(launcher):
                self.assertEqual(self.press(launcher, None, use), [], "there was a window behind the question")
                self.assertEqual((self.in_sight(), used), ([], []), "it was closed without choosing a file")
                self.assertEqual(self.press(launcher, self.file(self.downloads / "wrong.exe"), use), [])
                self.assertEqual(len(used), 1)

    def test_miku_goes_to_her_own_program(self):
        window = self.plugins.Window()
        self.choosing()
        window.choose_miku()
        self.assertIsNone(window.process)
        self.choosing(self.zip("Wrong.zip", "a.txt"))
        window.choose_miku()
        self.assertEqual(window.process.program(), self.plugins.MIKU)
        self.wait(lambda: window.process is None)
        self.assertEqual(window.step.text(), "That didn't work")

    def test_fl_studio_from_choosing_the_file_to_removing_it(self):
        from PySide6.QtWidgets import QMessageBox
        os.environ["INSTALLS"] = self.INSTALLS
        window = self.plugins.Window()
        self.choosing()
        window.choose_fl_studio()  # closed without choosing
        self.assertIsNone(window.process)
        self.choosing(self.installer())
        window.choose_fl_studio()
        self.wait(lambda: window.process is None)
        self.assertEqual(window.step.text(), "FL Studio is ready")
        self.assertTrue(window.hint.text().endswith("sign in to Image-Line."))
        window.show_plugins()
        self.assertEqual([window.tree.topLevelItem(0).text(n) for n in (0, 1)],
                         ["FL Studio", "its plugins are listed in FL Studio itself"])
        self.choosing(self.file(self.downloads / "Setup.exe"), maker=("FL Studio", True))
        window.choose_files()
        self.assertIn("choose FL Studio", self.asked.call_args[0][2])
        self.assertIn("FL Studio", self.asked.call_args[0][3])
        self.wait(lambda: window.process is None)
        self.assertEqual(window.step.text(), "Added to FL Studio")
        self.assertIn("press Find installed plugins", window.hint.text())
        window.show_plugins()
        window.tree.topLevelItem(0).setSelected(True)
        with mock.patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Yes) as asked:
            window.remove_button.click()
        self.assertIn("Your songs, in Documents, stay", asked.call_args[0][2])
        self.wait(lambda: window.process is None)
        self.assertEqual(window.step.text(), "Removed FL Studio")
        window.show_plugins()
        self.assertEqual(window.makers, {})

    def test_its_installer_isnt_taken_for_a_plugin(self):
        window = self.plugins.Window()
        self.choosing(self.installer("FLStudio_win64_27.0.exe", product="Something Else"))
        window.choose_files()
        self.asked.assert_not_called()
        self.assertEqual(window.process.program(), self.plugins.FL_STUDIO)
        self.wait(lambda: window.process is None)
        self.assertTrue(window.hint.text().startswith("That isn't FL Studio's installer"))

    def test_closing_halfway_asks_and_stops_it(self):
        from PySide6.QtWidgets import QMessageBox
        self.bottle("vst-x")
        window = self.plugins.Window()
        window.show()
        window.run([self.plugins.ENGINE, "install", "x", str(self.file(self.downloads / "stays-open.exe"))])
        self.wait(lambda: not window.finished_button.isHidden())
        process = window.process
        for answer, open_after in ((QMessageBox.StandardButton.No, True), (QMessageBox.StandardButton.Yes, False)):
            with mock.patch.object(QMessageBox, "question", return_value=answer):
                window.close()
            self.assertEqual(window.isVisible(), open_after)
        self.assertEqual(process.state(), process.ProcessState.NotRunning)

    def test_a_missing_engine_shows_why(self):
        window = self.plugins.Window()
        window.run([str(self.tmp / "nothing-here")])
        self.wait(lambda: window.process is None)
        self.assertIn("couldn't be started", window.hint.text())


if __name__ == "__main__":
    unittest.main()
