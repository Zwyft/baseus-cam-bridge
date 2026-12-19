"""The watcher that makes the bridge reload its account.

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
    account.write_text("BASEUS_ACCOUNT=first\n")
    process = start_watcher(account)
    try:
        account.write_text("BASEUS_ACCOUNT=second\n")
        assert process.wait(timeout=10) == 0, "a change must end the process"
    finally:
        if process.poll() is None:
            process.kill()


def test_the_watcher_keeps_running_when_the_file_does_not_change(tmp_path):
    account = tmp_path / ".env"
    account.write_text("BASEUS_ACCOUNT=first\n")
    process = start_watcher(account)
    try:
        time.sleep(0.5)
        assert process.poll() is None, "the watcher must not exit on its own"
    finally:
        process.kill()
        process.wait(timeout=10)
