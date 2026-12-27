"""The last commit as an update, the way it's released, for a test machine to get.

It's signed with a key made here, which only the test machines are told to trust.
"""
import contextlib
import fcntl
import functools
import http.server
import json
import shutil
import tempfile
import threading
from pathlib import Path
from typing import NamedTuple

from releasing import pack

from . import DATA
from .jobs import latest

FOLDER = DATA / "update"
PASSWORD = "only for the test lab"
FROM_INSIDE = "10.0.2.2"  # what a test machine calls this PC
LATER = "99.0.0"  # one that's never installed, to be told about


def packed(job):
    """The four files of a release, made once for each commit. "later" has the start of another one."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    commit = latest()
    ready = FOLDER / commit
    with open(FOLDER / "lock", "w") as lock:
        job.stage_is("Packing the update")
        fcntl.flock(lock, fcntl.LOCK_EX)
        if ready.exists():
            return ready
        for old in FOLDER.iterdir():
            if old.is_dir():
                shutil.rmtree(old)
        with tempfile.TemporaryDirectory(prefix="making-", dir=FOLDER) as making:
            staged, made, later = Path(making, "staged"), Path(making, "made"), Path(making, "made/later")
            staged.mkdir()
            later.mkdir(parents=True)
            secret, public = pack.new_key(PASSWORD)
            pack.stage(staged, commit)
            (staged / "payload/common/updates/keys/test-lab.pub").write_text(public)
            pack.make(staged, made, secret, PASSWORD)
            (made / "test-lab.pub").write_text(public)
            (staged / "payload/VERSION").write_text(f"{LATER}\n")
            (staged / f"payload/whats-new/{LATER}.md").write_text("- Only there to be told about.\n")
            info = later / pack.ku.INFO
            archive = next(made.glob("*.tar.xz"))
            info.write_text(json.dumps(pack.about(staged / "payload", archive) | {"file": pack.ku.ARCHIVE.format(LATER)}))
            pack.sign(info, secret, PASSWORD)
            made.rename(ready)
    return ready


class Page(http.server.SimpleHTTPRequestHandler):
    """/<any folders>/<file>, as GitHub has them in folders of its own. /later/... is the other release."""

    def translate_path(self, path):
        folders, _, name = path.partition("?")[0].rpartition("/")
        return str(Path(self.directory, "later" if folders.startswith("/later") else "", name))

    def log_message(self, *_):
        pass


class Site(NamedTuple):
    address: str
    key: str


@contextlib.contextmanager
def site(job):
    """Hands them out to the test machines while the tests run."""
    files = packed(job)
    page = functools.partial(Page, directory=str(files))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), page) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield Site(f"http://{FROM_INSIDE}:{server.server_port}", (files / "test-lab.pub").read_text())
        finally:
            server.shutdown()
