#!/usr/bin/env python3
"""Makes the files that bring a new version of Khione to everyone who has it.

    python3 tools/release.py keys           once: the key that updates are signed with, and a spare
    python3 tools/release.py next 4.0.1     start on a version, after the one before is out
    python3 tools/release.py make           test the update to the version in payload/VERSION, pack it
                                            and sign it, into out/release-<version>

To see it work on real installs first, in virtual machines:

    python3 tools/test-lab.py build node 4.0.0    the version that's out, with any edition
    python3 tools/test-lab.py update node         bring it up to the last commit, and test everything

Nobody gets anything from a push. They do once a release on GitHub has these files, and its tag is
v<version>. With "pre-release" ticked only computers with channel=early in /etc/khione/updates.conf
see it, so an update can be tried before everybody has it: untick it and it's out.

The key is in ~/.local/share/khione/release, locked with a password, and never goes to GitHub. The
spare is only in a password manager. Khione trusts both, so if one is lost or stolen, the next
update can be signed with the other and bring new ones.
"""
import argparse
import getpass
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from releasing import lists, pack

REPO = pack.REPO
ku = pack.ku
SECRET = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share", "khione/release/signing.key")
LINE = "─" * 72


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["keys", "next", "make"])
    parser.add_argument("version", nargs="?")
    parser.add_argument("--tested", action="store_true", help="make: leave out the tests, as they've just been run")
    parser.add_argument("--spare", action="store_true", help="make: sign with the spare key, pasted from the password manager")
    asked = parser.parse_args()
    try:
        {"keys": keys, "next": start_next, "make": make}[asked.what](asked)
    except (pack.Wrong, ku.Refused, AssertionError) as why:
        sys.exit(str(why))
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped.")


# ---- keys ----

def keys(_asked):
    if SECRET.exists() or list(pack.KEYS.glob("*.pub")):
        raise pack.Wrong(f"There are keys already: {SECRET} and {pack.KEYS}/*.pub. New ones would leave everybody who has "
                         "Khione without updates, unless an update signed with an old one brings them first.")
    print("Two keys, each with a password of its own.\n\n1. The one releases are signed with. It stays on this computer.")
    first = new_password("   A password for it: ")
    secret, public = pack.new_key(first)
    print("\n2. The spare, for if that one is ever lost or stolen. It goes in your password manager, and nowhere else.\n"
          "   Its password shouldn't be in there with it: pick one you'll know, or write it down on paper.")
    second = new_password("   A password for it: ", first)
    spare, spare_public = pack.new_key(second)
    print(f"\nMake a secure note called “Khione's spare signing key” in your password manager, with this in it:\n\n{LINE}\n"
          f"{spare}{LINE}\n\nSave it. Then copy it from there and paste it here, to be sure it's all in it.")
    while True:
        back = pasted()
        if back.split() == spare.split():
            break
        print("That isn't the same. Copy all of it, from the first line of dashes to the last, and paste it again.")
    SECRET.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    ku.write(SECRET, secret, 0o600)
    (pack.KEYS / "release.pub").write_text(public)
    (pack.KEYS / "spare.pub").write_text(spare_public)
    print(f"\nDone. The first key is {SECRET}.\nThe public halves are in {pack.KEYS.relative_to(REPO)}: they belong in git, "
          "and every Khione gets them.\nYou can clear this window now: the spare is still on it.")


def new_password(question, other=None):
    while True:
        password = getpass.getpass(question)
        if len(password) < 10:
            print("   At least 10 characters, please.")
        elif password == other:
            print("   Not the same as the first one's, or losing one means losing both.")
        elif getpass.getpass("   And again: ") != password:
            print("   Those two weren't the same.")
        else:
            return password


def pasted():
    """A key from the terminal."""
    lines = []
    while not lines or "END ENCRYPTED PRIVATE KEY" not in lines[-1]:
        lines.append(input())
    return "\n".join(line.strip() for line in lines if line.strip()) + "\n"


# ---- versions ----

def git(*command):
    return subprocess.run(["git", "-C", REPO, *command], capture_output=True, text=True, check=True).stdout


