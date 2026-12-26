"""What the buttons in Khione Hub and Khione Welcome do.

Installed to /usr/local/lib/khione on every edition: it needs no window toolkit, so the Qt
windows and ULW's GTK ones share it. A button is one of:

    {"app": "<id>"}         opens an installed app, by the name of its .desktop file
    {"open": "<address>"}   opens a web page or file
    {"run": [...]}          starts a command and leaves it be, like a terminal
    {"job": [...]}          runs a command quietly to its end, to say how it went (Khione Hub only)
"""
import configparser
import os
import subprocess

HOME = os.path.expanduser("~")


def entry(app):
    """An installed app's own name, description and icon, or None if it isn't installed."""
    folders = [os.environ.get("XDG_DATA_HOME") or f"{HOME}/.local/share",
               *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")]
    for folder in folders:
        file = configparser.RawConfigParser(strict=False)
        file.optionxform = str
        if file.read(f"{folder}/applications/{app}.desktop", encoding="utf-8"):
            found = file["Desktop Entry"]
            text = found.get("Comment", "")
            return {"app": app, "label": found["Name"], "text": f"{text.rstrip('.')}." if text else "",
                    "icon": found.get("Icon", "")}
    return None


def command(button):
    """What pressing a button runs. None: its app isn't installed."""
    if "app" in button:
        return ["gtk-launch", button["app"]] if entry(button["app"]) else None
    if "open" in button:
        return ["xdg-open", button["open"]]
    return [os.path.expanduser(part) for part in button.get("run") or button["job"]]


def run(button):
    subprocess.Popen(command(button), stdin=subprocess.DEVNULL, start_new_session=True)


def do(button):
    """Run a job to its end, however long that takes. Returns what to say about it, and the
    command that shows its log if it failed and has one."""
    argv = command(button)
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
    said = (done.stderr.strip() or done.stdout.strip()).splitlines()
    systemd = argv[0] == "systemctl"
    if done.returncode and systemd and any(why in done.stderr for why in ("Access denied", "authentication")):
        return "Nothing was started: it needs your password.", None
    if done.returncode:
        if systemd:
            user = [part for part in argv if part == "--user"]
            return "That didn't work.", ["kitty", "--hold", "journalctl", *user, "-n", "60", "--no-pager", "-u", argv[-1]]
        return f"That didn't work: {said[-1] if said else f'it stopped with code {done.returncode}'}", None
    if systemd:
        # A job whose own check says there's nothing to do counts as a success to systemctl.
        state = subprocess.run([*argv[:-2], "show", argv[-1], "-p", "ConditionResult", "-p", "Result"],
                               capture_output=True, text=True).stdout.split()
        if "ConditionResult=no" in state or "Result=exec-condition" in state:
            return button["skipped"], None
    return "Done.", None
