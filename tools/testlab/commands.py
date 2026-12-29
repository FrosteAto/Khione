"""What tools/test-lab.py and the window's buttons do."""
import os
import shutil
import signal
import subprocess
import sys
import time

from . import DATA, EDITIONS, PASSWORD, REPO, USER, Failed, jobs, minutes
from .installs import build, install, installed, iso, missing
from .machine import INSTALL_MEMORY, Machine

MENU = DATA.parents[1] / "applications/khione-test-lab.desktop"
SPACE = 120  # GB free, to build and test all four


def main(arguments, usage):
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("Stopped."))
    action, *rest = arguments or ["window"]
    editions = [name for name in rest if name in EDITIONS]
    try:
        if action == "window" and not rest:
            from . import window
            return window.show()
        if action == "remove" and not rest:
            return remove()
        if action == "all" and editions == rest:
            return everything(editions or list(EDITIONS))
        if action in ("test", "update") and editions == rest[:1]:
            return globals()[action](editions[0], " ".join(rest[1:]))
        if action == "build" and editions == rest[:1] and len(rest) <= 2:
            return build_one(*rest)
        if action == "disks":
            from .disks import WAYS
            if all(name in WAYS for name in rest):
                return disks(rest or list(WAYS))
        if action == "keep" and len(rest) == 1 and editions:
            return keep(editions[0])
        if action == "run" and editions == rest[:1] and rest[1:]:
            return run(editions[0], " ".join(rest[1:]))
        if action in ("open", "fresh", "installer") and len(rest) == 1 and editions:
            return globals()[action + "_one"](editions[0])
    except Failed as problem:
        return f"Didn't work: {problem}"
    except KeyboardInterrupt:
        return "\nStopped."
    print(usage)
    return 0 if action in ("-h", "--help", "help") else 2


def ready():
    needed = missing()
    if needed:
        raise Failed(f"this PC still needs {', '.join(needed)}. Run: sudo pacman -S --needed {' '.join(needed)}")
    DATA.mkdir(parents=True, exist_ok=True)
    DATA.chmod(0o700)
    (DATA / ".nobackup").touch()  # for Back Up This PC: these are big, and can be made again


def awake():
    """Keeps the PC awake until this program ends, also with the lid closed."""
    subprocess.Popen(["systemd-inhibit", "--what=idle:sleep:handle-lid-switch", "--who=Khione Test Lab",
                      "--why=Testing Khione", "tail", f"--pid={os.getpid()}", "-f", "/dev/null"],
                     stderr=subprocess.DEVNULL, start_new_session=True)


def build_one(edition, version=None):
    ready()
    awake()
    try:
        commit = version and jobs.git("rev-parse", "--verify", "--quiet", f"v{version}^{{commit}}")
    except subprocess.CalledProcessError:
        raise Failed(f"there's no version {version} here. If it's out: git fetch --tags") from None
    with jobs.Job(edition) as job:
        took = install(edition, job, build(edition, job, commit))
    print(f"{EDITIONS[edition]} is installed. It took {minutes(took)}.")


def test(edition, wanted=""):
    from . import checks
    ready()
    awake()
    with jobs.Job(edition) as job:
        if not Machine(edition).base.exists() or not jobs.read(edition, "installed"):
            raise Failed(f"{EDITIONS[edition]} isn't installed yet")
        results = checks.run(edition, job, wanted=wanted)
    return report(edition, results)


def update(edition, wanted=""):
    """Tests the last commit as an update to the install there is."""
    from . import checks, updates
    ready()
    awake()
    with jobs.Job(edition) as job:
        if not Machine(edition).base.exists() or not jobs.read(edition, "installed"):
            raise Failed(f"{EDITIONS[edition]} isn't installed yet")
        if jobs.latest() == installed(edition):
            raise Failed(f"this is the last commit already. For an older one: tools/test-lab.py build {edition} <version>")
        with updates.site(job) as site:
            results = checks.run(edition, job, wanted=wanted, site=site)
    return report(edition, results)


def disks(ways):
    """Every way to put Khione on a disk, and a new one in its place."""
    from . import disks
    ready()
    awake()
    with jobs.Job(disks.EDITION) as job:
        results = disks.try_all(ways, job, build(disks.EDITION, job))
    return report(disks.EDITION, results)