def out():
    """The released versions that can be updated."""
    found = [tag[1:] for tag in git("tag", "--list", "v*").split() if re.fullmatch(r"v\d+\.\d+\.\d+", tag)]
    return sorted((each for each in found if not ku.newer("3.4.0", each)), key=ku.number)


def missing():
    """The released ones that the lists don't have yet."""
    return [each for each in out() if each not in lists.read("node")["versions"]]


def start_next(asked):
    version = asked.version or ""
    ku.number(version)
    if not ku.newer(version, pack.version()):
        raise pack.Wrong(f"{version} isn't newer than {pack.version()}.")
    if pack.version() not in out():
        raise pack.Wrong(f"There's no tag v{pack.version()} here, so that one isn't out yet. After a release: git fetch --tags")
    for each in missing():
        print(f"Adding what Khione {each} installs to payload/versions...")
        lists.add(each, lists.pretend.release(each))
    (REPO / "payload/VERSION").write_text(f"{version}\n")
    notes = REPO / f"payload/whats-new/{version}.md"
    if not notes.exists():
        notes.write_text("")
    print(f"This is Khione {version} now. Before it goes out, say what's new in {notes.relative_to(REPO)}: everybody gets to see that.")


def make(asked):
    version = pack.version()
    folder = REPO / f"out/release-{version}"
    ready(version, folder)
    if asked.spare:
        print("Paste the spare key from your password manager:")
        secret = pasted()
    elif SECRET.exists():
        secret = SECRET.read_text()
    else:
        raise pack.Wrong(f"The key isn't on this computer: {SECRET}. With the spare: python3 tools/release.py make --spare")
    while not pack.public_half(secret, password := getpass.getpass("The key's password: ")):
        print("That isn't its password.")
    if not asked.tested:
        print("Testing the update from every version that can be, on every edition. This takes some minutes...", flush=True)
        for test in ("test_khione_update*.py", "test_whole_update.py"):
            if subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", REPO / "tools/tests", "-p", test], cwd=REPO,
                              env=os.environ | {"KHIONE_TESTS": "all", "TMPDIR": os.environ.get("TMPDIR", "/var/tmp")}).returncode:
                raise pack.Wrong("Something doesn't work, so nothing was made. What it is, is above.")
    with tempfile.TemporaryDirectory(prefix="khione-release-", dir="/var/tmp") as staged:
        print("Packing...", flush=True)
        made = pack.make(pack.stage(staged), folder, secret, password, keys_out(Path(staged)))
    print(f"\nThese go with the release v{version} on GitHub:")
    for file in made:
        print(f"  {file.relative_to(REPO)}  ({file.stat().st_size / 1e6:.1f} MB)" if file.stat().st_size > 1e5 else f"  {file.relative_to(REPO)}")


def keys_out(folder):
    """The keys that computers have now, from the newest release. None: they come with this one."""
    if out():
        names = git("ls-tree", "--name-only", f"v{out()[-1]}", f"{pack.KEYS.relative_to(REPO)}/").split()
        trusted = folder / "trusted"
        for name in names:
            if name.endswith(".pub"):
                trusted.mkdir(exist_ok=True)
                (trusted / Path(name).name).write_text(git("show", f"v{out()[-1]}:{name}"))
        return trusted if trusted.exists() else None
    return None


def ready(version, folder):
    """Everything that would make for a bad release, before the minutes of tests."""
    wrong = []
    if git("status", "--porcelain"):
        wrong.append("There are changes that aren't in a commit yet.")
    if version in out():
        wrong.append(f"Khione {version} is out already. For a new one: python3 tools/release.py next <version>")
    if left := missing():
        wrong.append(f"payload/versions doesn't have {', '.join(left)}, so nobody could update from there. See: tools/release.py next")
    notes = REPO / f"payload/whats-new/{version}.md"
    if not notes.exists() or not notes.read_text().strip():
        wrong.append(f"{notes.relative_to(REPO)} doesn't say what's new.")
    if len(list(pack.KEYS.glob("*.pub"))) < 2:
        wrong.append("There are no keys yet: python3 tools/release.py keys")
    if folder.exists() and any(folder.iterdir()):
        wrong.append(f"{folder.relative_to(REPO)} has files in it already. Move them away first.")
    if wrong:
        raise pack.Wrong("\n".join(wrong))


if __name__ == "__main__":
    main()
