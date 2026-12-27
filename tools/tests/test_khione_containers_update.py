"""Tests for payload/editions/server/ha-dashboard/collectors/khione-containers-update.

    python3 -I tools/tests/test_khione_containers_update.py -v

docker and systemctl are stubs that act on a JSON state file: which containers run which
image, what a pull changes, which pulls fail, which services are enabled.
"""
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "payload/editions/server/ha-dashboard/collectors/khione-containers-update"
sys.dont_write_bytecode = True


def load_script():
    loader = importlib.machinery.SourceFileLoader("khione_containers_update", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


cu = load_script()

DOCKER = r'''#!/usr/bin/python3 -I
import json, os, sys
args = sys.argv[1:]
path = os.environ["STATE"]
state = json.load(open(path))
with open(os.environ["LOG"], "a") as log:
    log.write("docker " + " ".join(args) + "\n")
def stack():
    return os.path.basename(os.path.dirname(args[args.index("-f") + 1]))
if args[0] == "compose" and "ps" in args:
    print("\n".join(c["id"] for c in state["containers"].get(stack(), [])))
elif args[0] == "compose" and "pull" in args:
    if stack() in state["pull_fails"] or stack() in state["flaky"]:
        if stack() in state["flaky"]:
            state["flaky"].remove(stack())
            json.dump(state, open(path, "w"))
        print("Error response from daemon: toomanyrequests: rate limit", file=sys.stderr)
        sys.exit(1)
    state["images"].update(state["after_pull"].get(stack(), {}))
    json.dump(state, open(path, "w"))
elif args[0] == "inspect":
    c = next(c for s in state["containers"].values() for c in s if c["id"] == args[-1])
    print(c["ref"], c["image"])
elif args[:2] == ["image", "inspect"]:
    print(state["images"][args[-1]])
elif args[:2] == ["image", "prune"]:
    pass
else:
    sys.exit(f"unexpected docker {args}")
'''

SYSTEMCTL = r'''#!/bin/sh
echo "systemctl $*" >> "$LOG"
case "$1" in
  is-enabled) case " $ENABLED " in *" $3 "*) exit 0;; *) exit 1;; esac ;;
  restart) [ "$2" = "$RESTART_FAILS" ] && { echo "Job for $2 failed." >&2; exit 1; }; exit 0 ;;
esac
'''


def state(after_pull=None, pull_fails=(), flaky=()):
    return {
        "containers": {
            "arr": [{"id": "c1", "ref": "lscr.io/linuxserver/sonarr:latest", "image": "sha256:s1"},
                    {"id": "c2", "ref": "qmcgaw/gluetun:latest", "image": "sha256:g1"}],
            "immich": [{"id": "c3", "ref": "ghcr.io/immich-app/immich-server:release", "image": "sha256:i1"}],
        },
        "images": {"lscr.io/linuxserver/sonarr:latest": "sha256:s1", "qmcgaw/gluetun:latest": "sha256:g1",
                   "ghcr.io/immich-app/immich-server:release": "sha256:i1"},
        "after_pull": after_pull or {},
        "pull_fails": list(pull_fails),  # every pull of these stacks fails
        "flaky": list(flaky),  # the first pull of these fails
    }


class Update(unittest.TestCase):
    def run_update(self, st, enabled=("arr.service", "immich.service"), installed=("arr", "immich"), restart_fails=""):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tmp / "bin").mkdir()
        for name, text in (("docker", DOCKER), ("systemctl", SYSTEMCTL)):
            (tmp / "bin" / name).write_text(text)
            (tmp / "bin" / name).chmod(0o755)
        publish = tmp / "bin/khione-publish"
        publish.write_text((SCRIPT.parent / "khione-publish").read_text().replace("/var/lib/hass", str(tmp)))
        publish.chmod(0o755)
        for stack in installed:
            (tmp / "etc" / stack).mkdir(parents=True)
            (tmp / "etc" / stack / "docker-compose.yml").write_text("services: {}\n")
        (tmp / "state.json").write_text(json.dumps(st))
        (tmp / "log").write_text("")
        env = {"PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", "STATE": str(tmp / "state.json"),
               "LOG": str(tmp / "log"), "ENABLED": " ".join(enabled), "RESTART_FAILS": restart_fails}
        snapshot = tmp / "snapshots" / "container_updates.json"
        with mock.patch.dict(os.environ, env), mock.patch.object(cu, "ETC", str(tmp / "etc")), \
                mock.patch.object(cu, "PULL_PAUSE", 0), \
                redirect_stdout(StringIO()) as out:
            rc = cu.main()
        self.output = out.getvalue()
        self.log = (tmp / "log").read_text().splitlines()
        self.snapshot = json.loads(snapshot.read_text())
        self.stacks = {s["name"]: s for s in self.snapshot["stacks"]}
        return rc

    def test_nothing_new(self):
        self.assertEqual(self.run_update(state()), 0)
        self.assertEqual(self.snapshot["result"], "current")
        self.assertEqual({s["result"] for s in self.stacks.values()}, {"current"})
        self.assertFalse(any(line.startswith("systemctl restart") for line in self.log))
        self.assertFalse(any("prune" in line for line in self.log))

    def test_a_new_image_restarts_only_its_stack_and_prunes(self):
        rc = self.run_update(state(after_pull={"arr": {"lscr.io/linuxserver/sonarr:latest": "sha256:s2"}}))
        self.assertEqual(rc, 0)
        self.assertEqual(self.snapshot["result"], "updated")
        self.assertEqual(self.stacks["arr"]["updated"], ["lscr.io/linuxserver/sonarr:latest"])
        self.assertEqual(self.stacks["immich"]["result"], "current")
        self.assertIn("systemctl restart arr.service", self.log)
        self.assertNotIn("systemctl restart immich.service", self.log)
        self.assertIn("docker image prune --force", self.log)
        self.assertIn("arr: updated: lscr.io/linuxserver/sonarr:latest", self.output)

    def test_a_failed_pull_is_reported_and_the_other_stack_still_updates(self):
        rc = self.run_update(state(after_pull={"immich": {"ghcr.io/immich-app/immich-server:release": "sha256:i2"}},
                                   pull_fails=["arr"]))
        self.assertEqual(rc, 1)
        self.assertEqual(self.snapshot["result"], "failed")
        self.assertEqual(self.stacks["arr"]["result"], "failed")
        self.assertIn("toomanyrequests", self.stacks["arr"]["error"])
        self.assertEqual(self.stacks["immich"]["result"], "updated")
        self.assertNotIn("systemctl restart arr.service", self.log)
        self.assertIn("systemctl restart immich.service", self.log)
        self.assertEqual(sum("arr/docker-compose.yml pull" in line for line in self.log), cu.PULL_TRIES)

    def test_a_pull_turned_away_once_is_tried_again(self):
        rc = self.run_update(state(after_pull={"arr": {"lscr.io/linuxserver/sonarr:latest": "sha256:s2"}},
                                   flaky=["arr"]))
        self.assertEqual(rc, 0)
        self.assertEqual(self.stacks["arr"]["result"], "updated")
        self.assertEqual(sum("arr/docker-compose.yml pull" in line for line in self.log), 2)

    def test_a_failed_restart_is_reported(self):
        rc = self.run_update(state(after_pull={"arr": {"qmcgaw/gluetun:latest": "sha256:g2"}}),
                             restart_fails="arr.service")
        self.assertEqual(rc, 1)
        self.assertEqual(self.stacks["arr"]["result"], "failed")
        self.assertEqual(self.stacks["arr"]["error"], "restart: Job for arr.service failed.")

    def test_stacks_not_set_up_or_not_installed_are_skipped(self):
        rc = self.run_update(state(after_pull={"arr": {"qmcgaw/gluetun:latest": "sha256:g2"}}),
                             enabled=("immich.service",), installed=("arr",))
        self.assertEqual(rc, 0)
        self.assertEqual(self.snapshot["result"], "skipped")
        self.assertEqual((self.stacks["arr"]["result"], self.stacks["arr"]["error"]), ("skipped", "not set up"))
        self.assertEqual((self.stacks["immich"]["result"], self.stacks["immich"]["error"]), ("skipped", "not installed"))
        self.assertFalse(any("pull" in line for line in self.log))


class Units(unittest.TestCase):
    def test_timer_runs_at_four_and_catches_up(self):
        timer = (SCRIPT.parent / "khione-containers-update.timer").read_text()
        self.assertIn("OnCalendar=*-*-* 04:00:00", timer)
        self.assertIn("Persistent=true", timer)
        mode = (REPO / "payload/editions/server/mode.sh").read_text()
        self.assertIn("khione-containers-update.timer", mode)
        self.assertNotIn("khione-containers-update.service", mode)


if __name__ == "__main__":
    unittest.main()
