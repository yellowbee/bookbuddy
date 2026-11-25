"""Run a book_buddy.py as a terminal program with scripted keys.
Usage: run_terminal.py <script> <scenario.json> [args...]"""
import json
import msvcrt
import runpy
import sys
import threading
from pathlib import Path

script, scenario = sys.argv[1], json.loads(Path(sys.argv[2]).read_text("utf-8"))
keys = list("".join(line + "\r" for line in scenario["lines"])) + ["\x03"]   # Ctrl+C at the prompt leaves
wait_keys = list(scenario.get("wait_keys", []))   # typed while a section is being studied
from_wait = [False]


def kbhit():
    from_wait[0] = bool(wait_keys)
    return from_wait[0]


def getwch():
    if from_wait[0] and wait_keys:
        from_wait[0] = False
        return wait_keys.pop(0)
    return keys.pop(0)


msvcrt.kbhit, msvcrt.getwch = kbhit, getwch
sys.modules["win11toast"] = None   # no real Windows notifications
sys.stdout.reconfigure(encoding="utf-8", newline="")
sys.stdin.reconfigure(encoding="utf-8")

real_start = threading.Thread.start


def start(self):   # the background loop would make the output depend on timing
    if getattr(getattr(self, "_target", None), "__name__", "") != "background_loop":
        real_start(self)


threading.Thread.start = start

sys.argv = [script] + sys.argv[3:]
sys.path.insert(0, str(Path(script).parent))
runpy.run_path(script, run_name="__main__")
