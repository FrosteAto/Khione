"""Khione Test Lab: installs every edition in its own virtual machine, tests it, and opens it."""
import os
import pathlib
import time

REPO = pathlib.Path(__file__).resolve().parents[2]
DATA = pathlib.Path(os.environ.get("KHIONE_TEST_LAB") or pathlib.Path.home() / ".local/share/khione/test-lab")
EDITIONS = {"desktop": "Desktop", "server": "Server", "node": "Node", "ulw": "ULW"}
USER, PASSWORD = "tester", "khione"


class Failed(Exception):
    """Something went wrong. The text says what, for whoever is watching."""


def say(text):
    print(f"[{time.strftime('%H:%M')}] {text}", flush=True)


def minutes(seconds):
    return f"{max(1, round(seconds / 60))} min"
