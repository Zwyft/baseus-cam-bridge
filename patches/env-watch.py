"""Restart the bridge when its account file changes, with a test for it.

Ring Off's setup wizard writes the Baseus account into the bridge's env file.
Docker reads that file only when the container starts, so the bridge watches it
and exits on a change; `restart: unless-stopped` then brings it back with the
new account. The webapp has no Docker socket, and this does not need one.
"""
import pathlib

root = pathlib.Path("baseus_bridge")
module = root / "envwatch.py"

if module.exists():
    print("env-watch: module already there")
else:
    module.write_text('''"""Restart the bridge when its account file changes.

The account lives in the bridge's env file, which Docker reads only at start.
This watcher exits the process when the file changes, so the restart policy
brings it back with the new account. Set BASEUS_ENV_WATCH to the mounted file.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path


def start_env_watcher(path: str, *, log=print, interval: float = 2.0) -> None:
    if not path:
        return
    file = Path(path)

    def current():
        try:
            return file.read_bytes()
        except OSError:
            return None

    first = current()
    if first is None:
        log(f"[envwatch] {file} is not readable - watching disabled")
        return

    def watch() -> None:
        while True:
            time.sleep(interval)
            now = current()
            if now is not None and now != first:
                log("[envwatch] account file changed - exiting so the container "
                    "restarts with it")
                os._exit(0)

    threading.Thread(target=watch, name="envwatch", daemon=True).start()
    log(f"[envwatch] watching {file}")
''')
    print("env-watch: module added")

test = pathlib.Path("tests/test_envwatch.py")
if test.exists():
    print("env-watch: test already there")
else:
    test.write_text('''"""The watcher that makes the bridge reload its account.

It runs in a child process, because a change ends that process with os._exit.
"""

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHILD = """
import sys, time
from baseus_bridge.envwatch import start_env_watcher
start_env_watcher(sys.argv[1], log=lambda *a: None, interval=0.05)
time.sleep(30)
"""


def start_watcher(account_file: Path) -> subprocess.Popen:
    """Start the watcher and give it time to take its first copy."""
    process = subprocess.Popen([sys.executable, "-c", CHILD, str(account_file)],
                               cwd=ROOT)
    time.sleep(0.5)
    return process


def test_the_watcher_exits_when_the_account_file_changes(tmp_path):
    account = tmp_path / ".env"
    account.write_text("BASEUS_ACCOUNT=first\\n")
    process = start_watcher(account)
    try:
        account.write_text("BASEUS_ACCOUNT=second\\n")
        assert process.wait(timeout=10) == 0, "a change must end the process"
    finally:
        if process.poll() is None:
            process.kill()


def test_the_watcher_keeps_running_when_the_file_does_not_change(tmp_path):
    account = tmp_path / ".env"
    account.write_text("BASEUS_ACCOUNT=first\\n")
    process = start_watcher(account)
    try:
        time.sleep(0.5)
        assert process.poll() is None, "the watcher must not exit on its own"
    finally:
        process.kill()
        process.wait(timeout=10)
''')
    print("env-watch: test added")

orch = root / "orchestrator.py"
s = orch.read_text()
anchor = '    log(f"[serve] starting MediaMTX ({MEDIAMTX_BIN})")\n'
addition = (
    "    from .envwatch import start_env_watcher\n"
    "    start_env_watcher(os.environ.get(\"BASEUS_ENV_WATCH\", \"\"), log=log)\n"
)
if anchor not in s:
    raise SystemExit("orchestrator anchor not found")
if "start_env_watcher" not in s:
    s = s.replace(anchor, addition + anchor, 1)
    orch.write_text(s)
    print("env-watch: hook added")
else:
    print("env-watch: hook already there")
