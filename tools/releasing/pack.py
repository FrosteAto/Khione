"""Puts an update together and signs it. See ../release.py.

An update is four files, which go with the release on GitHub:

    khione-update.json              what's new, and the checksum of the next one
    khione-update.json.sig          its signature
    khione-update-<version>.tar.xz  all of the installer, with the lists of what each version installs
    get-khione-updates.sh           for a Khione from before 4.0, which doesn't look for updates
"""
import json
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from . import lists

REPO = lists.REPO
ku = lists.ku
KEYS = REPO / "payload/common/updates/keys"
SCRIPT = Path(__file__).with_name("get-khione-updates.sh")


class Wrong(Exception):
    """What has to be put right before this can go on."""


def version():
    return (REPO / "payload/VERSION").read_text().strip()


def stage(folder, commit=None):
    """A copy with only what git knows about, or as it was in a commit, and with its version in its lists."""
    folder = Path(folder)
    if commit:
        archive = subprocess.run(["git", "-C", REPO, "archive", commit, "install.sh", "payload"], capture_output=True, check=True)
        subprocess.run(["tar", "-x", "-C", folder], input=archive.stdout, check=True)
    names = "" if commit else subprocess.run(["git", "-C", REPO, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
                            "install.sh", "payload"], capture_output=True, text=True, check=True).stdout
    for name in names.split("\0"):
        source = REPO / name
        if name and (source.exists() or source.is_symlink()):
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=False)
    with tempfile.TemporaryDirectory(prefix="khione-lists-") as made:
        for edition in ku.EDITIONS:
            shutil.copy(folder / f"payload/versions/{edition}.json", made)
        lists.add((folder / "payload/VERSION").read_text().strip(), folder, Path(made))
        for edition in ku.EDITIONS:
            shutil.copy(Path(made, f"{edition}.json"), folder / "payload/versions")
    lists.pretend.forget(folder)  # it has the lists from before
    return folder


def changes(payload):
    """What's new in each version, in words for whoever gets it."""
    return {file.stem: file.read_text().strip() for file in sorted((payload / "whats-new").glob("*.md"))}


def about(payload, archive):
    """khione-update.json."""
    info = json.loads((payload / "versions/node.json").read_text())
    return {"what": "khione-update", "version": (payload / "VERSION").read_text().strip(), "file": archive.name,
            "sha256": ku.checksum(archive), "size": archive.stat().st_size, "oldest": min(info["versions"], key=ku.number),
            "changes": changes(payload)}


def pack(staged, target):
    """One file of a staged copy. The same copy always gives the same file."""
    def plain(entry):
        entry.uid = entry.gid = entry.mtime = 0
        entry.uname = entry.gname = "root"
        entry.mode = 0o755 if entry.isdir() or entry.mode & 0o100 else 0o644
        return entry

    with open(target, "wb") as f:
        with subprocess.Popen(["xz", "-T0", "-6", "-c"], stdin=subprocess.PIPE, stdout=f) as squeezing:
            with tarfile.open(fileobj=squeezing.stdin, mode="w|", format=tarfile.PAX_FORMAT) as archive:
                for name in ("install.sh", "payload"):
                    archive.add(staged / name, name, filter=plain)  # in order of name
            squeezing.stdin.close()
    if squeezing.returncode:
        raise Wrong("xz couldn't pack the update.")
    return target


# ---- keys ----

def openssl(*command, password=None, given=None):
    """password goes through stdin, which nothing else can read, so given can't be used with it."""
    said = password.encode() + b"\n" if password is not None else given
    return subprocess.run(["openssl", *map(str, command)], input=said, capture_output=True)


def new_key(password):
    """(the private half, locked with the password; the public half)"""
    plain = openssl("genpkey", "-algorithm", "ed25519")
    public = openssl("pkey", "-pubout", given=plain.stdout)
    with tempfile.NamedTemporaryFile(dir=safe_folder()) as secret:
        secret.write(plain.stdout)
        secret.flush()
        locked = openssl("pkcs8", "-topk8", "-scrypt", "-scrypt_p", "16", "-in", secret.name, "-passout", "stdin", password=password)
    for done in (plain, public, locked):
        if done.returncode:
            raise Wrong(f"openssl couldn't make a key: {done.stderr.decode()}")
    return locked.stdout.decode(), public.stdout.decode()


def safe_folder():
    """In memory, so that a key which isn't locked yet never gets onto a disk."""
    return "/dev/shm" if Path("/dev/shm").is_dir() else None


def public_half(key, password):
    with tempfile.NamedTemporaryFile("w", dir=safe_folder()) as secret:
        secret.write(key)
        secret.flush()
        return openssl("pkey", "-in", secret.name, "-passin", "stdin", "-pubout", password=password).stdout.decode()


def sign(file, key, password):
    """Writes <file>.sig. key is a locked private half, as text."""
    with tempfile.NamedTemporaryFile("w", dir=safe_folder()) as secret:
        secret.write(key)
        secret.flush()
        signature = Path(f"{file}.sig")
        done = openssl("pkeyutl", "-sign", "-rawin", "-inkey", secret.name, "-passin", "stdin", "-in", file, "-out", signature,
                       password=password)
    if done.returncode:
        signature.unlink(missing_ok=True)
        raise Wrong("That isn't the key's password." if b"decrypt" in done.stderr or b"password" in done.stderr
                    else f"openssl couldn't sign it: {done.stderr.decode()}")
    return signature


# ---- the four files ----

def script(public):
    """get-khione-updates.sh, with the key it trusts in it."""
    text = SCRIPT.read_text()
    if text.count("@KEY@") != 1:
        raise Wrong(f"{SCRIPT} has no place for the key.")
    return text.replace("@KEY@", public.strip())


def assemble(staged, folder, key, password):
    """All that goes with the release."""
    payload, folder = Path(staged) / "payload", Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    archive = pack(Path(staged), folder / ku.ARCHIVE.format((payload / "VERSION").read_text().strip()))
    info = folder / ku.INFO
    info.write_text(json.dumps(about(payload, archive), indent=1, ensure_ascii=False) + "\n")
    signature = sign(info, key, password)
    get = folder / SCRIPT.name
    get.write_text(script(public_half(key, password)))
    return [info, signature, archive, get]


def make(staged, folder, key, password, out=None):
    """The same, checked the way a computer that gets it does: before it has it, with the keys of the
    version that's out now (in the folder out), and once it does. So the key that a version is signed
    with can't be one that it drops."""
    made = assemble(staged, folder, key, password)
    for keys in (out, Path(staged) / "payload/common/updates/keys"):
        if keys:
            try:
                ku.trusted(made[0].read_bytes(), made[1].read_bytes(), keys)
            except ku.Refused as why:
                raise Wrong(f"A Khione with the keys in {keys} wouldn't accept this: {why}") from why
    return made