def keep(edition):
    """Reinstalls a copy of the install there is, with the files in it kept."""
    from . import disks
    ready()
    awake()
    with jobs.Job(edition) as job:
        if not Machine(edition).base.exists():
            raise Failed(f"{EDITIONS[edition]} isn't installed yet")
        results = disks.keep(edition, job, build(edition, job))
    return report(edition, results)


def report(edition, results):
    problems = [result for result in results if not result["ok"]]
    print(f"\n{EDITIONS[edition]}: {len(results) - len(problems)} of {len(results)} passed")
    for result in problems:
        print(f"  ✗ {result['text']} ({result['stage'].lower()})\n      {result['detail']}")
    return int(bool(problems))


def everything(editions):
    """All of them side by side, each in a program of its own, so that one can be stopped by itself."""
    from . import checks
    ready()
    if shutil.disk_usage(DATA).free < SPACE * len(editions) // len(EDITIONS) << 30:
        raise Failed(f"this needs {SPACE * len(editions) // len(EDITIONS)} GB free")
    if len(editions) == 1:
        edition, = editions
        awake()
        with jobs.Job(edition) as job:
            install(edition, job, build(edition, job))
            results = checks.run(edition, job)
        return report(edition, results)
    running, began = {}, time.time()
    try:
        for edition in ("desktop", "server", "ulw", "node"):  # the slowest first
            if edition in editions:
                running[edition] = subprocess.Popen([sys.executable, REPO / "tools/test-lab.py", "all", edition])
                time.sleep(1)  # so their ISOs are built in this order
        codes = {edition: process.wait() for edition, process in running.items()}
    except BaseException:  # stopped: they turn their machines off themselves
        for process in running.values():
            process.terminate()
        for process in running.values():
            process.wait()
        raise
    print("\nAll done.")
    for edition in editions:
        problem, tests = jobs.read(edition, "problem").get("text"), jobs.read(edition, "tests")
        if not problem and tests.get("done") and tests["when"] >= began:
            problem = f"{sum(result['ok'] for result in tests['results'])} of {len(tests['results'])} passed"
        print(f"  {EDITIONS[edition]}: {problem or 'stopped'}")
    return int(any(codes.values()))


def view(machine):
    """Shows a running machine in a window. Closing the window leaves it running."""
    subprocess.Popen(["remote-viewer", "--title", f"Khione {EDITIONS[machine.edition]}",
                      f"spice+unix://{machine.path('screen')}"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def open_one(edition):
    ready()
    machine = Machine(edition)
    if not machine.base.exists():
        raise Failed(f"{EDITIONS[edition]} isn't installed yet")
    if not machine.disk.exists():
        machine.fresh()
    machine.start()
    view(machine)
    print(f"Sign in as {USER}, password {PASSWORD}.")


def fresh_one(edition):
    machine = Machine(edition)
    machine.unplug()
    machine.disk.unlink(missing_ok=True)
    open_one(edition)


def installer_one(edition):
    """Its ISO with an empty disk, to go through the installer by hand."""
    ready()
    awake()
    with jobs.Job(edition) as job:
        commit = build(edition, job)
    machine = Machine(edition, "installer")
    machine.unplug()
    machine.empty()
    machine.start(iso(edition, commit), INSTALL_MEMORY[edition])
    view(machine)


def run(edition, command):
    machine = Machine(edition)
    if not machine.running():
        raise Failed(f"{EDITIONS[edition]} isn't open")
    machine.attach()
    code, output = machine.run(command, 3600)
    print(output)
    return code


def remove():
    for edition in EDITIONS:
        jobs.cancel(edition)
        for copy in ("base", "play", "test", "installer", "disks"):
            Machine(edition, copy).unplug()
    MENU.unlink(missing_ok=True)
    shutil.rmtree(DATA, ignore_errors=True)
    print("Removed the test machines, their ISOs and the menu entry.")


def add_to_menu():
    """One entry, for the window."""
    MENU.parent.mkdir(parents=True, exist_ok=True)
    MENU.write_text("[Desktop Entry]\nType=Application\nName=Khione Test Lab\nIcon=computer\n"
                    "Comment=Build, test and try every Khione edition in virtual machines\n"
                    f'Categories=System;\nExec=python3 "{REPO}/tools/test-lab.py"\n')
